"""Silence and suppression: one durable reminder, then desk handoff; STOP as a priority interrupt.

* Reminder and handoff are rows in ``jobs`` with a unique (conversation, job_type), scheduled when
  the opening is sent and cancelled by any customer reply. At dispatch every condition is checked
  again under the conversation's turn lock (the same lock the chat handler uses), so a STOP racing a
  reminder always wins or happens strictly after it. The reminder message has a unique send ID, so a
  second worker cannot insert another.
* STOP stores suppression first (conversation flag + a tenant-scoped recipient token, so other
  conversations for the same phone are suppressed too), cancels pending jobs and proposals, then
  syncs ``POST /opt-out {}`` through a durable job with one stable Idempotency-Key. A failed sync is
  retried and escalated; it never reopens contact. STOP is never turned into an RTO.
* ``assert_can_send`` is the single check every outbound path uses: bot, worker and operator.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import uuid
from datetime import timedelta
from typing import Any, AsyncContextManager, Callable

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clock import Clock
from app.models import Conversation, Job, Message, NdrEvent, OpsAlert, OptOut, Proposal, Tenant, TimelineEvent
from app.templates import render
from app.tms.client import TMSClient, encode_body
from app.tms.errors import TMSError

logger = logging.getLogger("recoverai.safety")

FOLLOWUPS = ("reminder", "handoff", "voice_call")
ACTIVE_STATES = {"OPEN", "COLLECTING", "AWAITING_CONFIRMATION"}  # where a nudge is appropriate
MAX_SYNC_ATTEMPTS = 6
SYNC_BACKOFF = (10, 30, 60, 300, 900, 1800)


class Suppressed(Exception):
    pass


def recipient_token(secret: str, tenant_id: str, phone: str | None) -> str | None:
    digits = re.sub(r"\D", "", phone or "")[-10:]
    if len(digits) < 10:
        return None
    return hmac.new(secret.encode(), f"{tenant_id}:{digits}".encode(), hashlib.sha256).hexdigest()


def _insert(session: AsyncSession, model: type):
    if session.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert(model)


class SafetyService:
    def __init__(self, sessionmaker: async_sessionmaker, clock: Clock, client_for_tenant: Callable[[Tenant], TMSClient],
                 *, secret: str, worker_id: str, reminder_after: timedelta, handoff_after: timedelta,
                 data_source: str | None, turn_lock: Callable[[str], AsyncContextManager[None]],
                 lease: timedelta = timedelta(seconds=60), dialer: Any = None,
                 voice_after: timedelta | None = None) -> None:
        self.dialer = dialer  # VoiceDialer when the voice bonus is enabled
        self.voice_after = voice_after
        self._sm = sessionmaker
        self._clock = clock
        self._client_for_tenant = client_for_tenant
        self._secret = secret
        self.worker_id = worker_id
        self.reminder_after = reminder_after
        self.handoff_after = handoff_after
        self.data_source = data_source
        self._turn_lock = turn_lock
        self.lease = lease

    # ---- suppression ------------------------------------------------------------------
    def token_for(self, conv: Conversation, event: NdrEvent) -> str | None:
        return recipient_token(self._secret, conv.tenant_id, (event.protected_customer or {}).get("phone"))

    async def is_suppressed(self, session: AsyncSession, conv: Conversation, event: NdrEvent | None = None) -> bool:
        if conv.opted_out or conv.state == "OPTED_OUT":
            return True
        event = event or await session.get(NdrEvent, conv.ndr_event_id)
        token = self.token_for(conv, event)
        if token is None:
            return False
        return (await session.execute(select(OptOut.id).where(
            OptOut.tenant_id == conv.tenant_id, OptOut.recipient_token == token))).first() is not None

    async def assert_can_send(self, session: AsyncSession, conv: Conversation, sender: str) -> None:
        """Every outbound message (bot, worker, operator) passes here. STOP cannot be overridden."""
        if await self.is_suppressed(session, conv):
            raise Suppressed("recipient opted out")
        if sender == "bot" and conv.owner != "bot":
            raise Suppressed("a person owns this conversation")
        if sender.startswith("operator:") and conv.owner != sender:
            raise Suppressed("operator does not own this conversation")

    async def suppress_if_listed(self, conversation_id: str) -> bool:
        """Mark a conversation opted out if its recipient already opted out (e.g. another NDR)."""
        async with self._sm() as session, session.begin():
            conv = await session.get(Conversation, conversation_id)
            if conv.opted_out:
                return True
            if not await self.is_suppressed(session, conv):
                return False
            conv.opted_out, conv.state = True, "OPTED_OUT"
            self._timeline(session, conv, "system", "suppression.inherited", {})
            await self._cancel(session, conv.id, FOLLOWUPS, "opted_out")
        return True

    async def opt_out(self, conversation_id: str) -> str | None:
        """Store suppression first, cancel pending work, enqueue the TMS sync. Returns the sync job id,
        or None if this conversation was already opted out (repeated STOP has no extra effect)."""
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            conv = await session.get(Conversation, conversation_id)
            if conv.opted_out:
                return None
            event = await session.get(NdrEvent, conv.ndr_event_id)
            conv.opted_out, conv.state = True, "OPTED_OUT"
            token = self.token_for(conv, event)
            if token:
                await session.execute(_insert(session, OptOut).values(
                    id=uuid.uuid4().hex, tenant_id=conv.tenant_id, recipient_token=token,
                    source_conversation_id=conv.id, created_at=now,
                ).on_conflict_do_nothing(index_elements=["tenant_id", "recipient_token"]))
                # Other open conversations for the same recipient in this tenant are suppressed too.
                others = (await session.execute(select(Conversation, NdrEvent).join(
                    NdrEvent, NdrEvent.id == Conversation.ndr_event_id).where(
                    Conversation.tenant_id == conv.tenant_id, Conversation.id != conv.id,
                    Conversation.opted_out.is_(False)))).all()
                for other, other_event in others:
                    if self.token_for(other, other_event) == token:
                        other.opted_out, other.state = True, "OPTED_OUT"
                        await self._cancel(session, other.id, FOLLOWUPS, "opted_out")
            await self._cancel(session, conv.id, FOLLOWUPS, "opted_out")
            await session.execute(update(Proposal).where(Proposal.conversation_id == conv.id,
                                                         Proposal.status == "PENDING").values(status="SUPERSEDED"))
            job_id = str(uuid.uuid4())
            await session.execute(_insert(session, Job).values(
                id=job_id, tenant_id=conv.tenant_id, conversation_id=conv.id, job_type="tms_opt_out", due_at=now,
                status="PENDING", attempts=0, created_at=now,
            ).on_conflict_do_nothing(index_elements=["conversation_id", "job_type"]))
            self._timeline(session, conv, "customer", "customer.stop", {})
        return job_id

    # ---- scheduling -------------------------------------------------------------------
    async def schedule_followups(self, conversation_id: str) -> None:
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            conv = await session.get(Conversation, conversation_id)
            plan = [("reminder", self.reminder_after), ("handoff", self.handoff_after)]
            if self.dialer is not None and self.voice_after is not None:
                plan.append(("voice_call", self.voice_after))
            for job_type, delay in plan:
                await session.execute(_insert(session, Job).values(
                    id=str(uuid.uuid4()), tenant_id=conv.tenant_id, conversation_id=conv.id, job_type=job_type,
                    due_at=now + delay, status="PENDING", attempts=0, created_at=now,
                ).on_conflict_do_nothing(index_elements=["conversation_id", "job_type"]))

    async def on_customer_reply(self, conversation_id: str) -> None:
        async with self._sm() as session, session.begin():
            await self._cancel(session, conversation_id, FOLLOWUPS, "customer_replied")

    async def _cancel(self, session: AsyncSession, conversation_id: str, types: tuple[str, ...], reason: str) -> None:
        await session.execute(update(Job).where(
            Job.conversation_id == conversation_id, Job.job_type.in_(types), Job.status.in_(("PENDING", "RUNNING"))
        ).values(status="CANCELLED", result=reason, finished_at=self._clock.now(), lease_owner=None))

    # ---- worker -----------------------------------------------------------------------
    async def run_due(self) -> list[tuple[str, str, str]]:
        """Recover expired leases, then run every due job. Returns (job_type, status, result)."""
        now = self._clock.now()
        scope = self._scope()
        async with self._sm() as session, session.begin():
            await session.execute(update(Job).where(Job.status == "RUNNING", Job.lease_expires_at < now, *scope)
                                  .values(status="PENDING", lease_owner=None, lease_expires_at=None))
        async with self._sm() as session:
            ids = (await session.execute(select(Job.id).where(Job.status == "PENDING", Job.due_at <= now, *scope)
                                         .order_by(Job.due_at))).scalars().all()
        out = []
        for job_id in ids:
            job = await self._claim(job_id)
            if job is None:
                continue  # another worker has it
            handler = {"reminder": self._reminder, "handoff": self._handoff, "tms_opt_out": self._sync_opt_out,
                       "voice_call": self._voice_call}
            status, result = await handler[job.job_type](job)
            out.append((job.job_type, status, result))
        return out

    def _scope(self) -> list:
        if self.data_source is None:
            return []
        return [Job.tenant_id.in_(select(Tenant.id).where(Tenant.data_source == self.data_source))]

    async def _claim(self, job_id: str) -> Job | None:
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            r = await session.execute(update(Job).where(Job.id == job_id, Job.status == "PENDING").values(
                status="RUNNING", lease_owner=self.worker_id, lease_expires_at=now + self.lease,
                attempts=Job.attempts + 1))
            if r.rowcount != 1:
                return None
            return await session.get(Job, job_id)

    async def _finish(self, session: AsyncSession, job: Job, status: str, result: str) -> tuple[str, str]:
        await session.execute(update(Job).where(Job.id == job.id).values(
            status=status, result=result, finished_at=self._clock.now(), lease_owner=None, lease_expires_at=None))
        return status, result

    async def _silent_and_automated(self, session: AsyncSession, conv: Conversation) -> str | None:
        """Reason to skip, or None if the bot may still act on silence."""
        if await self.is_suppressed(session, conv):
            return "opted_out"
        if conv.owner != "bot":
            return "human_owner"
        if conv.state not in ACTIVE_STATES:
            return f"state_{conv.state.lower()}"
        replied = (await session.execute(select(Message.id).where(
            Message.conversation_id == conv.id, Message.direction == "in"))).first()
        return "customer_replied" if replied else None

    async def _reminder(self, job: Job) -> tuple[str, str]:
        async with self._turn_lock(job.conversation_id):
            async with self._sm() as session, session.begin():
                conv = await session.get(Conversation, job.conversation_id)
                skip = await self._silent_and_automated(session, conv)
                if skip:
                    return await self._finish(session, job, "CANCELLED", skip)
                event = await session.get(NdrEvent, conv.ndr_event_id)
                from app.policies import brand_tone

                text = reminder_text(conv, event, await brand_tone(session, conv.tenant_id, event.brand))
                try:
                    async with session.begin_nested():
                        session.add(Message(tenant_id=conv.tenant_id, conversation_id=conv.id, direction="out",
                                            sender="bot", send_id="reminder", kind="reminder", language=conv.language,
                                            protected_text=text, created_at=self._clock.now()))
                except IntegrityError:
                    return await self._finish(session, job, "DONE", "already_sent")
                self._timeline(session, conv, "bot", "reminder.sent", {"job": job.id[:8]})
                return await self._finish(session, job, "DONE", "sent")

    async def _voice_call(self, job: Job) -> tuple[str, str]:
        """One call to the configured test number while the customer is still silent."""
        from app.voice import twiml

        if self.dialer is None:
            async with self._sm() as session, session.begin():
                return await self._finish(session, job, "CANCELLED", "voice_disabled")
        async with self._turn_lock(job.conversation_id):
            async with self._sm() as session, session.begin():
                conv = await session.get(Conversation, job.conversation_id)
                skip = await self._silent_and_automated(session, conv)
                if skip:
                    return await self._finish(session, job, "CANCELLED", skip)
                since = self._clock.now() - timedelta(days=1)
                placed = (await session.execute(select(Job.id).where(
                    Job.job_type == "voice_call", Job.status == "DONE", Job.finished_at > since))).all()
                if len(placed) >= self.dialer.max_per_day:
                    return await self._finish(session, job, "CANCELLED", "daily_call_budget")
                event = await session.get(NdrEvent, conv.ndr_event_id)
                xml = twiml(conv, event)
            try:
                call_sid = await self.dialer.place(xml)
            except Exception as exc:  # noqa: BLE001 - never retried: one attempt per shipment
                async with self._sm() as session, session.begin():
                    self._timeline(session, conv, "bot", "voice.call_failed", {"reason": str(exc)[:40]})
                    return await self._finish(session, job, "FAILED", str(exc)[:64])
            async with self._sm() as session, session.begin():
                self._timeline(session, conv, "bot", "voice.call_placed",
                               {"call_ref": call_sid[-6:], "to": "configured test number"})
                return await self._finish(session, job, "DONE", "called_test_number")

    async def _handoff(self, job: Job) -> tuple[str, str]:
        async with self._turn_lock(job.conversation_id):
            async with self._sm() as session, session.begin():
                conv = await session.get(Conversation, job.conversation_id)
                skip = await self._silent_and_automated(session, conv)
                if skip:
                    return await self._finish(session, job, "CANCELLED", skip)
                conv.state = "HANDOFF"  # automation stops; the desk owns the next step
                self._timeline(session, conv, "bot", "handoff.requested", {"reason": "no_reply"})
                session.add(OpsAlert(tenant_id=conv.tenant_id, kind="handoff_no_reply",
                                     detail={"conversation": conv.id[:8]}, created_at=self._clock.now()))
                return await self._finish(session, job, "DONE", "handed_off")

    async def sync_now(self, job_id: str | None) -> tuple[str, str] | None:
        if job_id is None:
            return None
        job = await self._claim(job_id)
        return None if job is None else await self._sync_opt_out(job)

    async def _sync_opt_out(self, job: Job) -> tuple[str, str]:
        """POST /opt-out {} with one stable key; verify the shipment's opted_out flag. Never reopens contact."""
        async with self._sm() as session:
            conv = await session.get(Conversation, job.conversation_id)
            tenant = await session.get(Tenant, job.tenant_id)
            awb = (await session.execute(select(NdrEvent.awb).where(NdrEvent.id == conv.ndr_event_id))).scalar_one()
        status, result = "PENDING", "retry"
        try:
            async with self._client_for_tenant(tenant) as client:
                if job.attempts > 1:
                    # Check first: the sandbox records a second effect for a new attempt, so only resend
                    # (same key) when the remote flag is still false.
                    shipment = await client.get_shipment(awb)
                    if shipment.opted_out:
                        status, result = "DONE", "verified_remote"
                if status != "DONE":
                    w = await client.write(awb, "opt-out", encode_body({}), job.id)
                    if w.status == "success" and isinstance(w.body, dict) and w.body.get("opted_out") is True:
                        status, result = "DONE", "verified_response"
                    elif w.status == "rejected":
                        status, result = "FAILED", (w.error_code or f"http_{w.http_status}")[:64]
                    elif w.status == "unknown":
                        shipment = await client.get_shipment(awb)
                        if shipment.opted_out:
                            status, result = "DONE", "verified_remote"
        except (TMSError, LookupError) as exc:
            result = type(exc).__name__[:64]
        async with self._sm() as session, session.begin():
            conv = await session.get(Conversation, job.conversation_id)
            if status == "PENDING" and job.attempts >= MAX_SYNC_ATTEMPTS:
                status = "FAILED"
            if status == "PENDING":
                delay = SYNC_BACKOFF[min(job.attempts - 1, len(SYNC_BACKOFF) - 1)]
                await session.execute(update(Job).where(Job.id == job.id).values(
                    status="PENDING", result=result, lease_owner=None, lease_expires_at=None,
                    due_at=self._clock.now() + timedelta(seconds=delay)))
                return "PENDING", result
            if status == "FAILED":
                session.add(OpsAlert(tenant_id=conv.tenant_id, kind="opt_out_sync_failed",
                                     detail={"conversation": conv.id[:8], "reason": result}, created_at=self._clock.now()))
                logger.warning("opt-out sync failed for %s: %s", conv.id[:8], result)
            self._timeline(session, conv, "system", "opt_out.synced" if status == "DONE" else "opt_out.sync_failed",
                           {"result": result})
            return await self._finish(session, job, status, result)

    # ---- operator path (P6 console builds on this) -------------------------------------
    async def send_operator_message(self, conversation_id: str, operator: str, text: str) -> None:
        async with self._turn_lock(conversation_id):
            async with self._sm() as session, session.begin():
                conv = await session.get(Conversation, conversation_id)
                await self.assert_can_send(session, conv, operator)
                session.add(Message(tenant_id=conv.tenant_id, conversation_id=conv.id, direction="out",
                                    sender=operator, send_id=f"op-msg:{uuid.uuid4()}", kind="operator",
                                    language=conv.language, protected_text=text[:2000], created_at=self._clock.now()))
                self._timeline(session, conv, operator, "operator.message", {})

    def _timeline(self, session: AsyncSession, conv: Conversation, actor: str, event_type: str,
                  data: dict[str, Any]) -> None:
        session.add(TimelineEvent(tenant_id=conv.tenant_id, conversation_id=conv.id, actor=actor,
                                  event_type=event_type, data=data, created_at=self._clock.now()))


def reminder_text(conv: Conversation, event: NdrEvent, tone: str = "friendly") -> str:
    from app.chat import mask_awb
    from app.chat_flows import GROUP, QUESTION

    lang = conv.language or "en"
    params = {"brand": event.brand or "your store", "awb": mask_awb(event.awb)}
    prefix = render("reminder.prefix", lang, tone=tone, **params)[1]
    question = render(QUESTION[GROUP.get(event.reason_code, "schedule")], lang, tone=tone, **params)[1]
    return f"{prefix} {question}"
