from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

from app.clock import IST, FakeClock
from app.config import Settings
from app.db import Base
from app.main import create_app
from app.models import Tenant
from app.secrets import KeyResolver
from app.services import Services, build_services
from app.tms.client import RetryPolicy, key_fingerprint
from app.tms.fake import FakeTMS

# Tests must never inherit a developer's live configuration.
for _name in list(os.environ):
    if _name.upper() in {
        "APP_MODE", "DATABASE_URL", "TMS_PROVIDER", "TMS_BASE_URL", "MODEL_PROVIDER",
        "MODEL_API_KEY", "SESSION_SECRET", "ALLOWED_ORIGINS", "ENABLE_EVAL_ENDPOINTS", "VOICE_ENABLED",
    } or _name.upper().startswith(("TMS_KEY_", "TWILIO_", "VOICE_", "MODEL_", "COST_", "OPERATOR_")):
        os.environ.pop(_name)

# Optional PostgreSQL for integration tests (set in CI and docker compose).
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

KEY_A = "synthetic-key-tenant-a-0000000000000000"
KEY_B = "synthetic-key-tenant-b-1111111111111111"


@pytest.fixture
def sqlite_url(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}"


@pytest.fixture
def db_url(sqlite_url: str) -> str:
    return TEST_DATABASE_URL or sqlite_url


@pytest.fixture
def fake_settings(sqlite_url: str) -> Settings:
    return Settings(app_mode="fake", database_url=sqlite_url)


@pytest.fixture
def fake_clock() -> FakeClock:
    # Replay fixture time from the playbook: Monday 21 December 2026, 10:00 IST.
    return FakeClock(datetime(2026, 12, 21, 10, 0, tzinfo=IST))


@pytest.fixture
def client(fake_settings: Settings, fake_clock: FakeClock) -> TestClient:
    app = create_app(fake_settings, clock=fake_clock)
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@dataclass
class FakeSleeper:
    """Advances the fake clock instead of sleeping; records every requested delay."""

    clock: FakeClock
    delays: list[float] = field(default_factory=list)

    async def __call__(self, seconds: float) -> None:
        from datetime import timedelta

        self.delays.append(seconds)
        self.clock.advance(timedelta(seconds=max(0.0, seconds)))
        await asyncio.sleep(0)


@dataclass
class Env:
    svc: Services
    tms: FakeTMS
    clock: FakeClock
    sleeper: FakeSleeper
    tenant_a: Tenant
    tenant_b: Tenant


async def _reset_schema(url: str) -> None:
    import app.models  # noqa: F401

    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()


@pytest.fixture
async def env(db_url: str, fake_clock: FakeClock):
    await _reset_schema(db_url)
    tms = FakeTMS(clock=fake_clock, serviceable_pincodes={"411021"}, enforce_rate_limit=True)
    sleeper = FakeSleeper(fake_clock)
    settings = Settings(app_mode="fake", database_url=db_url)
    svc = build_services(settings, fake_clock, tms.transport,
                         keys=KeyResolver({"TMS_KEY_A": KEY_A, "TMS_KEY_B": KEY_B}), sleeper=sleeper,
                         retry=RetryPolicy())
    tenants = []
    async with svc.sessionmaker() as session, session.begin():
        for name, ref, key in (("tenant-a", "TMS_KEY_A", KEY_A), ("tenant-b", "TMS_KEY_B", KEY_B)):
            t = Tenant(name=name, key_ref=ref, key_fingerprint=key_fingerprint(key), created_at=fake_clock.now())
            session.add(t)
            tenants.append(t)
    tms.tenant(KEY_A)
    tms.tenant(KEY_B)
    yield Env(svc, tms, fake_clock, sleeper, tenants[0], tenants[1])
    await svc.engine.dispose()
