"""Fake clock, fake TMS, fake model, destination guard and migrations."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from app.clock import IST, FakeClock, SystemClock, to_ist
from app.llm.fake import FakeModel
from app.tms.destinations import DisallowedDestination, build_tms_url, path_segment
from app.tms.fake import FakeTMS

BACKEND = Path(__file__).resolve().parents[1]
BASE = "https://d2fx6o52qv8n2b.cloudfront.net"


# ---- clock --------------------------------------------------------------------------
def test_fake_clock_is_utc_and_advances(fake_clock: FakeClock) -> None:
    start = fake_clock.now()
    assert start.tzinfo == timezone.utc
    assert to_ist(start).strftime("%A %Y-%m-%d %H:%M") == "Monday 2026-12-21 10:00"
    fake_clock.advance(timedelta(minutes=20))
    assert fake_clock.now() - start == timedelta(minutes=20)
    with pytest.raises(ValueError):
        fake_clock.advance(timedelta(seconds=-1))


def test_clock_rejects_naive_datetimes() -> None:
    with pytest.raises(ValueError):
        FakeClock(datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        to_ist(datetime(2026, 1, 1))


def test_ist_midnight_boundary() -> None:
    clock = FakeClock(datetime(2026, 12, 21, 18, 29, 59, tzinfo=timezone.utc))
    assert to_ist(clock.now()).date().isoformat() == "2026-12-21"
    clock.advance(timedelta(seconds=1))
    assert to_ist(clock.now()).date().isoformat() == "2026-12-22"


def test_system_clock_is_aware() -> None:
    assert SystemClock().now().tzinfo is not None


# ---- destination guard --------------------------------------------------------------
def test_build_tms_url_accepts_relative_v1_paths() -> None:
    assert build_tms_url(BASE, "/v1/ndr") == f"{BASE}/v1/ndr"
    assert build_tms_url(BASE + "/", "/v1/shipments/" + path_segment("AWB123")) == f"{BASE}/v1/shipments/AWB123"


@pytest.mark.parametrize("path", ["https://evil.example/v1/ndr", "//evil.example/v1/ndr", "/v1/../admin",
                                  "/v2/ndr", "v1/ndr", "/v1/ndr?x=1"])
def test_build_tms_url_rejects_unsafe_paths(path: str) -> None:
    with pytest.raises(DisallowedDestination):
        build_tms_url(BASE, path)


def test_build_tms_url_rejects_unlisted_base() -> None:
    with pytest.raises(DisallowedDestination):
        build_tms_url("https://other-host.example", "/v1/ndr")


def test_path_segment_encodes_separators() -> None:
    assert path_segment("a/b?c") == "a%2Fb%3Fc"
    with pytest.raises(DisallowedDestination):
        path_segment("")


# ---- fake TMS -----------------------------------------------------------------------
def _synthetic_tms() -> FakeTMS:
    tms = FakeTMS(clock=FakeClock(datetime(2026, 12, 21, 10, 0, tzinfo=IST)), serviceable_pincodes={"411021"})
    t = tms.tenant("key-tenant-a")
    t.ndrs = [{"ndr_id": f"N{i}", "awb": f"SYN{i:04d}", "status": "open"} for i in range(1, 76)]
    t.shipments["SYN0001"] = {"awb": "SYN0001", "status": "ndr", "timeline": []}
    tms.tenant("key-tenant-b").shipments["SYN0001"] = {"awb": "SYN0001", "status": "ndr", "timeline": []}
    return tms


async def test_fake_tms_paginates_and_records_calls() -> None:
    tms = _synthetic_tms()
    async with httpx.AsyncClient(transport=tms.transport, base_url=BASE,
                                 headers={"Authorization": "Bearer key-tenant-a"}) as c:
        ids, page = [], 1
        while page is not None:
            body = (await c.get("/v1/ndr", params={"status": "open", "page": page, "per_page": 50})).json()
            ids += [n["ndr_id"] for n in body["data"]]
            page = body["next_page"]
    assert len(ids) == len(set(ids)) == 75
    assert [call.query["page"] for call in tms.calls] == ["1", "2"]


async def test_fake_tms_isolates_tenants_and_rejects_unknown_keys() -> None:
    tms = _synthetic_tms()
    async with httpx.AsyncClient(transport=tms.transport, base_url=BASE) as c:
        r = await c.post("/v1/shipments/SYN0001/reattempt",
                         json={"date": "2026-12-23", "slot": "afternoon", "note": "Customer confirmed"},
                         headers={"Authorization": "Bearer key-tenant-a", "Idempotency-Key": "op-1"})
        assert r.status_code == 200
        assert (await c.get("/v1/ndr", headers={"Authorization": "Bearer wrong"})).status_code == 401
    assert len(tms.tenants["key-tenant-a"].shipments["SYN0001"]["timeline"]) == 1
    assert tms.tenants["key-tenant-b"].shipments["SYN0001"]["timeline"] == []
    assert tms.writes()[0].idempotency_key == "op-1"
    assert all("key-tenant" not in c.tenant_key_fingerprint for c in tms.calls)


async def test_fake_tms_pincode_lookup_matches_sandbox_shape() -> None:
    tms = _synthetic_tms()
    async with httpx.AsyncClient(transport=tms.transport, base_url=BASE,
                                 headers={"Authorization": "Bearer key-tenant-a"}) as c:
        assert (await c.get("/v1/pincodes/411021")).json() == {"pincode": "411021", "valid": True, "serviceable": True}
        assert (await c.get("/v1/pincodes/110001")).json()["serviceable"] is False
        five = await c.get("/v1/pincodes/41102")
        assert five.status_code == 200 and five.json() == {"pincode": "41102", "valid": False, "serviceable": False}
        unauth = await c.get("/v1/ndr", headers={"Authorization": "Bearer nope"})
        assert unauth.status_code == 401 and unauth.json()["error"]["code"] == "UNAUTHORIZED"


# ---- fake model ---------------------------------------------------------------------
async def test_fake_model_records_prompts_and_never_acts() -> None:
    model = FakeModel()
    out = await model.classify("parso subah", {})
    assert out == {"intent": "unknown", "needs_clarification": True}
    assert model.prompts == ["parso subah"]


# ---- migrations ---------------------------------------------------------------------
def test_alembic_upgrade_and_downgrade(tmp_path: Path) -> None:
    db = tmp_path / "mig.db"
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.attributes["database_url"] = f"sqlite+aiosqlite:///{db.as_posix()}"
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert {"alembic_version", "tenants", "ndr_events", "conversations", "rate_reservations", "ops_alerts",
            "proposals", "operations", "timeline_events", "messages", "chat_sessions", "brand_policies", "jobs", "opt_outs", "operators", "operator_sessions"} <= tables
    with engine.connect() as conn:
        assert conn.exec_driver_sql("select version_num from alembic_version").scalar() == "0008_brand_tone"
    # The migration matches the ORM models exactly.
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    import app.models  # noqa: F401
    from app.db import Base

    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []
    command.downgrade(cfg, "base")
    assert set(inspect(engine).get_table_names()) == {"alembic_version"}
    engine.dispose()
