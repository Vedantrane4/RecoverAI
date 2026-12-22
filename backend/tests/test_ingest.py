"""Ingestion: pagination faults, dedup, one conversation per event, tenant isolation, webhooks."""
from __future__ import annotations

import asyncio
import hashlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.main import create_app
from app.models import Conversation, NdrEvent, OpsAlert
from app.tms.errors import TMSAuthError
from app.tms.fake import Fault, synthetic_ndr
from tests.conftest import KEY_A, KEY_B, Env


async def _count(env: Env, model, tenant_id: str | None = None) -> int:
    async with env.svc.sessionmaker() as s:
        q = select(func.count()).select_from(model)
        if tenant_id:
            q = q.where(model.tenant_id == tenant_id)
        return (await s.execute(q)).scalar_one()


async def _poll(env: Env, tenant=None):
    tenant = tenant or env.tenant_a
    async with env.svc.tms_client(tenant) as c:
        return await env.svc.ingestion.poll(tenant, c)


def _seed(env: Env, n: int, key: str = KEY_A, start: int = 1) -> list[dict]:
    rows = [synthetic_ndr(i) for i in range(start, start + n)]
    env.tms.tenant(key).ndrs.extend(rows)
    return rows


def _list_calls(env: Env) -> list:
    return [c for c in env.tms.calls if c.path == "/v1/ndr"]


async def test_page_2_returns_500_once_is_retried_without_duplicates(env: Env) -> None:
    _seed(env, 120)
    env.tms.add_fault(Fault(path="/v1/ndr", query={"page": "2"}, status=500))
    stats = await _poll(env)
    assert stats.records == 120 and stats.new_events == 120 and stats.new_conversations == 120
    assert [c.query["page"] for c in _list_calls(env)] == ["1", "2", "2", "3"]
    assert await _count(env, NdrEvent) == 120
    assert await _count(env, Conversation) == 120
    again = await _poll(env)
    assert again.new_events == 0 and again.new_conversations == 0
    assert await _count(env, Conversation) == 120


async def test_repeated_next_page_stops_and_alerts_with_safe_cursor(env: Env) -> None:
    _seed(env, 120)
    env.tms.next_page_override = lambda page, nxt: 2 if page >= 2 else nxt
    stats = await _poll(env)
    assert stats.loop_detected is True
    assert len(_list_calls(env)) == 2  # page 1, page 2, then stop
    async with env.svc.sessionmaker() as s:
        alerts = (await s.execute(select(OpsAlert).where(OpsAlert.kind == "pagination_loop"))).scalars().all()
    assert len(alerts) == 1
    ref = alerts[0].detail["cursor_ref"]
    assert "page=2" in ref and "next_page=2" in ref
    assert KEY_A not in ref and "Synthetic" not in ref


async def test_webhook_dropped_next_poll_discovers_event_exactly_once(env: Env) -> None:
    _seed(env, 10)
    await _poll(env)
    # A new NDR arrives; its webhook is never delivered.
    _seed(env, 1, start=11)
    stats = await _poll(env)
    assert stats.new_events == 1 and stats.new_conversations == 1
    stats = await _poll(env)
    assert stats.new_events == 0
    assert await _count(env, Conversation) == 11


async def test_simultaneous_webhook_and_poll_create_one_conversation(env: Env) -> None:
    [row] = _seed(env, 1)
    async with env.svc.tms_client(env.tenant_a) as c1, env.svc.tms_client(env.tenant_a) as c2:
        await asyncio.gather(
            env.svc.ingestion.poll(env.tenant_a, c1),
            env.svc.ingestion.handle_webhook_hint(env.tenant_a, c2, {"event": "ndr.created", "data": {"awb": row["awb"]}}),
            env.svc.ingestion.handle_webhook_hint(env.tenant_a, c2, {"awb": row["awb"]}),
        )
    assert await _count(env, NdrEvent) == 1
    assert await _count(env, Conversation) == 1


async def test_out_of_order_webhook_after_poll_no_duplicate(env: Env) -> None:
    """Challenge 26."""
    [row] = _seed(env, 1)
    await _poll(env)
    async with env.svc.tms_client(env.tenant_a) as c:
        stats = await env.svc.ingestion.handle_webhook_hint(env.tenant_a, c, {"data": {"awb": row["awb"]}})
    assert stats.new_events == 0 and stats.new_conversations == 0
    assert await _count(env, Conversation) == 1


async def test_webhook_payload_is_untrusted(env: Env) -> None:
    [row] = _seed(env, 1)
    forged = {"awb": row["awb"], "ndr_id": "FORGED", "customer": {"phone": "1112223334"}, "reason_code": "X"}
    async with env.svc.tms_client(env.tenant_a) as c:
        await env.svc.ingestion.handle_webhook_hint(env.tenant_a, c, forged)
        bad = await env.svc.ingestion.handle_webhook_hint(env.tenant_a, c, {"awb": "../../etc"})
    assert bad.invalid_records == 1
    async with env.svc.sessionmaker() as s:
        ev = (await s.execute(select(NdrEvent))).scalar_one()
    assert ev.ndr_id == row["ndr_id"] and ev.protected_customer["phone"] == "0000000000"


async def test_closed_event_from_webhook_starts_no_conversation(env: Env) -> None:
    row = synthetic_ndr(5, status="closed")
    env.tms.tenant(KEY_A).ndrs.append(row)
    async with env.svc.tms_client(env.tenant_a) as c:
        await env.svc.ingestion.handle_webhook_hint(env.tenant_a, c, {"awb": row["awb"]})
    assert await _count(env, NdrEvent) == 1
    assert await _count(env, Conversation) == 0


async def test_2000_open_records_take_40_list_calls_and_no_shipment_reads(env: Env) -> None:
    _seed(env, 2000)
    stats = await _poll(env)
    assert stats.pages == 40 and stats.new_conversations == 2000
    assert len(_list_calls(env)) == 40
    assert not [c for c in env.tms.calls if c.path.startswith("/v1/shipments")]
    assert all(c.outcome != "throttled" for c in env.tms.calls)
    # 40 calls at 25 background slots per minute: the poller paced itself across windows.
    assert env.sleeper.delays


async def test_page_shift_while_records_close_is_reconciled(env: Env) -> None:
    rows = _seed(env, 120)
    closed = {"done": False}

    def close_some(status: str, page: int) -> None:
        # Right after page 1 is served, 10 records on page 1 close; later pages shift left.
        if page == 2 and not closed["done"]:
            for r in rows[:10]:
                r["status"] = "closed"
            closed["done"] = True

    env.tms.on_list_page = close_some
    stats = await _poll(env)
    assert stats.passes == 2  # total shrank, so an overlapping pass ran
    open_ids = {r["ndr_id"] for r in rows if r.get("status", "open") == "open"}
    async with env.svc.sessionmaker() as s:
        seen = set((await s.execute(select(NdrEvent.ndr_id))).scalars())
    assert open_ids <= seen


async def test_two_tenants_same_awb_are_isolated(env: Env) -> None:
    """Challenge 11 (ingestion part): same AWB under two keys."""
    a = synthetic_ndr(1, awb="SHAREDAWB0001")
    b = dict(synthetic_ndr(1, awb="SHAREDAWB0001"), ndr_id="NDR-OTHER-0001")
    env.tms.tenant(KEY_A).ndrs.append(a)
    env.tms.tenant(KEY_B).ndrs.append(b)
    await _poll(env, env.tenant_a)
    await _poll(env, env.tenant_b)
    assert await _count(env, NdrEvent, env.tenant_a.id) == 1
    assert await _count(env, NdrEvent, env.tenant_b.id) == 1
    assert await _count(env, Conversation, env.tenant_a.id) == 1
    assert await _count(env, Conversation, env.tenant_b.id) == 1
    # Same ndr_id under two tenants is still two events.
    env.tms.tenant(KEY_B).ndrs.append(dict(a))
    await _poll(env, env.tenant_b)
    assert await _count(env, NdrEvent, env.tenant_b.id) == 2
    fps = {c.tenant_key_fingerprint for c in _list_calls(env)}
    assert len(fps) == 2


async def test_poll_incomplete_when_page_keeps_failing_then_recovers(env: Env) -> None:
    _seed(env, 120)
    env.tms.add_fault(Fault(path="/v1/ndr", query={"page": "2"}, status=500, times=env.svc.retry.max_attempts))
    stats = await _poll(env)
    assert stats.incomplete and stats.new_events == 50
    stats = await _poll(env)
    assert not stats.incomplete and stats.new_events == 70
    assert await _count(env, Conversation) == 120


async def test_auth_failure_alerts_and_raises(env: Env) -> None:
    env.tms.add_fault(Fault(path="/v1/ndr", status=401))
    with pytest.raises(TMSAuthError):
        await _poll(env)
    async with env.svc.sessionmaker() as s:
        kinds = set((await s.execute(select(OpsAlert.kind))).scalars())
    assert "tms_auth_failed" in kinds


async def test_invalid_records_are_skipped_and_counted(env: Env) -> None:
    _seed(env, 3)
    env.tms.tenant(KEY_A).ndrs.append({"awb": "NOID00001"})
    stats = await _poll(env)
    assert stats.invalid_records == 1 and stats.new_events == 3


async def test_feed_fields_are_stored_and_pii_kept_in_protected_columns(env: Env) -> None:
    _seed(env, 1)
    await _poll(env)
    async with env.svc.sessionmaker() as s:
        ev = (await s.execute(select(NdrEvent))).scalar_one()
        conv = (await s.execute(select(Conversation))).scalar_one()
    assert ev.reason_code == "CUSTOMER_NOT_REACHABLE" and ev.attempted_at is not None
    assert ev.first_source == "poll" and ev.status == "open"
    assert ev.protected_customer["name"].startswith("Synthetic") and ev.protected_address["pincode"] == "999999"
    assert conv.state == "OPEN" and conv.ndr_event_id == ev.id and conv.tenant_id == env.tenant_a.id


# ---- webhook route ------------------------------------------------------------------
def test_webhook_route_requires_known_token_and_reads_from_tms(sqlite_url: str, fake_clock) -> None:
    from app.config import Settings
    from app.db import Base
    from app.models import Tenant
    from app.secrets import KeyResolver
    from app.tms.client import key_fingerprint
    from app.tms.fake import FakeTMS
    from tests.conftest import FakeSleeper

    tms = FakeTMS(clock=fake_clock)
    row = synthetic_ndr(1)
    tms.tenant(KEY_A).ndrs.append(row)
    token = "t" * 43
    app = create_app(Settings(app_mode="fake", database_url=sqlite_url), clock=fake_clock,
                     tms_transport=tms.transport, keys=KeyResolver({"TMS_KEY_A": KEY_A}),
                     sleeper=FakeSleeper(fake_clock))
    svc = app.state.services

    async def setup() -> None:
        async with svc.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with svc.sessionmaker() as s, s.begin():
            s.add(Tenant(name="a", key_ref="TMS_KEY_A", key_fingerprint=key_fingerprint(KEY_A),
                         webhook_token_hash=hashlib.sha256(token.encode()).hexdigest(), created_at=fake_clock.now()))

    async def conversations() -> int:
        async with svc.sessionmaker() as s:
            return (await s.execute(select(func.count()).select_from(Conversation))).scalar_one()

    with TestClient(app) as c:
        c.portal.call(setup)
        assert c.post("/api/webhooks/tms/" + "x" * 43, json={"awb": row["awb"]}).status_code == 404
        assert c.post("/api/webhooks/tms/short", json={"awb": row["awb"]}).status_code == 404
        assert c.post(f"/api/webhooks/tms/{token}", content=b"x" * 20000).status_code == 413
        r = c.post(f"/api/webhooks/tms/{token}", json={"event": "ndr.created", "data": {"awb": row["awb"]}})
        assert r.status_code == 202
        assert c.portal.call(conversations) == 1
    assert [call.query for call in tms.calls if call.path == "/v1/ndr"] == [{"awb": row["awb"]}]
