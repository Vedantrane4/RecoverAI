"""Operations desk service: operator auth, case queue, metrics, conversation evidence, ownership.

Every read and write is scoped to the operator's tenants. Metrics are computed from stored records
only; anything the data cannot support (delivered outcomes, unit cost) is reported as unavailable,
never estimated.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.actions import SPECS
from app.chat import mask_awb
from app.clock import Clock
from app.models import (BrandPolicy, Conversation, Job, Message, NdrEvent, Operation, Operator, OperatorSession,
                        OptOut, Proposal, Tenant, TimelineEvent)
from app.rules import DEFAULT_ALLOWED_ACTIONS
from app.safety import SafetyService
from app.tms.errors import TMSError

SESSION_TTL = timedelta(hours=12)
OUTREACH_TARGET = timedelta(minutes=30)
NEARING = timedelta(minutes=20)
RECOVERY_ACTIONS = {"reattempt", "address", "prepaid"}
UNRESOLVED_OPS = {"UNKNOWN", "NEEDS_REVIEW", "FAILED", "DISPATCHING", "PENDING"}
LANGS = ["en", "hinglish", "hi", "ta"]
POLICY_ACTIONS = sorted(DEFAULT_ALLOWED_ACTIONS - {"opt_out"})  # opt-out can never be disabled
# Requests the rules refused before any TMS write (unsafe dates, bad PINs, promises, unconfirmed changes).
GUARDRAIL_EVENTS = ("proposal.refused", "confirm.refused", "date.rejected", "address.pin_rejected",
                    "address.pin_unserviceable", "policy.declined_promise")
TRUST_EVENTS = (*GUARDRAIL_EVENTS, "opt_out.synced", "opt_out.sync_failed", "operation.unknown", "model.consulted",
                "sensitive.redacted", "operator.takeover", "handoff.requested")


class OpsError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


def utc(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def iso(moment: datetime | None) -> str | None:
    m = utc(moment)
    return m.isoformat() if m else None


# ---- passwords ----------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest.hex(), digest_hex)


@dataclass
class OperatorView:
    id: str
    username: str
    display_name: str
    role: str
    tenant_ids: list[str]

    @property
    def actor(self) -> str:
        return f"operator:{self.username}"

    @property
    def read_only(self) -> bool:
        """viewer = public demo login: sees everything in scope, changes nothing."""
        return self.role == "viewer"

    def can(self, tenant_id: str) -> bool:
        return "*" in self.tenant_ids or tenant_id in self.tenant_ids


class OpsService:
    def __init__(self, sessionmaker: async_sessionmaker, clock: Clock, safety: SafetyService, client_for_tenant,
                 settings: Any = None) -> None:
        self._settings = settings
        self._sm = sessionmaker
        self._clock = clock
        self._safety = safety
        self._client_for_tenant = client_for_tenant

    # ---- auth ---------------------------------------------------------------------------
    async def login(self, username: str, password: str) -> str:
        async with self._sm() as session, session.begin():
            op = (await session.execute(select(Operator).where(Operator.username == username))).scalar_one_or_none()
            ok = verify_password(password, op.password_hash if op else hash_password("timing-equaliser"))
            if op is None or not ok:
                raise OpsError(401, "invalid_login", "Wrong username or password.")
            token = secrets.token_urlsafe(32)
            now = self._clock.now()
            session.add(OperatorSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), operator_id=op.id,
                                        created_at=now, expires_at=now + SESSION_TTL))
        return token

    async def operator_for(self, token: str | None) -> OperatorView:
        if not token or len(token) > 100:
            raise OpsError(401, "unauthenticated", "Please sign in.")
        async with self._sm() as session:
            row = await session.get(OperatorSession, hashlib.sha256(token.encode()).hexdigest())
            if row is None or utc(row.expires_at) <= self._clock.now():
                raise OpsError(401, "unauthenticated", "Please sign in.")
            op = await session.get(Operator, row.operator_id)
        return OperatorView(op.id, op.username, op.display_name, op.role, list(op.tenant_ids))

    async def logout(self, token: str | None) -> None:
        if not token:
            return
        async with self._sm() as session, session.begin():
            row = await session.get(OperatorSession, hashlib.sha256(token.encode()).hexdigest())
            if row:
                await session.delete(row)

    def _scope(self, op: OperatorView, column):
        return [] if "*" in op.tenant_ids else [column.in_(op.tenant_ids or ["-"])]

    # ---- cases ----------------------------------------------------------------------------
    async def cases(self, op: OperatorView) -> list[dict[str, Any]]:
        now = self._clock.now()
        async with self._sm() as session:
            rows = (await session.execute(
                select(Conversation, NdrEvent, Tenant.name).join(NdrEvent, NdrEvent.id == Conversation.ndr_event_id)
                .join(Tenant, Tenant.id == Conversation.tenant_id).where(*self._scope(op, Conversation.tenant_id))
            )).all()
            ids = [c.id for c, _, _ in rows]
            openings = dict((await session.execute(select(Message.conversation_id, Message.created_at).where(
                Message.send_id == "opening", *self._scope(op, Message.tenant_id)))).all())
            replied = dict((await session.execute(select(Message.conversation_id, func.min(Message.created_at)).where(
                Message.direction == "in", *self._scope(op, Message.tenant_id)).group_by(Message.conversation_id))).all())
            ops_rows = (await session.execute(select(Operation).where(*self._scope(op, Operation.tenant_id))
                                              .order_by(Operation.created_at))).scalars().all()
            jobs = (await session.execute(select(Job).where(Job.status == "PENDING", Job.job_type.in_(("reminder", "handoff")),
                                                            *self._scope(op, Job.tenant_id)))).scalars().all()
        by_conv: dict[str, list[Operation]] = {}
        for o in ops_rows:
            by_conv.setdefault(o.conversation_id, []).append(o)
        due_job = {}
        for j in jobs:
            if j.conversation_id not in due_job or utc(j.due_at) < utc(due_job[j.conversation_id].due_at):
                due_job[j.conversation_id] = j
        out = []
        for conv, event, tenant_name in rows:
            conv_ops = by_conv.get(conv.id, [])
            latest = conv_ops[-1] if conv_ops else None
            succeeded = [o for o in conv_ops if o.status == "SUCCEEDED"]
            attempted = utc(event.attempted_at)
            opened = utc(openings.get(conv.id))
            first_reply = utc(replied.get(conv.id))
            outcome_at = utc(min((o.resolved_at for o in succeeded), default=None))
            action, due, priority = _next_action(conv, latest, opened, attempted, due_job.get(conv.id), now)
            out.append({
                "conversation_id": conv.id, "tenant": tenant_name, "tenant_id": conv.tenant_id,
                "brand": event.brand or "", "awb": mask_awb(event.awb), "awb_full": event.awb,
                "reason": event.reason_code, "language": conv.language, "state": conv.state, "owner": conv.owner,
                "opted_out": conv.opted_out, "attempted_at": iso(attempted), "contacted_at": iso(opened),
                "replied": first_reply is not None,
                "age_minutes": int((now - attempted).total_seconds() // 60) if attempted else None,
                "operation_status": latest.status if latest else None,
                "operation_action": latest.action if latest else None,
                "recovery": sorted({o.action for o in succeeded if o.action in RECOVERY_ACTIONS}),
                "rto": any(o.action == "rto" for o in succeeded), "outcome_at": iso(outcome_at),
                "next_action": action, "due_at": iso(due), "priority": priority,
            })
        out.sort(key=lambda c: (c["priority"], c["due_at"] or "9999", c["conversation_id"]))
        return out

    async def queue(self, op: OperatorView, f: dict[str, Any]) -> dict[str, Any]:
        items = [c for c in await self.cases(op) if _matches(c, f, self._clock.now())]
        offset, limit = int(f.get("offset") or 0), min(int(f.get("limit") or 50), 200)
        page = items[offset:offset + limit]
        for c in page:
            c.pop("awb_full", None)
        return {"total": len(items), "items": page}

    async def overview(self, op: OperatorView) -> dict[str, Any]:
        now = self._clock.now()
        cases = await self.cases(op)
        out = {"generated_at": now.isoformat(), **metrics(cases, now),
               "breakdown": {key: breakdown(cases, key) for key in ("language", "brand", "reason")}}
        cost = await self.cost(op, cases)
        out["cost"] = cost
        out["cards"]["cost_per_recovery"] = {
            "value": cost["per_recovery_action_inr"], "label": "Cost per recovery action (₹, booked, not delivered)",
            "note": cost["note"]}
        out["cards"]["cost_per_rescue"] = {"value": None, "label": "Cost per delivered rescue (₹)",
                                           "note": "Unavailable: the TMS feed has no final delivery events yet."}
        return out

    async def cost(self, op: OperatorView, cases: list[dict[str, Any]]) -> dict[str, Any]:
        """Total cost from recorded usage and stated unit costs. Unknown inputs stay unknown (not zero)."""
        s = self._settings
        async with self._sm() as session:
            events = (await session.execute(select(TimelineEvent).where(
                TimelineEvent.event_type.in_(("model.consulted", "handoff.requested", "operator.takeover")),
                *self._scope(op, TimelineEvent.tenant_id)))).scalars().all()
        calls = [e for e in events if e.event_type == "model.consulted"]
        tin = sum(int((e.data or {}).get("input_tokens") or 0) for e in calls)
        tout = sum(int((e.data or {}).get("output_tokens") or 0) for e in calls)
        handoffs = len({e.conversation_id for e in events if e.event_type != "model.consulted"})
        contacted = sum(bool(c["contacted_at"]) for c in cases)
        recoveries = sum(bool(c["recovery"]) for c in cases)
        model_inr = (tin * s.cost_model_usd_per_1m_input + tout * s.cost_model_usd_per_1m_output) / 1e6 * s.cost_usd_inr
        channel_inr = contacted * s.cost_channel_inr_per_conversation
        days = 0.0
        stamps = [datetime.fromisoformat(c["contacted_at"]) for c in cases if c["contacted_at"]]
        if stamps:
            days = max(1.0, (max(stamps) - min(stamps)).total_seconds() / 86400 + 1)
        infra_inr = None if s.cost_infra_inr_per_month is None else s.cost_infra_inr_per_month * days / 30
        labour_inr = None if s.cost_labour_inr_per_handoff is None else handoffs * s.cost_labour_inr_per_handoff
        known = model_inr + channel_inr + (infra_inr or 0) + (labour_inr or 0)
        missing = [name for name, v in (("hosting", infra_inr), ("desk labour", labour_inr)) if v is None]
        return {
            "model_calls": len(calls), "input_tokens": tin, "output_tokens": tout,
            "model_inr": round(model_inr, 4), "channel_inr": round(channel_inr, 2),
            "infra_inr": None if infra_inr is None else round(infra_inr, 2),
            "labour_inr": None if labour_inr is None else round(labour_inr, 2), "handoffs": handoffs,
            "total_known_inr": round(known, 4), "recovery_actions": recoveries,
            "per_recovery_action_inr": round(known / recoveries, 4) if recoveries else None,
            "assumptions": {"model_price_usd_per_1m": [s.cost_model_usd_per_1m_input, s.cost_model_usd_per_1m_output],
                            "usd_inr": s.cost_usd_inr, "channel_inr_per_conversation": s.cost_channel_inr_per_conversation,
                            "infra_inr_per_month": s.cost_infra_inr_per_month,
                            "labour_inr_per_handoff": s.cost_labour_inr_per_handoff},
            "note": ("Model cost from recorded token counts at the paid list price (the free tier costs ₹0). "
                     + (f"Not yet included: {', '.join(missing)} (set COST_INFRA_INR_PER_MONTH / "
                        "COST_LABOUR_INR_PER_HANDOFF)." if missing else "All cost inputs provided.")),
        }

    async def impact(self, op: OperatorView) -> dict[str, Any]:
        """Impact and trust summary, counted from stored records only (no estimates, no sample data).

        Money saved is deliberately absent: it needs a return cost the data does not contain, so the
        console multiplies verified recovery actions by a value the operator types in and labels it."""
        now = self._clock.now()
        cases = await self.cases(op)
        cards = metrics(cases, now)["cards"]
        cost = await self.cost(op, cases)
        async with self._sm() as session:
            ops_rows = (await session.execute(select(
                Operation.conversation_id, Operation.action, Operation.status, Operation.attempts,
                Operation.reconcile_checks, Proposal.confirmed_at).join(Proposal, Proposal.id == Operation.proposal_id)
                .where(*self._scope(op, Operation.tenant_id)))).all()
            counts = dict((await session.execute(select(TimelineEvent.event_type, func.count()).where(
                TimelineEvent.event_type.in_(TRUST_EVENTS), *self._scope(op, TimelineEvent.tenant_id))
                .group_by(TimelineEvent.event_type))).all())
            receipts = dict((await session.execute(select(Message.conversation_id, func.min(Message.created_at)).where(
                Message.kind == "stop.receipt", *self._scope(op, Message.tenant_id))
                .group_by(Message.conversation_id))).all())
            after_stop = (await session.execute(select(Message.conversation_id, Message.created_at).where(
                Message.direction == "out", Message.kind != "stop.receipt",
                Message.conversation_id.in_(list(receipts) or ["-"])))).all()
            operator_msgs = (await session.execute(select(func.count()).select_from(Message).where(
                Message.sender.like("operator:%"), *self._scope(op, Message.tenant_id)))).scalar_one()
            opt_outs = (await session.execute(select(func.count()).select_from(OptOut).where(
                *self._scope(op, OptOut.tenant_id)))).scalar_one()
        leaked = sum(1 for cid, at in after_stop if utc(at) > utc(receipts[cid]))
        succeeded = [r for r in ops_rows if r.status == "SUCCEEDED"]
        outcomes = {a: len({r.conversation_id for r in succeeded if r.action == a})
                    for a in ("reattempt", "address", "prepaid", "rto")}
        c = lambda k: int(counts.get(k, 0))  # noqa: E731
        return {
            "generated_at": now.isoformat(),
            "funnel": [{"key": k, "label": label, "value": cards[k]["value"]} for k, label in (
                ("eligible", "Failed deliveries (NDRs)"), ("contacted", "Contacted"), ("replied", "Replied"),
                ("resolved", "Resolved and verified in TMS"), ("recovery", "Recovery booked in TMS (not yet delivered)"))],
            "outcomes": outcomes,
            "verified_recovery_actions": cards["recovery"]["value"],
            "cost": {"per_recovery_action_inr": cost["per_recovery_action_inr"],
                     "total_known_inr": cost["total_known_inr"], "note": cost["note"]},
            "trust": {
                "consent": {"writes": len(ops_rows), "with_confirmation": sum(r.confirmed_at is not None for r in ops_rows)},
                "stop": {"opted_out": opt_outs, "receipts": len(receipts), "messages_after_stop": leaked,
                         "synced_to_tms": c("opt_out.synced"), "sync_failed": c("opt_out.sync_failed")},
                "writes": {"verified": len(succeeded),
                           "retries_same_key": sum(max((r.attempts or 0) - 1, 0) for r in ops_rows),
                           "unknown_outcomes": c("operation.unknown"),
                           "reconciled": sum((r.reconcile_checks or 0) > 0 for r in ops_rows),
                           "open_checks": cards["unknown"]["value"]},
                "guardrails": {"blocked": sum(c(k) for k in GUARDRAIL_EVENTS),
                               "by_type": {k: c(k) for k in GUARDRAIL_EVENTS if c(k)}},
                "privacy": {"model_calls": c("model.consulted"), "sensitive_redacted": c("sensitive.redacted")},
                "humans": {"takeovers": c("operator.takeover"), "handoffs": c("handoff.requested"),
                           "operator_messages": int(operator_msgs)},
            },
        }

    # ---- conversation -------------------------------------------------------------------
    async def _conv(self, op: OperatorView, conversation_id: str) -> Conversation:
        async with self._sm() as session:
            conv = await session.get(Conversation, conversation_id)
        if conv is None or not op.can(conv.tenant_id):
            raise OpsError(404, "not_found", "Conversation not found.")  # cross-tenant looks like absent
        return conv

    async def conversation(self, op: OperatorView, conversation_id: str) -> dict[str, Any]:
        conv = await self._conv(op, conversation_id)
        async with self._sm() as session:
            event = await session.get(NdrEvent, conv.ndr_event_id)
            msgs = (await session.execute(select(Message).where(Message.conversation_id == conv.id)
                                          .order_by(Message.created_at, Message.id))).scalars().all()
            timeline = (await session.execute(select(TimelineEvent).where(TimelineEvent.conversation_id == conv.id)
                                              .order_by(TimelineEvent.id))).scalars().all()
            proposals = {p.id: p for p in (await session.execute(select(Proposal).where(
                Proposal.conversation_id == conv.id))).scalars()}
            ops = (await session.execute(select(Operation).where(Operation.conversation_id == conv.id)
                                         .order_by(Operation.created_at))).scalars().all()
        changes = []
        for o in ops:
            p = proposals.get(o.proposal_id)
            spec = SPECS.get(o.action)
            unresolved = o.status in ("UNKNOWN", "NEEDS_REVIEW", "DISPATCHING")
            changes.append({
                "operation_ref": o.id[:8], "action": o.action, "status": o.status,
                "approved_fields": spec.safe_summary(p.payload) if (spec and p) else {},
                "proposal_version": o.proposal_version, "confirmed_at": iso(p.confirmed_at) if p else None,
                "confirmed_by": p.confirmed_by if p else None,
                "rule_checks": _rule_checks(o.action),
                "attempts": o.attempts, "reconcile_checks": o.reconcile_checks,
                "remote_evidence": _safe_evidence(o.remote_evidence), "review_reason": o.review_reason,
                "resolved_at": iso(o.resolved_at),
                # UNKNOWN: check the TMS; a fresh write is never offered (no write control exists here).
                "operator_action": "Check TMS" if unresolved or o.status == "FAILED" else None,
            })
        return {
            "conversation_id": conv.id, "state": conv.state, "owner": conv.owner, "opted_out": conv.opted_out,
            "language": conv.language, "version": conv.version,
            "shipment": {"brand": event.brand, "awb": mask_awb(event.awb), "reason": event.reason_code,
                         "attempt_no": event.attempt_no, "attempted_at": iso(event.attempted_at),
                         "payment_mode": event.payment_mode,
                         "city": (event.protected_address or {}).get("city")},
            "messages": [{"direction": m.direction, "sender": m.sender, "kind": m.kind, "text": m.protected_text,
                          "at": iso(m.created_at)} for m in msgs],
            "timeline": [_event_json(e) for e in timeline],
            "proposals": [{"version": p.version, "action": p.action, "status": p.status,
                           "fields": SPECS[p.action].safe_summary(p.payload) if p.action in SPECS else {},
                           "confirmed_at": iso(p.confirmed_at)} for p in sorted(proposals.values(), key=lambda x: x.version)],
            "changes": changes,
        }

    # ---- ownership ------------------------------------------------------------------------
    async def takeover(self, op: OperatorView, conversation_id: str) -> dict[str, Any]:
        if op.read_only:
            raise OpsError(403, "read_only", "This is a read-only demo account.")
        conv = await self._conv(op, conversation_id)
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            won = (await session.execute(update(Conversation).where(
                Conversation.id == conv.id, Conversation.owner == "bot").values(owner=op.actor, state="HUMAN"))).rowcount
            if not won:
                owner = (await session.get(Conversation, conv.id)).owner
                if owner == op.actor:
                    return {"owner": owner}
                raise OpsError(409, "already_owned", "Another person owns this conversation.", owner=owner)
            # Pause automation: pending nudges stop; dispatched operations keep reconciling in the ledger.
            await session.execute(update(Job).where(Job.conversation_id == conv.id, Job.status == "PENDING",
                                                    Job.job_type.in_(("reminder", "handoff", "voice_call")))
                                  .values(status="CANCELLED", result="human_takeover", finished_at=now))
            await session.execute(update(Proposal).where(Proposal.conversation_id == conv.id,
                                                         Proposal.status == "PENDING").values(status="SUPERSEDED"))
            session.add(TimelineEvent(tenant_id=conv.tenant_id, conversation_id=conv.id, actor=op.actor,
                                      event_type="operator.takeover", data={"previous_state": conv.state},
                                      created_at=now))
        return {"owner": op.actor}

    async def reply(self, op: OperatorView, conversation_id: str, text: str) -> None:
        if op.read_only:
            raise OpsError(403, "read_only", "This is a read-only demo account.")
        conv = await self._conv(op, conversation_id)
        from app.safety import Suppressed

        try:
            await self._safety.send_operator_message(conv.id, op.actor, text)
        except Suppressed as exc:
            raise OpsError(409, "not_allowed", str(exc)) from None

    async def release(self, op: OperatorView, conversation_id: str) -> dict[str, Any]:
        if op.read_only:
            raise OpsError(403, "read_only", "This is a read-only demo account.")
        conv = await self._conv(op, conversation_id)
        if conv.owner != op.actor:
            raise OpsError(409, "not_owner", "Only the current owner can release this conversation.", owner=conv.owner)
        async with self._sm() as session:
            tenant = await session.get(Tenant, conv.tenant_id)
            awb = (await session.execute(select(NdrEvent.awb).where(NdrEvent.id == conv.ndr_event_id))).scalar_one()
        try:  # re-read the TMS before automation resumes
            async with self._client_for_tenant(tenant) as client:
                shipment = await client.get_shipment(awb, priority="interactive")
        except (TMSError, LookupError):
            raise OpsError(503, "tms_unavailable", "Could not re-read the TMS; the conversation stays with you.") from None
        if shipment.opted_out:
            state = "OPTED_OUT"
        elif shipment.status in ("NDR", None):
            state = "COLLECTING"
        else:
            state = "VERIFIED"  # the shipment moved on while a person owned it; the bot will not re-propose
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            done = (await session.execute(update(Conversation).where(
                Conversation.id == conv.id, Conversation.owner == op.actor).values(
                owner="bot", state=state, opted_out=bool(conv.opted_out or shipment.opted_out)))).rowcount
            if not done:
                raise OpsError(409, "not_owner", "Ownership changed.")
            session.add(TimelineEvent(tenant_id=conv.tenant_id, conversation_id=conv.id, actor=op.actor,
                                      event_type="operator.release",
                                      data={"remote_status": shipment.status, "next_attempt": shipment.next_attempt,
                                            "remote_opted_out": shipment.opted_out, "state": state},
                                      created_at=now))
        return {"owner": "bot", "state": state, "remote_status": shipment.status}

    # ---- events ---------------------------------------------------------------------------
    async def events_after(self, op: OperatorView, after: int, limit: int = 200) -> list[dict[str, Any]]:
        async with self._sm() as session:
            rows = (await session.execute(select(TimelineEvent).where(
                TimelineEvent.id > after, *self._scope(op, TimelineEvent.tenant_id))
                .order_by(TimelineEvent.id).limit(limit))).scalars().all()
        return [_event_json(e) for e in rows]

    async def last_event_id(self) -> int:
        async with self._sm() as session:
            return (await session.execute(select(func.max(TimelineEvent.id)))).scalar_one() or 0

    # ---- policy ---------------------------------------------------------------------------
    async def policies(self, op: OperatorView) -> list[dict[str, Any]]:
        async with self._sm() as session:
            brands = (await session.execute(select(NdrEvent.tenant_id, NdrEvent.brand).distinct().where(
                *self._scope(op, NdrEvent.tenant_id)))).all()
            rows = {(p.tenant_id, p.brand): p for p in (await session.execute(select(BrandPolicy).where(
                *self._scope(op, BrandPolicy.tenant_id)))).scalars()}
            names = dict((await session.execute(select(Tenant.id, Tenant.name))).all())
        out = []
        for tenant_id, brand in sorted(brands, key=lambda b: (names.get(b[0], ""), b[1] or "")):
            p = rows.get((tenant_id, brand or ""))
            out.append({"tenant_id": tenant_id, "tenant": names.get(tenant_id), "brand": brand or "",
                        "version": p.version if p else 0,
                        "allowed_actions": sorted(p.allowed_actions) if p else POLICY_ACTIONS,
                        "enabled_languages": p.enabled_languages if p else LANGS,
                        "tone": p.tone if p else "friendly", "tones": ["friendly", "formal"],
                        "support_contact": p.support_contact if p else None,
                        "locked": ["STOP / opt-out", "explicit consent", "date window and Sundays", "PIN serviceability",
                                   "no refunds, discounts or free delivery"]})
        return out

    async def set_policy(self, op: OperatorView, tenant_id: str, brand: str, body: dict[str, Any]) -> dict[str, Any]:
        if op.role != "admin":
            raise OpsError(403, "forbidden", "Only an admin can change brand policy.")
        if not op.can(tenant_id):
            raise OpsError(404, "not_found", "Brand not found.")
        actions = body.get("allowed_actions")
        langs = body.get("enabled_languages")
        if not isinstance(actions, list) or any(a not in POLICY_ACTIONS for a in actions):
            raise OpsError(422, "bad_actions", f"Allowed actions must be a subset of {POLICY_ACTIONS}.")
        if not isinstance(langs, list) or not langs or any(lang not in LANGS for lang in langs):
            raise OpsError(422, "bad_languages", f"Enabled languages must be a non-empty subset of {LANGS}.")
        tone = body.get("tone", "friendly")
        if tone not in ("friendly", "formal"):
            raise OpsError(422, "bad_tone", "Tone must be friendly or formal.")
        contact = body.get("support_contact")
        if contact is not None and (not isinstance(contact, str) or len(contact) > 120):
            raise OpsError(422, "bad_contact", "Support contact must be text up to 120 characters.")
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            p = (await session.execute(select(BrandPolicy).where(BrandPolicy.tenant_id == tenant_id,
                                                                 BrandPolicy.brand == brand))).scalar_one_or_none()
            if p is None:
                p = BrandPolicy(tenant_id=tenant_id, brand=brand, version=0, allowed_actions=[], enabled_languages=[],
                                updated_at=now)
                session.add(p)
            p.version = (p.version or 0) + 1
            p.allowed_actions, p.enabled_languages, p.support_contact = sorted(set(actions)), list(dict.fromkeys(langs)), contact
            p.tone = tone
            p.updated_at = now
            session.add(TimelineEvent(tenant_id=tenant_id, conversation_id=None, actor=op.actor,
                                      event_type="policy.updated", data={"brand": brand, "version": p.version,
                                                                         "allowed_actions": p.allowed_actions,
                                                                         "enabled_languages": p.enabled_languages,
                                                                         "tone": p.tone},
                                      created_at=now))
            version = p.version
        return {"brand": brand, "version": version}


# ---- pure helpers ----------------------------------------------------------------------------
def _event_json(e: TimelineEvent) -> dict[str, Any]:
    return {"id": e.id, "conversation_id": e.conversation_id, "tenant_id": e.tenant_id, "actor": e.actor,
            "event_type": e.event_type, "data": e.data, "at": iso(e.created_at)}


def _rule_checks(action: str) -> list[str]:
    return {
        "reattempt": ["date within today..+3 in IST", "not a Sunday", "slot is morning/afternoon/evening",
                      "re-validated at confirmation"],
        "address": ["line1, landmark, city and PIN present", "PIN is 6 ASCII digits", "PIN serviceable (TMS lookup)"],
        "prepaid": ["brand allows prepaid", "order was COD", "no payment details collected"],
        "rto": ["explicit return request", "read back and confirmed", "not inferred from doubt or a courier remark"],
    }.get(action, [])


def _safe_evidence(evidence: dict[str, Any] | None) -> dict[str, Any]:
    allowed = {"source", "http_status", "remote_status", "payment_mode", "next_attempt", "payment_link_present",
               "new_remote_events", "matched_event", "current_next_attempt", "foreign_events", "error", "last"}
    return {k: v for k, v in (evidence or {}).items() if k in allowed}


def _next_action(conv: Conversation, latest: Operation | None, opened, attempted, job: Job | None,
                 now: datetime) -> tuple[str, datetime | None, int]:
    if latest is not None and latest.status in ("UNKNOWN", "NEEDS_REVIEW", "FAILED", "DISPATCHING"):
        return "Check TMS", utc(latest.updated_at), 0
    if latest is not None and latest.status == "PENDING":
        return "Sending to TMS", utc(latest.next_check_at), 3
    if conv.opted_out:
        return "Suppressed: no contact", None, 9
    if opened is None:
        due = attempted + OUTREACH_TARGET if attempted else None
        return "Send opening", due, 1
    if conv.owner != "bot":
        return f"Owned by {conv.owner.split(':', 1)[-1]}", None, 2
    if conv.state in ("HANDOFF", "REVIEW"):
        return "Desk follow-up", None, 2
    if conv.state == "CLOSED":
        return "Closed politely: review if needed", None, 7
    if conv.state == "VERIFIED":
        return "Done: verified at TMS", None, 8
    if conv.state == "AWAITING_CONFIRMATION":
        return "Waiting for customer confirmation", utc(job.due_at) if job else None, 4
    if job is not None:
        return ("Reminder due" if job.job_type == "reminder" else "Handoff due"), utc(job.due_at), 5
    return "Waiting for customer", None, 6


KPI_FILTERS = {
    "eligible": lambda c, now: True,
    "contacted": lambda c, now: c["contacted_at"] is not None,
    "replied": lambda c, now: c["replied"],
    "resolved": lambda c, now: c["outcome_at"] is not None,
    "recovery": lambda c, now: bool(c["recovery"]),
    "rto": lambda c, now: c["rto"],
    "unknown": lambda c, now: c["next_action"] == "Check TMS",
    "nearing": lambda c, now: _outreach_status(c, now) == "nearing",
    "breached": lambda c, now: _outreach_status(c, now) == "breached",
    "suppressed": lambda c, now: c["opted_out"],
    "human": lambda c, now: c["owner"] != "bot",
}


def _outreach_status(c: dict[str, Any], now: datetime) -> str | None:
    if c["contacted_at"] is not None or c["opted_out"] or c["attempted_at"] is None:
        return None
    waited = now - datetime.fromisoformat(c["attempted_at"])
    if waited > OUTREACH_TARGET:
        return "breached"
    return "nearing" if waited >= NEARING else None


def _matches(c: dict[str, Any], f: dict[str, Any], now: datetime) -> bool:
    if f.get("kpi") and not KPI_FILTERS.get(f["kpi"], lambda c, n: False)(c, now):
        return False
    for key in ("brand", "reason", "state", "tenant"):
        if f.get(key) and c[key] != f[key]:
            return False
    if f.get("language"):
        if (c["language"] or "unknown") != f["language"]:
            return False
    if f.get("owner"):
        if f["owner"] == "bot" and c["owner"] != "bot":
            return False
        if f["owner"] == "human" and c["owner"] == "bot":
            return False
        if f["owner"] not in ("bot", "human") and c["owner"] != f["owner"]:
            return False
    if f.get("awb"):
        q = str(f["awb"]).strip().upper()
        if not c["awb_full"].upper().endswith(q):
            return False
    age = c["age_minutes"]
    if f.get("min_age_hours") not in (None, "") and (age is None or age < float(f["min_age_hours"]) * 60):
        return False
    if f.get("max_age_hours") not in (None, "") and (age is None or age > float(f["max_age_hours"]) * 60):
        return False
    return True


def _pct(n: int, d: int) -> float | None:
    return round(n / d, 4) if d else None


def metrics(cases: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    eligible = len(cases)
    contacted = [c for c in cases if c["contacted_at"]]
    replied = [c for c in contacted if c["replied"]]
    resolved = [c for c in cases if c["outcome_at"]]
    recovery = [c for c in cases if c["recovery"]]
    rto = [c for c in cases if c["rto"]]
    durations = sorted((datetime.fromisoformat(c["outcome_at"]) - datetime.fromisoformat(c["attempted_at"])).total_seconds()
                       / 60 for c in resolved if c["attempted_at"])
    unresolved_age = sorted(c["age_minutes"] for c in cases
                            if not c["outcome_at"] and not c["opted_out"] and c["age_minutes"] is not None)
    timed = [c for c in contacted if c["attempted_at"]]
    within = [c for c in timed if datetime.fromisoformat(c["contacted_at"]) - datetime.fromisoformat(c["attempted_at"])
              <= OUTREACH_TARGET]
    return {
        "cards": {
            "eligible": {"value": eligible, "label": "Eligible NDRs"},
            "contacted": {"value": len(contacted), "rate": _pct(len(contacted), eligible),
                          "label": "Contacted (opening sent; no channel delivery receipts)", "denominator": "eligible"},
            "replied": {"value": len(replied), "rate": _pct(len(replied), len(contacted)),
                        "label": "Replied", "denominator": "contacted"},
            "resolved": {"value": len(resolved), "rate": _pct(len(resolved), eligible),
                         "label": "Resolved (verified business decision)", "denominator": "eligible"},
            "recovery": {"value": len(recovery), "rate": _pct(len(recovery), eligible),
                         "label": "Recovery actions (potential rescue; booked ≠ delivered)", "denominator": "eligible"},
            "rto": {"value": len(rto), "label": "Confirmed returns (shown separately)"},
            "verified_rescues": {"value": None, "label": "Verified rescues (delivered)",
                                 "note": "Unavailable: the TMS feed has no final delivery events yet."},
            "median_resolution_minutes": {"value": round(statistics.median(durations), 1) if durations else None,
                                          "p90": round(durations[int(0.9 * (len(durations) - 1))], 1) if durations else None,
                                          "label": "Median time to resolve (attempt → verified outcome)",
                                          "kpi": "resolved"},
            "unresolved_age_minutes": {"value": statistics.median(unresolved_age) if unresolved_age else None,
                                       "label": "Median unresolved backlog age"},
            "nearing": {"value": sum(_outreach_status(c, now) == "nearing" for c in cases),
                        "label": "Not yet contacted, nearing 30 minutes"},
            "breached": {"value": sum(_outreach_status(c, now) == "breached" for c in cases),
                         "label": "Not contacted within 30 minutes"},
            "unknown": {"value": sum(c["next_action"] == "Check TMS" for c in cases),
                        "label": "Writes needing a TMS check"},
            "outreach_within_30": {"value": len(within), "rate": _pct(len(within), len(timed)),
                                   "label": "Opening within 30 min of the failed attempt", "denominator": "contacted with attempt time",
                                   "kpi": "contacted"},
            "cost_per_recovery": {"value": None, "label": "Cost per recovery",
                                  "note": "Unavailable: no model, channel or labour cost inputs recorded."},
        },
        "suppressed": sum(c["opted_out"] for c in cases),
        "missing_attempt_time": sum(c["attempted_at"] is None for c in cases),
    }


def breakdown(cases: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for c in cases:
        groups.setdefault(c[key] or "unknown", []).append(c)
    rows = []
    for name, items in sorted(groups.items()):
        contacted = sum(bool(c["contacted_at"]) for c in items)
        rows.append({"key": name, "eligible": len(items), "contacted": contacted,
                     "replied": sum(c["replied"] for c in items), "resolved": sum(bool(c["outcome_at"]) for c in items),
                     "recovery": sum(bool(c["recovery"]) for c in items), "rto": sum(c["rto"] for c in items),
                     "cost": None})
    return rows
