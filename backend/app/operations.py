"""Durable operation ledger for shipment mutations (P2: confirmed rescheduling end to end).

Lifecycle::

    propose (vN, PENDING) --confirm--> Operation PENDING  (one per tenant + NDR + version)
        --claim lease--> DISPATCHING --guards--> snapshot persisted --> POST with Idempotency-Key = op.id
            success ............................................. SUCCEEDED (+1 verified event, +1 reply)
            4xx ................................................. FAILED -> desk
            not_sent (connect error, 429 exhausted) ............. PENDING again (same bytes, same key)
            unknown (timeout, dropped response, 5xx) ............ UNKNOWN -> reconcile
    reconcile: read the shipment timeline and compare with the pre-write snapshot
            our new event + current state matches ............... SUCCEEDED
            no new event ........................................ resend same bytes + same key (server dedups),
                                                                  only if guards still pass; else desk
            someone else's new event / ours superseded .......... NEEDS_REVIEW (never resend)
    restart: DISPATCHING with an expired lease becomes UNKNOWN if it may have been sent, PENDING if not.

Guards (owner == bot, not opted out, proposal still the latest confirmed version) are checked at
confirmation and again before every external send, so a stale action is never replayed after
STOP, takeover or changed consent. A local unique constraint cannot stop duplicates at the
courier; correctness relies on the TMS honouring the Idempotency-Key, which was confirmed live.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
import weakref
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, AsyncIterator, Callable

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clock import Clock
from app.models import Conversation, Message, NdrEvent, OpsAlert, Operation, Proposal, Tenant, TimelineEvent
from app.actions import SPECS, reply_params
from app.policies import allowed_actions
from app.rules import SUPPORTED_ACTIONS
from app.templates import render
from app.tms.client import TMSClient, WriteResult, encode_body
from app.tms.errors import TMSError
from app.tms.schemas import Shipment

logger = logging.getLogger("recoverai.operations")

BLOCKED_STATES = {"HUMAN", "CLOSED", "OPTED_OUT"}
TERMINAL = {"SUCCEEDED", "FAILED", "NEEDS_REVIEW", "CANCELLED"}


class GuardError(Exception):
    """A confirmation or dispatch was refused. ``code`` is safe to show to operators."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class OperationPolicy:
    lease: timedelta = timedelta(seconds=30)
    max_send_attempts: int = 4
    max_reconcile_checks: int = 4
    recheck_delays: tuple[float, ...] = (5.0, 30.0, 120.0, 600.0)


_CONV_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = (
    weakref.WeakKeyDictionary()
)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def _entry_fp(entry: Any) -> str:
    # Fingerprint, not content: timeline details can include addresses.
    return _sha(f"{entry.at.isoformat() if entry.at else ''}|{entry.event}|{entry.detail or ''}")


class OperationService:
    def __init__(self, sessionmaker: async_sessionmaker, clock: Clock,
                 client_factory: Callable[[Tenant], TMSClient], *, worker_id: str,
                 policy: OperationPolicy = OperationPolicy(), data_source: str | None = None) -> None:
        self._sm = sessionmaker
        self._clock = clock
        self._client_factory = client_factory
        self.worker_id = worker_id
        self.policy = policy
        # When set, recovery and the due-queue only touch tenants of this TMS data source.
        self.data_source = data_source

    # ---- locking ----------------------------------------------------------------------
    @asynccontextmanager
    async def _conversation(self, conversation_id: str) -> AsyncIterator[tuple[AsyncSession, Conversation]]:
        """Serialise all decisions for one conversation (process lock + row lock on PostgreSQL)."""
        locks = _CONV_LOCKS.setdefault(asyncio.get_running_loop(), {})
        lock = locks.setdefault(conversation_id, asyncio.Lock())
        async with lock:
            async with self._sm() as session, session.begin():
                q = select(Conversation).where(Conversation.id == conversation_id)
                if session.bind.dialect.name == "postgresql":
                    q = q.with_for_update()
                conv = (await session.execute(q)).scalar_one_or_none()
                if conv is None:
                    raise GuardError("conversation_not_found")
                yield session, conv

    # ---- proposals --------------------------------------------------------------------
    async def propose_reattempt(self, conversation_id: str, booking_date: date, slot: str,
                                *, actor: str = "bot") -> Proposal:
        return await self.propose(conversation_id, "reattempt",
                                  {"date": booking_date.isoformat(), "slot": slot}, actor=actor)

    async def propose(self, conversation_id: str, action: str, payload: dict[str, Any],
                      *, actor: str = "bot") -> Proposal:
        """Create read-back proposal vN+1 (superseding any pending one). Nothing is written yet."""
        spec = SPECS.get(action)
        if spec is None or action not in SUPPORTED_ACTIONS:
            raise GuardError("action_not_supported")
        problems = spec.validate(payload, self._clock.now())
        if problems:
            raise GuardError(problems[0])
        async with self._conversation(conversation_id) as (session, conv):
            self._guard_conversation(conv)
            await self._guard_brand(session, conv, action)
            now = self._clock.now()
            latest = (await session.execute(select(func.max(Proposal.version))
                                            .where(Proposal.conversation_id == conv.id))).scalar_one()
            await session.execute(update(Proposal).where(Proposal.conversation_id == conv.id,
                                                         Proposal.status == "PENDING").values(status="SUPERSEDED"))
            proposal = Proposal(tenant_id=conv.tenant_id, conversation_id=conv.id, ndr_event_id=conv.ndr_event_id,
                                version=(latest or 0) + 1, action=action, payload=payload, status="PENDING",
                                created_at=now)
            session.add(proposal)
            conv.state = "AWAITING_CONFIRMATION"
            conv.version = proposal.version
            await session.flush()
            self._timeline(session, conv, actor, "proposal.created", proposal.id,
                           {"version": proposal.version, "action": action, **spec.safe_summary(payload)})
        return proposal

    async def _guard_brand(self, session: AsyncSession, conv: Conversation, action: str) -> None:
        brand = (await session.execute(select(NdrEvent.brand).where(NdrEvent.id == conv.ndr_event_id))).scalar_one()
        if action not in await allowed_actions(session, conv.tenant_id, brand):
            raise GuardError("action_not_allowed")

    async def confirm(self, conversation_id: str, version: int | None, *, actor: str = "customer") -> Operation:
        """Bind explicit consent to proposal ``version``. Idempotent for concurrent confirmations."""
        try:
            return await self._confirm(conversation_id, version, actor)
        except IntegrityError:
            # Another process inserted the operation first; return it.
            async with self._sm() as session:
                op = (await session.execute(select(Operation).join(Proposal)
                                            .where(Proposal.conversation_id == conversation_id,
                                                   Proposal.version == version))).scalar_one_or_none()
            if op is None:
                raise
            return op

    async def _confirm(self, conversation_id: str, version: int | None, actor: str) -> Operation:
        async with self._conversation(conversation_id) as (session, conv):
            self._guard_conversation(conv)
            latest = (await session.execute(select(Proposal).where(Proposal.conversation_id == conv.id)
                                            .order_by(Proposal.version.desc()).limit(1))).scalar_one_or_none()
            if latest is None or version is None:
                raise GuardError("no_proposal")
            existing = (await session.execute(select(Operation).where(
                Operation.tenant_id == conv.tenant_id, Operation.ndr_event_id == conv.ndr_event_id,
                Operation.proposal_version == version))).scalar_one_or_none()
            if existing is not None:
                return existing
            if version != latest.version or latest.status != "PENDING":
                raise GuardError("stale_proposal")
            spec = SPECS.get(latest.action)
            if spec is None or latest.action not in SUPPORTED_ACTIONS:
                raise GuardError("action_not_supported")
            await self._guard_brand(session, conv, latest.action)  # policy may have changed since read-back
            now = self._clock.now()
            problems = spec.validate(latest.payload, now)  # revalidate at confirmation time
            if problems:
                raise GuardError(problems[0])
            awb = (await session.execute(select(NdrEvent.awb).where(NdrEvent.id == conv.ndr_event_id))).scalar_one()
            body = encode_body(spec.body(latest.payload))
            op = Operation(id=str(uuid.uuid4()), tenant_id=conv.tenant_id, ndr_event_id=conv.ndr_event_id,
                           conversation_id=conv.id, proposal_id=latest.id, proposal_version=latest.version,
                           action=latest.action, awb=awb, payload_bytes=body,
                           payload_hash=hashlib.sha256(body).hexdigest(), status="PENDING", attempts=0,
                           reconcile_checks=0, created_at=now, updated_at=now)
            session.add(op)
            latest.status, latest.confirmed_at, latest.confirmed_by = "CONFIRMED", now, actor
            conv.state = "APPLYING"
            await session.flush()
            self._timeline(session, conv, actor, "proposal.confirmed", latest.id, {"version": latest.version})
            self._timeline(session, conv, "system", "operation.created", op.id,
                           {"op": op.id[:8], "version": latest.version, "action": op.action})
        return op

    # ---- processing -------------------------------------------------------------------
    async def process(self, op_id: str) -> Operation:
        """Advance one operation as far as possible now (used by the chat handler and the worker)."""
        op = await self.get(op_id)
        if op.status == "PENDING":
            return await self.dispatch(op_id)
        if op.status == "UNKNOWN":
            return await self.reconcile(op_id)
        return op

    async def get(self, op_id: str) -> Operation:
        async with self._sm() as session:
            return (await session.execute(select(Operation).where(Operation.id == op_id))).scalar_one()

    async def _claim(self, op_id: str, from_status: str, *, count_attempt: bool) -> bool:
        now = self._clock.now()
        values: dict[str, Any] = {"status": "DISPATCHING", "lease_owner": self.worker_id,
                                  "lease_expires_at": now + self.policy.lease, "updated_at": now}
        if count_attempt:
            values["attempts"] = Operation.attempts + 1
        async with self._sm() as session, session.begin():
            result = await session.execute(update(Operation).where(
                Operation.id == op_id, Operation.status == from_status,
                or_(Operation.next_check_at.is_(None), Operation.next_check_at <= now)).values(**values))
            return result.rowcount == 1

    async def dispatch(self, op_id: str) -> Operation:
        if not await self._claim(op_id, "PENDING", count_attempt=True):
            return await self.get(op_id)
        op, tenant, blocked = await self._load_for_send(op_id)
        if blocked:
            return await self._cancel_or_review(op, blocked)
        try:
            factory_client = self._client_factory(tenant)
        except LookupError:
            return await self._review(op, "credential_unavailable", {})
        async with factory_client as client:
            if op.pre_snapshot is None:
                try:
                    shipment = await client.get_shipment(op.awb)
                except TMSError as exc:
                    return await self._defer(op, "PENDING", type(exc).__name__)
                snapshot = {"count": len(shipment.timeline), "seen": [_entry_fp(e) for e in shipment.timeline],
                            "next_attempt": shipment.next_attempt}
            else:
                snapshot = op.pre_snapshot
            # Persist the snapshot and the dispatch marker before the external call.
            await self._update(op.id, pre_snapshot=snapshot, dispatched_at=self._clock.now())
            result = await client.write(op.awb, SPECS[op.action].tms_path, op.payload_bytes, op.id)
        return await self._handle_write(op, result)

    async def reconcile(self, op_id: str) -> Operation:
        if not await self._claim(op_id, "UNKNOWN", count_attempt=False):
            return await self.get(op_id)
        op, tenant, blocked = await self._load_for_send(op_id)
        try:
            factory_client = self._client_factory(tenant)
        except LookupError:
            return await self._review(op, "unverified_credential_unavailable", {})
        async with factory_client as client:
            try:
                shipment = await client.get_shipment(op.awb)
            except TMSError as exc:
                return await self._defer(op, "UNKNOWN", type(exc).__name__, count_check=True)
            verdict, evidence = self._match(op, shipment)
            if verdict == "match":
                return await self._succeed(op, {**evidence, "source": "timeline"})
            if verdict in ("conflict", "superseded"):
                return await self._review(op, verdict, evidence)
            # verdict == "absent": no new event of ours (yet).
            if blocked:
                return await self._review(op, f"unverified_{blocked}", evidence)
            if op.reconcile_checks >= self.policy.max_reconcile_checks:
                return await self._review(op, "unverified_after_checks", evidence)
            await self._update(op.id, reconcile_checks=op.reconcile_checks + 1)
            # Same bytes, same key: the TMS returns the first response if it already committed.
            result = await client.write(op.awb, SPECS[op.action].tms_path, op.payload_bytes, op.id)
        op = await self.get(op.id)
        return await self._handle_write(op, result)

    async def recover(self) -> int:
        """Restart recovery: expired DISPATCHING leases become UNKNOWN (maybe sent) or PENDING (not sent)."""
        now = self._clock.now()
        scope = self._tenant_scope()
        async with self._sm() as session, session.begin():
            sent = await session.execute(update(Operation).where(
                Operation.status == "DISPATCHING", Operation.lease_expires_at < now, *scope,
                Operation.dispatched_at.is_not(None)).values(status="UNKNOWN", lease_owner=None,
                                                            lease_expires_at=None, next_check_at=None,
                                                            updated_at=now))
            unsent = await session.execute(update(Operation).where(
                Operation.status == "DISPATCHING", Operation.lease_expires_at < now, *scope,
                Operation.dispatched_at.is_(None)).values(status="PENDING", lease_owner=None,
                                                         lease_expires_at=None, updated_at=now))
            recovered = sent.rowcount + unsent.rowcount
        if recovered:
            logger.warning("recovered %d operations with expired leases", recovered)
        return recovered

    async def run_due(self) -> list[Operation]:
        await self.recover()
        now = self._clock.now()
        async with self._sm() as session:
            ids = (await session.execute(select(Operation.id).where(
                Operation.status.in_(("PENDING", "UNKNOWN")), *self._tenant_scope(),
                or_(Operation.next_check_at.is_(None), Operation.next_check_at <= now))
                .order_by(Operation.created_at))).scalars().all()
        return [await self.process(op_id) for op_id in ids]

    def _tenant_scope(self) -> list:
        if self.data_source is None:
            return []
        return [Operation.tenant_id.in_(select(Tenant.id).where(Tenant.data_source == self.data_source))]

    # ---- outcomes ---------------------------------------------------------------------
    async def _handle_write(self, op: Operation, result: WriteResult) -> Operation:
        if result.status == "success":
            spec = SPECS[op.action]
            body = result.body if isinstance(result.body, dict) else {}
            # Evidence keeps non-personal fields only (no address, no payment link).
            safe = {"remote_status": body.get("status"), "payment_mode": body.get("payment_mode"),
                    "next_attempt": body.get("next_attempt"), "payment_link_present": bool(body.get("payment_link"))}
            if spec.response_ok(body, _payload(op)):
                return await self._succeed(op, {"source": "write_response", "http_status": result.http_status, **safe})
            return await self._review(op, "response_mismatch", safe)
        if result.status == "rejected":
            return await self._fail(op, result.error_code or f"http_{result.http_status}")
        if result.status == "not_sent":
            # Nothing reached the TMS: clear the in-flight marker so guards can cancel cleanly.
            await self._update(op.id, dispatched_at=None)
            if op.attempts >= self.policy.max_send_attempts:
                return await self._review(op, "not_sent_after_retries", {"last": result.error_code})
            return await self._defer(op, "PENDING", result.error_code or "not_sent")
        # unknown: possibly committed. Reconcile from remote history: immediately the first time,
        # then with backoff.
        await self._event(op, "system", "operation.unknown", {"op": op.id[:8], "reason": result.error_code})
        fresh = await self.get(op.id)
        if fresh.reconcile_checks == 0:
            await self._update(op.id, status="UNKNOWN", last_error=(result.error_code or "unknown")[:64],
                               lease_owner=None, lease_expires_at=None, next_check_at=None)
            return await self.reconcile(op.id)
        return await self._defer(fresh, "UNKNOWN", result.error_code or "unknown")

    def _match(self, op: Operation, shipment: Shipment) -> tuple[str, dict[str, Any]]:
        spec = SPECS[op.action]
        payload = _payload(op)
        snap = op.pre_snapshot or {"seen": [], "count": 0}
        seen = set(snap.get("seen", []))
        new = [e for e in shipment.timeline if _entry_fp(e) not in seen]
        ours_idx = [i for i, e in enumerate(new) if e.event == spec.event and spec.entry_matches(e, payload)]
        evidence: dict[str, Any] = {"new_remote_events": len(new), "remote_status": shipment.status,
                                    "current_next_attempt": shipment.next_attempt}
        if ours_idx:
            later = new[ours_idx[0] + 1:]
            ours = new[ours_idx[0]]
            evidence["matched_event"] = {"event": ours.event, "at": ours.at.isoformat() if ours.at else None}
            if spec.state_matches(shipment, payload) and not any(e.event == spec.event for e in later):
                return "match", evidence
            return "superseded", evidence
        if new:
            evidence["foreign_events"] = sorted({e.event for e in new})
            return "conflict", evidence
        # A matching *old* state with no new event proves nothing (challenge 27).
        return "absent", evidence

    async def _succeed(self, op: Operation, evidence: dict[str, Any]) -> Operation:
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            row = await session.get(Operation, op.id)
            row.status, row.remote_evidence, row.resolved_at, row.updated_at = "SUCCEEDED", evidence, now, now
            row.lease_owner = row.lease_expires_at = row.next_check_at = None
            conv = await session.get(Conversation, op.conversation_id)
            self._timeline(session, conv, "system", "operation.verified", op.id,
                           {"op": op.id[:8], "version": op.proposal_version, "action": op.action,
                            **SPECS[op.action].safe_summary(_payload(op)), "source": evidence.get("source")})
            if conv.owner == "bot" and not conv.opted_out:
                conv.state = "VERIFIED"
                self._reply(session, conv, op, "verified")
        return await self.get(op.id)

    async def _review(self, op: Operation, reason: str, evidence: dict[str, Any]) -> Operation:
        return await self._close_unresolved(op, "NEEDS_REVIEW", reason, evidence, "review")

    async def _fail(self, op: Operation, code: str) -> Operation:
        return await self._close_unresolved(op, "FAILED", code, {"error": code}, "rejected")

    async def _cancel_or_review(self, op: Operation, blocked: str) -> Operation:
        if op.dispatched_at is None:
            now = self._clock.now()
            async with self._sm() as session, session.begin():
                row = await session.get(Operation, op.id)
                row.status, row.review_reason, row.resolved_at, row.updated_at = "CANCELLED", blocked, now, now
                row.lease_owner = row.lease_expires_at = None
                conv = await session.get(Conversation, op.conversation_id)
                self._timeline(session, conv, "system", "operation.cancelled", op.id,
                               {"op": op.id[:8], "reason": blocked})
            return await self.get(op.id)
        # Possibly sent already: never resend, but find out what happened.
        await self._update(op.id, status="UNKNOWN", lease_owner=None, lease_expires_at=None)
        return await self.reconcile(op.id)

    async def _close_unresolved(self, op: Operation, status: str, reason: str, evidence: dict[str, Any],
                                reply_kind: str) -> Operation:
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            row = await session.get(Operation, op.id)
            row.status, row.review_reason, row.remote_evidence = status, reason[:64], evidence
            row.resolved_at = row.updated_at = now
            row.lease_owner = row.lease_expires_at = row.next_check_at = None
            conv = await session.get(Conversation, op.conversation_id)
            self._timeline(session, conv, "system", f"operation.{status.lower()}", op.id,
                           {"op": op.id[:8], "reason": reason})
            session.add(OpsAlert(tenant_id=op.tenant_id, kind=f"operation_{status.lower()}",
                                 detail={"op": op.id[:8], "conversation": conv.id[:8], "reason": reason},
                                 created_at=now))
            if conv.owner == "bot" and not conv.opted_out:
                conv.state = "REVIEW"
                self._reply(session, conv, op, reply_kind)
        logger.warning("operation %s %s: %s", op.id[:8], status, reason)
        return await self.get(op.id)

    async def _defer(self, op: Operation, status: str, reason: str, *, count_check: bool = False) -> Operation:
        idx = min(op.reconcile_checks if count_check else max(op.attempts - 1, 0), len(self.policy.recheck_delays) - 1)
        values: dict[str, Any] = {"status": status, "last_error": reason[:64], "lease_owner": None,
                                  "lease_expires_at": None,
                                  "next_check_at": self._clock.now() + timedelta(seconds=self.policy.recheck_delays[idx])}
        if count_check:
            if op.reconcile_checks >= self.policy.max_reconcile_checks:
                return await self._review(op, "unverified_tms_unavailable", {"last": reason})
            values["reconcile_checks"] = op.reconcile_checks + 1
        await self._update(op.id, **values)
        return await self.get(op.id)

    # ---- helpers ----------------------------------------------------------------------
    async def _load_for_send(self, op_id: str) -> tuple[Operation, Tenant, str | None]:
        """Re-check guards immediately before any external send."""
        async with self._sm() as session:
            op = (await session.execute(select(Operation).where(Operation.id == op_id))).scalar_one()
            tenant = await session.get(Tenant, op.tenant_id)
            conv = await session.get(Conversation, op.conversation_id)
            latest_version = (await session.execute(select(func.max(Proposal.version))
                                                    .where(Proposal.conversation_id == conv.id))).scalar_one()
            proposal = await session.get(Proposal, op.proposal_id)
        blocked = None
        if conv.opted_out or conv.state == "OPTED_OUT":
            blocked = "opted_out"
        elif conv.owner != "bot":
            blocked = "human_owner"
        elif proposal.status != "CONFIRMED" or latest_version != op.proposal_version:
            blocked = "consent_changed"
        return op, tenant, blocked

    def _guard_conversation(self, conv: Conversation) -> None:
        if conv.opted_out or conv.state == "OPTED_OUT":
            raise GuardError("opted_out")
        if conv.owner != "bot":
            raise GuardError("human_owner")
        if conv.state in BLOCKED_STATES:
            raise GuardError("conversation_closed")

    async def _update(self, op_id: str, **values: Any) -> None:
        async with self._sm() as session, session.begin():
            await session.execute(update(Operation).where(Operation.id == op_id)
                                  .values(updated_at=self._clock.now(), **values))

    async def _event(self, op: Operation, actor: str, event_type: str, data: dict[str, Any]) -> None:
        async with self._sm() as session, session.begin():
            conv = await session.get(Conversation, op.conversation_id)
            self._timeline(session, conv, actor, event_type, None, data)

    def _timeline(self, session: AsyncSession, conv: Conversation, actor: str, event_type: str,
                  correlation_id: str | None, data: dict[str, Any]) -> None:
        session.add(TimelineEvent(tenant_id=conv.tenant_id, conversation_id=conv.id, actor=actor,
                                  event_type=event_type, correlation_id=correlation_id, data=data,
                                  created_at=self._clock.now()))

    def _reply(self, session: AsyncSession, conv: Conversation, op: Operation, outcome: str) -> None:
        kind = f"{op.action}.{outcome}"
        lang, text = render(kind, conv.language, **reply_params(op.action, _payload(op)))
        session.add(Message(tenant_id=conv.tenant_id, conversation_id=conv.id, direction="out", sender="bot",
                            send_id=f"op:{op.id}:{kind}", kind=kind, language=lang, protected_text=text,
                            created_at=self._clock.now()))


def _payload(op: Operation) -> dict[str, Any]:
    import json

    return json.loads(op.payload_bytes)
