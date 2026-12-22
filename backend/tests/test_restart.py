"""P2 gate: a real worker process is killed after the TMS commits and before the response
arrives; a new worker process recovers the operation from remote history.

Processes: fake TMS HTTP server (stays up), worker #1 (killed), worker #2 (``--ops-once``).
Asserts remote side effects = 1, distinct operation keys = 1, success messages = 1.
"""
from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select

from app.clock import SystemClock
from app.config import Settings
from app.models import Message, Operation, Tenant, TimelineEvent
from app.rules import eligible_dates
from app.secrets import KeyResolver
from app.services import build_services
from app.tms.client import key_fingerprint
from app.tms.fake import synthetic_ndr

BACKEND = Path(__file__).resolve().parents[1]
KEY = "synthetic-restart-key-000000000000000000"
LEASE_SECONDS = 3


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait(predicate, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture
def fake_server():
    port = _free_port()
    proc = subprocess.Popen([sys.executable, "-m", "app.tms.fake_server", "--port", str(port)], cwd=BACKEND,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f"http://127.0.0.1:{port}"

    def up() -> bool:
        try:
            return httpx.get(f"{url}/__fake/health", timeout=1).status_code == 200
        except httpx.HTTPError:
            return False

    try:
        _wait(up, 20, "fake TMS server")
        yield url
    finally:
        proc.kill()
        proc.wait(timeout=10)


def _env(db_url: str, fake_url: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("TMS_", "DATABASE_URL", "APP_MODE"))}
    env.update({"APP_MODE": "fake", "DATABASE_URL": db_url, "TMS_PROVIDER": "fake_http", "TMS_FAKE_URL": fake_url,
                "TMS_KEY_RESTART": KEY, "OPERATION_LEASE_SECONDS": str(LEASE_SECONDS),
                "TMS_TIMEOUT_SECONDS": "60", "LOG_LEVEL": "INFO", "PYTHONUNBUFFERED": "1"})
    return env


async def test_worker_killed_after_tms_commit_recovers_exactly_once(tmp_path: Path, fake_server: str) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'restart.db').as_posix()}"
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.attributes.update(database_url=db_url, configure_logger=False)
    await asyncio.to_thread(command.upgrade, cfg, "head")  # env.py runs its own event loop

    # Seed the fake TMS (synthetic data only).
    ndr = synthetic_ndr(7, language="hinglish")
    httpx.post(f"{fake_server}/__fake/tenants", json={"api_key": KEY}).raise_for_status()
    httpx.post(f"{fake_server}/__fake/ndrs", json={"api_key": KEY, "ndr": ndr}).raise_for_status()

    settings = Settings(app_mode="fake", database_url=db_url, tms_provider="fake_http", tms_fake_url=fake_server)
    svc = build_services(settings, SystemClock(), keys=KeyResolver({"TMS_KEY_RESTART": KEY}))
    async with svc.sessionmaker() as s, s.begin():
        tenant = Tenant(name="restart", key_ref="TMS_KEY_RESTART", key_fingerprint=key_fingerprint(KEY),
                        data_source="fake_http", created_at=svc.clock.now())
        s.add(tenant)
    async with svc.tms_client(tenant) as c:
        stats = await svc.ingestion.poll(tenant, c)
    assert stats.new_conversations == 1
    async with svc.sessionmaker() as s:
        from app.models import Conversation

        conv_id = (await s.execute(select(Conversation.id))).scalar_one()

    # Customer confirms one proposal.
    booking = eligible_dates(svc.clock.now())[-1]
    proposal = await svc.operations.propose_reattempt(conv_id, booking, "afternoon")
    op = await svc.operations.confirm(conv_id, proposal.version)

    # The TMS will commit the write and then never answer.
    httpx.post(f"{fake_server}/__fake/faults", json={
        "method": "POST", "path": f"/v1/shipments/{ndr['awb']}/reattempt", "commit_then_drop": True,
        "hang_seconds": 120}).raise_for_status()

    def state() -> dict:
        return httpx.get(f"{fake_server}/__fake/state", params={"api_key": KEY, "awb": ndr["awb"]}).json()

    log1 = open(tmp_path / "worker1.log", "wb")
    worker = subprocess.Popen([sys.executable, "-m", "app.worker", "--no-poll", "--ops-interval", "0.2"],
                              cwd=BACKEND, env=_env(db_url, fake_server), stdout=log1, stderr=subprocess.STDOUT)
    try:
        _wait(lambda: state()["write_outcomes"].get("committed_then_dropped") == 1, 60, "TMS commit")
        async with svc.sessionmaker() as s:
            in_flight = await s.get(Operation, op.id)
        assert in_flight.status == "DISPATCHING" and in_flight.dispatched_at is not None
    finally:
        worker.kill()  # hard kill: no cleanup, response never recorded
        worker.wait(timeout=10)
        log1.close()

    async with svc.sessionmaker() as s:
        assert (await s.get(Operation, op.id)).status == "DISPATCHING"
        assert (await s.execute(select(func.count()).select_from(Message))).scalar_one() == 0

    time.sleep(LEASE_SECONDS + 1)
    restarted = subprocess.run([sys.executable, "-m", "app.worker", "--ops-once"], cwd=BACKEND,
                               env=_env(db_url, fake_server), capture_output=True, text=True, timeout=120)
    (tmp_path / "worker2.log").write_text(restarted.stdout + restarted.stderr)
    assert restarted.returncode == 0, restarted.stderr[-2000:]
    assert f"op {op.id[:8]} SUCCEEDED" in restarted.stdout

    remote = state()
    async with svc.sessionmaker() as s:
        final = await s.get(Operation, op.id)
        verified = (await s.execute(select(func.count()).select_from(TimelineEvent).where(
            TimelineEvent.correlation_id == op.id, TimelineEvent.event_type == "operation.verified"))).scalar_one()
        success = (await s.execute(select(Message).where(Message.kind == "reattempt.verified"))).scalars().all()
    await svc.engine.dispose()

    assert remote["effects"] == 1, "remote side effects"
    assert remote["idempotency_keys"] == [op.id], "distinct operation keys"
    assert remote["writes"] == 1, "recovery reconciled from history and did not resend"
    assert len(success) == 1, "success messages"
    assert verified == 1
    assert final.status == "SUCCEEDED" and final.remote_evidence["source"] == "timeline"
    assert remote["next_attempt"] == {"date": booking.isoformat(), "slot": "afternoon"}
    assert "recovered 1 operations" in restarted.stdout + restarted.stderr
