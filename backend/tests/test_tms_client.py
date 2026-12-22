"""TMS client: retries, Retry-After, terminal errors, write outcomes, safe logging."""
from __future__ import annotations

import logging
from datetime import timedelta
from email.utils import format_datetime

import httpx
import pytest

from app.observability import configure_logging
from app.tms.client import encode_body
from app.tms.errors import TMSAuthError, TMSInvalidRequest, TMSNotFound, TMSUnavailable
from app.tms.fake import Fault, synthetic_ndr
from tests.conftest import KEY_A, Env


def _seed_shipment(env: Env, awb: str = "SYNAWB0000001") -> str:
    env.tms.tenant(KEY_A).shipments[awb] = {"awb": awb, "status": "NDR", "timeline": [], "opted_out": False}
    return awb


async def test_429_waits_at_least_retry_after(env: Env) -> None:
    env.tms.add_fault(Fault(path="/v1/pincodes/411021", status=429, headers={"Retry-After": "7"}))
    async with env.svc.tms_client(env.tenant_a) as c:
        t0 = env.clock.now()
        p = await c.get_pincode("411021")
    assert p.serviceable is True and p.valid is True
    assert env.sleeper.delays and env.sleeper.delays[0] >= 7
    assert env.clock.now() - t0 >= timedelta(seconds=7)


async def test_429_retry_after_http_date(env: Env) -> None:
    when = env.clock.now() + timedelta(seconds=12)
    env.tms.add_fault(Fault(path="/v1/pincodes/411021", status=429, headers={"Retry-After": format_datetime(when, usegmt=True)}))
    async with env.svc.tms_client(env.tenant_a) as c:
        await c.get_pincode("411021")
    assert env.sleeper.delays[0] >= 11.9


async def test_transient_5xx_and_timeouts_retry_with_capped_backoff(env: Env) -> None:
    env.tms.add_fault(Fault(path="/v1/pincodes/411021", status=502, times=2))
    env.tms.add_fault(Fault(path="/v1/pincodes/411021", raise_error=httpx.ReadTimeout, times=1))
    async with env.svc.tms_client(env.tenant_a) as c:
        assert (await c.get_pincode("411021")).serviceable
    assert len(env.tms.calls) == 4
    policy = env.svc.retry
    assert all(0 <= d <= policy.max_delay for d in env.sleeper.delays)


async def test_retry_count_is_bounded(env: Env) -> None:
    env.tms.add_fault(Fault(path="/v1/pincodes/411021", status=500, times=100))
    async with env.svc.tms_client(env.tenant_a) as c:
        with pytest.raises(TMSUnavailable) as exc:
            await c.get_pincode("411021")
    assert exc.value.attempts == env.svc.retry.max_attempts
    assert len(env.tms.calls) == env.svc.retry.max_attempts


async def test_deadline_stops_retries(env: Env) -> None:
    env.tms.add_fault(Fault(path="/v1/pincodes/411021", status=429, headers={"Retry-After": "100"}, times=10))
    async with env.svc.tms_client(env.tenant_a) as c:
        with pytest.raises(TMSUnavailable):
            await c.get_pincode("411021")
    assert len(env.tms.calls) == 1  # waiting 100 s would exceed the 90 s deadline


@pytest.mark.parametrize("status, exc_type", [(401, TMSAuthError), (403, TMSAuthError), (404, TMSNotFound),
                                              (422, TMSInvalidRequest), (400, TMSInvalidRequest)])
async def test_terminal_errors_are_not_retried(env: Env, status: int, exc_type: type) -> None:
    env.tms.add_fault(Fault(path="/v1/pincodes/411021", status=status, times=5))
    async with env.svc.tms_client(env.tenant_a) as c:
        with pytest.raises(exc_type):
            await c.get_pincode("411021")
    assert len(env.tms.calls) == 1


async def test_invalid_key_is_terminal(env: Env) -> None:
    async with env.svc.tms_client_for_key("not-a-real-key") as c:
        with pytest.raises(TMSAuthError):
            await c.list_ndr()
    assert len(env.tms.calls) == 1


async def test_five_digit_pin_is_reported_invalid(env: Env) -> None:
    async with env.svc.tms_client(env.tenant_a) as c:
        p = await c.get_pincode("41102")
    assert p.valid is False and p.serviceable is False


# ---- writes -------------------------------------------------------------------------
BODY = encode_body({"date": "2026-12-23", "slot": "afternoon", "note": "Customer confirmed"})


async def test_write_success_sends_exact_bytes_and_key(env: Env) -> None:
    awb = _seed_shipment(env)
    async with env.svc.tms_client(env.tenant_a) as c:
        r = await c.write(awb, "reattempt", BODY, "op-uuid-1")
    assert r.status == "success"
    call = env.tms.writes()[0]
    assert call.idempotency_key == "op-uuid-1"
    assert call.body == {"date": "2026-12-23", "slot": "afternoon", "note": "Customer confirmed"}
    assert env.tms.tenant(KEY_A).shipments[awb]["next_attempt"] == {"date": "2026-12-23", "slot": "afternoon"}


async def test_lost_response_after_commit_is_unknown_and_not_retried(env: Env) -> None:
    awb = _seed_shipment(env)
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", commit_then_drop=True))
    async with env.svc.tms_client(env.tenant_a) as c:
        r = await c.write(awb, "reattempt", BODY, "op-uuid-2")
    assert r.status == "unknown"
    assert len(env.tms.writes()) == 1  # the client did not resend
    assert len(env.tms.tenant(KEY_A).shipments[awb]["timeline"]) == 1  # committed once remotely


async def test_server_side_dedup_on_same_key_and_bytes(env: Env) -> None:
    awb = _seed_shipment(env)
    async with env.svc.tms_client(env.tenant_a) as c:
        first = await c.write(awb, "reattempt", BODY, "op-uuid-3")
        again = await c.write(awb, "reattempt", BODY, "op-uuid-3")
    assert first.status == again.status == "success"
    assert len(env.tms.tenant(KEY_A).shipments[awb]["timeline"]) == 1


async def test_connect_error_is_not_sent(env: Env) -> None:
    awb = _seed_shipment(env)
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", raise_error=httpx.ConnectError))
    async with env.svc.tms_client(env.tenant_a) as c:
        r = await c.write(awb, "reattempt", BODY, "op-uuid-4")
    assert r.status == "not_sent"
    assert env.tms.tenant(KEY_A).shipments[awb]["timeline"] == []


async def test_write_5xx_is_unknown_and_not_retried(env: Env) -> None:
    awb = _seed_shipment(env)
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", status=503))
    async with env.svc.tms_client(env.tenant_a) as c:
        r = await c.write(awb, "reattempt", BODY, "op-uuid-5")
    assert r.status == "unknown" and r.http_status == 503
    assert len(env.tms.writes()) == 1


async def test_write_429_resends_same_bytes_and_key(env: Env) -> None:
    awb = _seed_shipment(env)
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", status=429,
                            headers={"Retry-After": "3"}))
    async with env.svc.tms_client(env.tenant_a) as c:
        r = await c.write(awb, "reattempt", BODY, "op-uuid-6")
    assert r.status == "success" and r.attempts == 2
    keys = {w.idempotency_key for w in env.tms.writes()}
    bodies = {str(w.body) for w in env.tms.writes()}
    assert keys == {"op-uuid-6"} and len(bodies) == 1
    assert env.sleeper.delays[0] >= 3


async def test_write_rejected_on_4xx(env: Env) -> None:
    async with env.svc.tms_client(env.tenant_a) as c:
        r = await c.write("UNKNOWN-AWB", "reattempt", BODY, "op-uuid-7")
    assert r.status == "rejected" and r.http_status == 404


async def test_write_rejects_unknown_action_locally(env: Env) -> None:
    async with env.svc.tms_client(env.tenant_a) as c:
        with pytest.raises(ValueError):
            await c.write("SYNAWB0000001", "refund", BODY, "op")
    assert env.tms.calls == []


# ---- privacy ------------------------------------------------------------------------
async def test_logs_never_contain_key_or_customer_data(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    canary_phone = "9876501234"
    ndr = synthetic_ndr(1)
    ndr["customer"]["phone"] = canary_phone
    env.tms.tenant(KEY_A).ndrs.append(ndr)
    env.tms.add_fault(Fault(path="/v1/ndr", status=500))
    configure_logging("DEBUG")  # production logging setup, at its most verbose
    logging.getLogger("recoverai").propagate = True
    with caplog.at_level(logging.DEBUG):
        async with env.svc.tms_client(env.tenant_a) as c:
            await env.svc.ingestion.poll(env.tenant_a, c)
            with pytest.raises(TMSNotFound):
                await c.get_shipment("NOPE-AWB-0001")
    text = caplog.text
    assert KEY_A not in text and canary_phone not in text and "Synthetic Person" not in text
    assert "Bearer" not in text
