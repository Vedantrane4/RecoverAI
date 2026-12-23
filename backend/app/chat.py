"""Conversation service shared by the evaluator routes and the customer web chat.

One turn = store inbound -> suppression/ownership check -> STOP check -> local interpretation ->
deterministic state transition -> P2 ledger for any write -> reviewed templates. A turn returns
only the replies produced during that turn, and returns only after any confirmed write has been
dispatched and verified (or honestly marked as pending/review). There is no background-only path.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import uuid
import weakref
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, AsyncIterator, Callable

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.clock import Clock, to_ist
from app.crypto import KeyBox
from app.ingest import IngestionService
from app.models import ChatSession, Conversation, Message, NdrEvent, Operation, Proposal, Tenant, TimelineEvent
from app.nlu import interpret
from app.operations import GuardError, OperationService
from app.rules import SLOTS, eligible_dates, validate_reattempt
from app.templates import LANGUAGE_BUTTONS, format_date, format_options, render, slot_name
from app.tms.client import TMSClient, key_fingerprint

logger = logging.getLogger("recoverai.chat")

AWB_RE = re.compile(r"^[A-Za-z0-9\-]{4,64}$")
SCHEDULE_REASONS = {"CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED", "COD_NOT_READY"}
OPENING_GROUP = {"CUSTOMER_NOT_REACHABLE": "schedule", "FUTURE_DELIVERY_REQUESTED": "schedule",
                 "ADDRESS_ISSUE": "address", "CUSTOMER_REFUSED": "refused", "COD_NOT_READY": "cod"}
MAX_UNCLEAR = 2

_TURN_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = (
    weakref.WeakKeyDictionary()
)


class SessionNotFound(Exception):
    pass


class NoOpenEvent(Exception):
    pass


class AmbiguousEvent(Exception):
    pass


class TenantModeConflict(Exception):
    pass


@dataclass
class _Turn:
    replies: list[tuple[str, str]]  # (kind, text) said by the chat layer in order


def redact_payment_secrets(text: str) -> str:
    """Never keep OTPs, CVVs or card numbers, even in the protected transcript (challenge 19)."""
    out = re.sub(r"(?<!\d)(?:\d[ -]?){12,19}(?!\d)", "[redacted number]", text)
    if re.search(r"otp|cvv|\bpin\b|password|ओटीपी|ஓடிபி", out, re.I):
        out = re.sub(r"(?<!\d)\d{3,8}(?!\d)", "[redacted]", out) if not re.search(
            r"pin ?code|pincode", out, re.I) else out
    return out


def mask_awb(awb: str) -> str:
    return "…" + awb[-4:] if len(awb) > 4 else "…"


class ChatService:
    def __init__(self, sessionmaker: async_sessionmaker, clock: Clock, operations: OperationService,
                 ingestion: IngestionService, client_for_key: Callable[[str], TMSClient], keybox: KeyBox,
                 *, data_source: str, eval_session_ttl: timedelta, web_session_ttl: timedelta,
                 credential_ttl: timedelta, client_for_tenant: Callable[[Tenant], TMSClient] | None = None,
                 model: Any = None) -> None:
        self._sm = sessionmaker
        self._clock = clock
        self._ops = operations
        self._ingest = ingestion
        self._client_for_key = client_for_key
        self._box = keybox
        self.data_source = data_source
        self.eval_ttl = eval_session_ttl
        self.web_ttl = web_session_ttl
        self.credential_ttl = credential_ttl
        self._client_for_tenant = client_for_tenant
        self.model = model
        self.safety: Any = None  # set by the composition root (SafetyService)

    # ---- sessions ---------------------------------------------------------------------
    async def start_eval(self, awb: str, api_key: str) -> tuple[str, list[str]]:
        """Start from the caller's AWB and key. Never falls back to a local or default tenant."""
        if not AWB_RE.match(awb):
            raise NoOpenEvent()
        async with self._client_for_key(api_key) as client:
            page = await client.find_ndr_by_awb(awb, priority="interactive")  # 401 -> TMSAuthError
        rows = [r for r in page.data if isinstance(r, dict) and r.get("awb") == awb
                and str(r.get("status") or "open").lower() == "open"]
        if not rows:
            raise NoOpenEvent()
        if len({r.get("ndr_id") for r in rows}) > 1:
            raise AmbiguousEvent()
        tenant = await self._tenant_for_key(api_key)
        result = await self._ingest.ingest_record(tenant.id, rows[0], "eval")
        if result.event_id is None:
            raise NoOpenEvent()
        async with self._sm() as session:
            conv = (await session.execute(select(Conversation).where(
                Conversation.ndr_event_id == result.event_id))).scalar_one_or_none()
        if conv is None:
            raise NoOpenEvent()
        opening_existed = await self._has_opening(conv.id)
        opening = await self.ensure_opening(conv.id)
        token = await self.create_session(conv.id, "eval")
        if opening_existed:
            last = await self._last_outbound(conv.id)
            return token, [t for t in [last or opening] if t]
        return token, [t for t in [opening] if t]  # suppressed recipient: no opening at all

    async def _tenant_for_key(self, api_key: str) -> Tenant:
        fp = key_fingerprint(api_key)
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            tenant = (await session.execute(select(Tenant).where(Tenant.key_fingerprint == fp))).scalar_one_or_none()
            if tenant is None:
                tenant = Tenant(name=f"eval-{fp[:16]}", kind="evaluator", data_source=self.data_source,
                                key_ref=None, key_ciphertext=self._box.seal(api_key),
                                credential_expires_at=now + self.credential_ttl, key_fingerprint=fp, created_at=now)
                session.add(tenant)
            elif tenant.data_source != self.data_source:
                raise TenantModeConflict()
            elif tenant.kind == "evaluator":
                tenant.key_ciphertext = self._box.seal(api_key)
                tenant.credential_expires_at = now + self.credential_ttl
        return tenant

    async def create_session(self, conversation_id: str, channel: str) -> str:
        ttl = self.eval_ttl if channel == "eval" else self.web_ttl
        now = self._clock.now()
        token = secrets.token_urlsafe(32)
        async with self._sm() as session, session.begin():
            conv = await session.get(Conversation, conversation_id)
            session.add(ChatSession(id=token, tenant_id=conv.tenant_id, conversation_id=conv.id, channel=channel,
                                    created_at=now, expires_at=now + ttl))
        return token

    async def resolve(self, token: str, channel: str) -> str:
        if not token or len(token) > 64:
            raise SessionNotFound()
        async with self._sm() as session:
            row = await session.get(ChatSession, token)
            if row is None or row.channel != channel:
                raise SessionNotFound()
            expires = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=self._clock.now().tzinfo)
            if expires <= self._clock.now():
                raise SessionNotFound()
            tenant = await session.get(Tenant, row.tenant_id)
            if tenant is None or tenant.data_source != self.data_source:
                raise SessionNotFound()
            return row.conversation_id

    # ---- openings ---------------------------------------------------------------------
    async def _has_opening(self, conversation_id: str) -> bool:
        async with self._sm() as session:
            return (await session.execute(select(Message.id).where(
                Message.conversation_id == conversation_id, Message.send_id == "opening"))).first() is not None

    async def _last_outbound(self, conversation_id: str) -> str | None:
        async with self._sm() as session:
            rows = (await session.execute(select(Message).where(
                Message.conversation_id == conversation_id, Message.direction == "out"))).scalars().all()
        return sorted(rows, key=lambda m: m.created_at)[-1].protected_text if rows else None

    async def ensure_opening(self, conversation_id: str) -> str:
        """One opening per conversation (unique send_id). Language-neutral when preference is unknown.
        Returns "" and sends nothing for a suppressed recipient. Schedules one reminder and one handoff."""
        if self.safety is not None and await self.safety.suppress_if_listed(conversation_id):
            return ""
        created = False
        async with self._sm() as session, session.begin():
            existing = (await session.execute(select(Message).where(
                Message.conversation_id == conversation_id, Message.send_id == "opening"))).scalar_one_or_none()
            if existing:
                return existing.protected_text
            conv = await session.get(Conversation, conversation_id)
            event = await session.get(NdrEvent, conv.ndr_event_id)
            group = OPENING_GROUP.get(event.reason_code, "schedule")
            params = {"brand": event.brand or "your store", "awb": mask_awb(event.awb)}
            from app.policies import brand_tone

            tone = await brand_tone(session, conv.tenant_id, event.brand)
            if conv.language:
                lang, opening = render(f"opening.{group}", conv.language, tone=tone, **params)
            else:
                lang, opening = render(f"opening.{group}", "en", tone=tone, **params)
                opening = f"{opening} You can also reply in {LANGUAGE_BUTTONS.replace('English · ', '')}."
                lang = None
            session.add(Message(tenant_id=conv.tenant_id, conversation_id=conv.id, direction="out", sender="bot",
                                send_id="opening", kind=f"opening.{group}", language=lang, protected_text=opening,
                                created_at=self._clock.now()))
            session.add(TimelineEvent(tenant_id=conv.tenant_id, conversation_id=conv.id, actor="bot",
                                      event_type="opening.sent", correlation_id=f"opening:{conv.id}",
                                      data={"group": group, "language": lang or "neutral"},
                                      created_at=self._clock.now()))
            if conv.state == "OPEN":
                conv.state = "COLLECTING"
            created = True
        if created and self.safety is not None:
            await self.safety.schedule_followups(conversation_id)
        return opening

    # ---- turns ------------------------------------------------------------------------
    @asynccontextmanager
    async def _turn_lock(self, conversation_id: str) -> AsyncIterator[None]:
        locks = _TURN_LOCKS.setdefault(asyncio.get_running_loop(), {})
        lock = locks.setdefault(conversation_id, asyncio.Lock())
        async with lock:
            async with self._sm() as session:
                if session.bind.dialect.name == "postgresql":
                    key = int(uuid.UUID(conversation_id).int % (2**63))
                    await session.execute(text("SELECT pg_advisory_lock(:k)"), {"k": key})
                    try:
                        yield
                    finally:
                        await session.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                        await session.commit()
                else:
                    yield

    async def handle_turn(self, conversation_id: str, text_in: str, *, inbound_id: str | None = None,
                          channel: str = "eval") -> list[str]:
        async with self._turn_lock(conversation_id):
            before = await self._outbound_ids(conversation_id)
            turn = _Turn(replies=[])
            fresh = await self._store_inbound(conversation_id, text_in, inbound_id, channel)
            if fresh:
                if self.safety is not None:
                    await self.safety.on_customer_reply(conversation_id)  # any reply cancels the nudge
                await self._decide(conversation_id, text_in, turn)
            await self._persist_replies(conversation_id, turn)
            return await self._new_outbound(conversation_id, before, turn)

    async def _decide(self, conversation_id: str, text_in: str, turn: _Turn) -> None:
        from app.chat_flows import decide

        await decide(self, conversation_id, text_in, turn)

    async def _enabled_languages(self, conv: Conversation) -> list[str]:
        from app.models import BrandPolicy

        async with self._sm() as session:
            brand = (await session.execute(select(NdrEvent.brand).where(NdrEvent.id == conv.ndr_event_id))).scalar_one()
            row = (await session.execute(select(BrandPolicy).where(BrandPolicy.tenant_id == conv.tenant_id,
                                                                   BrandPolicy.brand == (brand or "")))).scalar_one_or_none()
        return list(row.enabled_languages) if row and row.enabled_languages else ["en", "hinglish", "hi", "ta"]

    async def _update_language(self, conv: Conversation, it: Any) -> str:
        current = conv.language
        enabled = await self._enabled_languages(conv)
        new = current
        if it.intent == "language":
            new = it.language
        elif it.language in ("hi", "ta"):
            new = it.language
        elif it.language and (it.meaningful or current is None):
            # A short Latin "ok" must not switch away from a previous Tamil or Hindi conversation.
            if not (current in ("hi", "ta") and not it.meaningful):
                new = it.language
        if new is not None and new not in enabled:
            new = current if current in enabled else enabled[0]  # brand disabled this language
        if new != current:
            async with self._sm() as session, session.begin():
                await session.execute(update(Conversation).where(Conversation.id == conv.id).values(language=new))
            conv.language = new
        return new or "en"

    async def _finish_applying(self, conv: Conversation, lang: str, turn: _Turn) -> None:
        async with self._sm() as session:
            op = (await session.execute(select(Operation).where(Operation.conversation_id == conv.id)
                                        .order_by(Operation.created_at.desc()))).scalars().first()
        if op is not None:
            op = await self._ops.process(op.id)
        if op is None or op.status in ("PENDING", "UNKNOWN", "DISPATCHING"):
            turn.replies.append(("status.pending", render("status.pending", lang)[1]))

    # ---- helpers ----------------------------------------------------------------------
    async def _latest_proposal(self, conversation_id: str) -> Proposal | None:
        async with self._sm() as session:
            return (await session.execute(select(Proposal).where(Proposal.conversation_id == conversation_id)
                                          .order_by(Proposal.version.desc()).limit(1))).scalar_one_or_none()

    async def _withdraw(self, conv: Conversation) -> None:
        async with self._sm() as session, session.begin():
            await session.execute(update(Proposal).where(Proposal.conversation_id == conv.id,
                                                         Proposal.status == "PENDING").values(status="SUPERSEDED"))
            await session.execute(update(Conversation).where(Conversation.id == conv.id,
                                                             Conversation.state == "AWAITING_CONFIRMATION")
                                  .values(state="COLLECTING"))
        await self._timeline(conv, "customer", "proposal.withdrawn", {})

    async def _save_draft(self, conv: Conversation, draft: dict[str, Any] | None) -> None:
        async with self._sm() as session, session.begin():
            await session.execute(update(Conversation).where(Conversation.id == conv.id).values(draft=draft))
        conv.draft = draft

    async def _timeline(self, conv: Conversation, actor: str, event_type: str, data: dict[str, Any]) -> None:
        async with self._sm() as session, session.begin():
            session.add(TimelineEvent(tenant_id=conv.tenant_id, conversation_id=conv.id, actor=actor,
                                      event_type=event_type, data=data, created_at=self._clock.now()))

    async def _store_inbound(self, conversation_id: str, text_in: str, inbound_id: str | None, channel: str) -> bool:
        send_id = f"in:{inbound_id}" if inbound_id else f"in:{uuid.uuid4()}"
        async with self._sm() as session, session.begin():
            exists = (await session.execute(select(Message.id).where(
                Message.conversation_id == conversation_id, Message.send_id == send_id))).first()
            if exists:
                return False  # duplicate delivery of the same inbound message
            conv = await session.get(Conversation, conversation_id)
            session.add(Message(tenant_id=conv.tenant_id, conversation_id=conversation_id, direction="in",
                                sender="customer", send_id=send_id, kind=f"customer.{channel}", language=None,
                                protected_text=redact_payment_secrets(text_in[:2000]), created_at=self._clock.now()))
        return True

    async def _persist_replies(self, conversation_id: str, turn: _Turn) -> None:
        if not turn.replies:
            return
        async with self._sm() as session, session.begin():
            conv = await session.get(Conversation, conversation_id)
            if self.safety is not None and await self.safety.is_suppressed(session, conv):
                # After STOP only the single receipt from the triggering turn may be written.
                turn.replies = [r for r in turn.replies if r[0] == "stop.receipt"]
            elif conv.owner != "bot" and turn.replies:
                # A person took over while this reply was being drafted: discard it, never race the operator.
                session.add(TimelineEvent(tenant_id=conv.tenant_id, conversation_id=conv.id, actor="bot",
                                          event_type="draft.discarded", data={"replies": len(turn.replies)},
                                          created_at=self._clock.now()))
                turn.replies = []
            for kind, reply in turn.replies:
                session.add(Message(tenant_id=conv.tenant_id, conversation_id=conversation_id, direction="out",
                                    sender="bot", send_id=f"bot:{uuid.uuid4()}", kind=kind, language=conv.language,
                                    protected_text=reply, created_at=self._clock.now()))

    async def _outbound_ids(self, conversation_id: str) -> set[str]:
        async with self._sm() as session:
            return set((await session.execute(select(Message.id).where(
                Message.conversation_id == conversation_id, Message.direction == "out"))).scalars())

    async def _new_outbound(self, conversation_id: str, before: set[str], turn: _Turn) -> list[str]:
        async with self._sm() as session:
            rows = (await session.execute(select(Message).where(
                Message.conversation_id == conversation_id, Message.direction == "out"))).scalars().all()
        new = [m for m in rows if m.id not in before]
        # Ledger outcome replies first (they happened during the confirm), then chat replies in order.
        ledger = sorted((m for m in new if m.send_id.startswith("op:")), key=lambda m: m.created_at)
        chat_order = {text: i for i, (_, text) in enumerate(turn.replies)}
        chat = sorted((m for m in new if not m.send_id.startswith("op:")),
                      key=lambda m: chat_order.get(m.protected_text, 0))
        return [m.protected_text for m in ledger + chat]

    # ---- web view ---------------------------------------------------------------------
    async def view(self, conversation_id: str) -> dict[str, Any]:
        """Customer-safe view. Contains no key, phone, address or internal identifiers."""
        async with self._sm() as session:
            conv = await session.get(Conversation, conversation_id)
            event = await session.get(NdrEvent, conv.ndr_event_id)
            msgs = (await session.execute(select(Message).where(Message.conversation_id == conversation_id)
                                          .order_by(Message.created_at))).scalars().all()
        lang = conv.language or "en"
        days = eligible_dates(self._clock.now())
        return {
            "brand": event.brand or "Your store",
            "awb": mask_awb(event.awb),
            "language": conv.language,
            "state": conv.state,
            "human_owner": conv.owner != "bot",
            "opted_out": conv.opted_out,
            "messages": [{"direction": m.direction, "text": m.protected_text,
                          "at": m.created_at.isoformat()} for m in msgs],
            "quick": {
                "languages": [{"value": v, "label": label} for v, label in
                              (("English", "English"), ("हिंदी", "हिंदी"), ("Hinglish", "Hinglish"), ("தமிழ்", "தமிழ்"))],
                "days": [{"value": d.isoformat(), "label": format_date(d, lang)} for d in days],
                "slots": [{"value": s, "label": slot_name(s, lang)} for s in SLOTS],
            },
            "today": to_ist(self._clock.now()).date().isoformat(),
        }


def dumps_safe(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)
