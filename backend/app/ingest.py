"""NDR ingestion: polling, webhook hints and deduplicated persistence.

* Upsert on (tenant_id, ndr_id); create at most one conversation per event (unique
  ndr_event_id). Concurrent webhook and poll arrivals race on those constraints, so exactly
  one insert wins.
* Conversations start from feed data. Polling never fetches shipments one by one.
* Pagination has a visited-page guard and a monotonic next_page check. A loop stops the
  pass and records an alert with a safe cursor reference.
* Page numbers shift when records close mid-scan. If ``total`` shrinks during a pass, one
  immediate overlapping pass from page 1 runs; regular scheduled polls act as the
  reconciliation sweep.
* Webhook payloads are untrusted hints: only the AWB is read, and the event is re-fetched
  from the TMS with the tenant's own key.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clock import Clock
from app.models import Conversation, NdrEvent, OpsAlert, Tenant, new_id
from app.tms.client import TMSClient
from app.tms.errors import TMSAuthError, TMSError, TMSUnavailable
from app.tms.schemas import NdrRecord

logger = logging.getLogger("recoverai.ingest")
AWB_RE = re.compile(r"^[A-Za-z0-9\-]{4,64}$")
MAX_PAGES = 1000


@dataclass
class IngestResult:
    event_id: str | None
    created_event: bool
    created_conversation: bool
    invalid: bool = False


@dataclass
class PollStats:
    passes: int = 0
    pages: int = 0
    records: int = 0
    new_events: int = 0
    new_conversations: int = 0
    invalid_records: int = 0
    loop_detected: bool = False
    incomplete: bool = False
    alerts: list[str] = field(default_factory=list)


def _insert(session: AsyncSession, model: type):
    if session.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert(model)


class IngestionService:
    def __init__(self, sessionmaker: async_sessionmaker, clock: Clock) -> None:
        self._sm = sessionmaker
        self._clock = clock

    # ---- persistence ------------------------------------------------------------------
    async def ingest_record(self, tenant_id: str, raw: dict[str, Any], source: str,
                            *, status: str | None = None) -> IngestResult:
        try:
            rec = NdrRecord.model_validate(raw)
        except ValidationError:
            return IngestResult(None, False, False, invalid=True)
        effective_status = (rec.status or status or "open").lower()
        now = self._clock.now()
        async with self._sm() as session, session.begin():
            stmt = _insert(session, NdrEvent).values(
                id=new_id(), tenant_id=tenant_id, ndr_id=rec.ndr_id, awb=rec.awb, brand=rec.brand,
                reason_code=rec.reason_code, attempt_no=rec.attempt_no, attempted_at=rec.attempted_at,
                payment_mode=rec.payment_mode, preferred_language=rec.customer.preferred_language,
                status=effective_status, first_source=source, first_seen_at=now, last_seen_at=now,
                protected_customer=rec.customer.model_dump(exclude_none=True),
                protected_address=rec.address.model_dump(exclude_none=True),
                protected_courier_remark=(rec.courier_remark or None) and rec.courier_remark[:500],
            ).on_conflict_do_nothing(index_elements=["tenant_id", "ndr_id"]).returning(NdrEvent.id)
            event_id = (await session.execute(stmt)).scalar_one_or_none()
            created_event = event_id is not None
            if not created_event:
                event_id = (await session.execute(
                    select(NdrEvent.id).where(NdrEvent.tenant_id == tenant_id, NdrEvent.ndr_id == rec.ndr_id)
                )).scalar_one()
                await session.execute(
                    update(NdrEvent).where(NdrEvent.id == event_id).values(last_seen_at=now, status=effective_status)
                )
            created_conv = False
            if effective_status == "open":
                conv = _insert(session, Conversation).values(
                    id=new_id(), tenant_id=tenant_id, ndr_event_id=event_id, state="OPEN",
                    language=rec.customer.preferred_language, version=1, created_at=now,
                ).on_conflict_do_nothing(index_elements=["ndr_event_id"]).returning(Conversation.id)
                created_conv = (await session.execute(conv)).scalar_one_or_none() is not None
        return IngestResult(event_id, created_event, created_conv)

    async def alert(self, tenant_id: str | None, kind: str, detail: dict[str, Any]) -> None:
        async with self._sm() as session, session.begin():
            session.add(OpsAlert(tenant_id=tenant_id, kind=kind, detail=detail, created_at=self._clock.now()))
        logger.warning("alert %s %s", kind, detail)

    # ---- polling ----------------------------------------------------------------------
    async def poll(self, tenant: Tenant, client: TMSClient, *, status: str = "open",
                   per_page: int = 50) -> PollStats:
        stats = PollStats()
        while stats.passes < 2:
            stats.passes += 1
            shrank = await self._one_pass(tenant, client, status, per_page, stats)
            if stats.loop_detected or stats.incomplete or not shrank:
                break
            logger.info("ndr total shrank during pass; running overlapping pass")
        return stats

    async def _one_pass(self, tenant: Tenant, client: TMSClient, status: str, per_page: int,
                        stats: PollStats) -> bool:
        visited: set[int] = set()
        page: int | None = 1
        first_total: int | None = None
        shrank = False
        while page is not None:
            if page in visited or len(visited) >= MAX_PAGES:
                await self._loop_alert(tenant, status, page, page, stats)
                break
            visited.add(page)
            try:
                result = await client.list_ndr(status=status, page=page, per_page=per_page)
            except TMSAuthError:
                await self.alert(tenant.id, "tms_auth_failed", {"route": "/v1/ndr"})
                raise
            except (TMSUnavailable, TMSError) as exc:
                stats.incomplete = True
                await self.alert(tenant.id, "poll_incomplete",
                                 {"status": status, "page": page, "error": type(exc).__name__})
                break
            stats.pages += 1
            if first_total is None:
                first_total = result.total
            elif result.total is not None and first_total is not None and result.total < first_total:
                shrank = True
            for raw in result.data:
                stats.records += 1
                res = await self.ingest_record(tenant.id, raw, "poll", status=status)
                stats.invalid_records += res.invalid
                stats.new_events += res.created_event
                stats.new_conversations += res.created_conversation
            nxt = result.next_page
            if nxt is not None and nxt <= page:
                await self._loop_alert(tenant, status, page, nxt, stats)
                break
            page = nxt
        return shrank

    async def _loop_alert(self, tenant: Tenant, status: str, page: int | None, nxt: int | None,
                          stats: PollStats) -> None:
        stats.loop_detected = True
        cursor_ref = f"tenant={tenant.id[:8]} status={status} page={page} next_page={nxt}"
        stats.alerts.append(cursor_ref)
        await self.alert(tenant.id, "pagination_loop", {"cursor_ref": cursor_ref})

    # ---- webhook hints ----------------------------------------------------------------
    async def handle_webhook_hint(self, tenant: Tenant, client: TMSClient, payload: Any) -> PollStats:
        stats = PollStats(passes=1)
        awb = _extract_awb(payload)
        if awb is None:
            stats.invalid_records += 1
            return stats
        result = await client.find_ndr_by_awb(awb)
        stats.pages = 1
        for raw in result.data:
            stats.records += 1
            res = await self.ingest_record(tenant.id, raw, "webhook")
            stats.invalid_records += res.invalid
            stats.new_events += res.created_event
            stats.new_conversations += res.created_conversation
        return stats


def _extract_awb(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    candidates = [payload.get("awb")]
    data = payload.get("data")
    if isinstance(data, dict):
        candidates.append(data.get("awb"))
    for value in candidates:
        if isinstance(value, str) and AWB_RE.match(value):
            return value
    return None
