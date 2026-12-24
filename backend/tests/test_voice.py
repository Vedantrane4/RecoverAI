"""Bonus voice call, with a mock Twilio (no real call is ever placed in tests)."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import ValidationError

from app.clock import FakeClock
from app.config import Settings
from app.models import Conversation
from app.tms.fake import FakeTMS
from app.voice import VoiceDialer
from tests.test_eval_contract import KEY_1, Harness, seed

SID = "AC" + "0" * 32
TEST_PHONE = "+919000000001"


class MockTwilio:
    def __init__(self, status: int = 201) -> None:
        self.calls: list[dict] = []
        self.status = status
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append({"url": str(request.url), "auth": request.headers.get("authorization", ""),
                           "form": {k: v[0] for k, v in parse_qs(request.content.decode()).items()}})
        if self.status != 201:
            return httpx.Response(self.status, json={"code": 21219})
        return httpx.Response(201, json={"sid": "CA" + "1" * 32})


@pytest.fixture
async def h(tmp_path: Path, fake_clock: FakeClock):
    tms = FakeTMS(clock=fake_clock)
    tms.tenant(KEY_1)
    harness = await Harness(f"sqlite+aiosqlite:///{(tmp_path / 'v.db').as_posix()}", fake_clock, tms).init_db()
    harness.twilio = MockTwilio()
    harness.svc.safety.dialer = VoiceDialer(account_sid=SID, auth_token="secret-token", from_number="+15550000000",
                                            test_to_number=TEST_PHONE, max_per_day=2,
                                            transport=harness.twilio.transport)
    harness.svc.safety.voice_after = timedelta(minutes=40)
    yield harness
    await harness.close()


async def start(h: Harness, i: int, language: str = "hi") -> tuple[str, dict]:
    ndr = seed(h.tms, KEY_1, i, language=language)
    ndr["customer"]["phone"] = "9876501234"  # the customer's real-looking number must never be dialled
    return (await h.start(ndr["awb"])).json()["conversation_id"], ndr


async def test_silent_customer_gets_one_call_to_the_test_number_only(h: Harness) -> None:
    cid, ndr = await start(h, 1)
    h.clock.advance(timedelta(minutes=41))
    results = await asyncio.gather(h.svc.safety.run_due(), h.svc.safety.run_due())
    flat = [r for rs in results for r in rs]
    assert ("voice_call", "DONE", "called_test_number") in flat and ("reminder", "DONE", "sent") in flat
    [call] = h.twilio.calls
    assert call["form"]["To"] == TEST_PHONE and "9876501234" not in str(call)
    xml = call["form"]["Twiml"]
    assert "SyntheticBrand" in xml and "0 0 0 1" in xml and "Synthetic Person" not in xml and "Street" not in xml
    assert 'language="hi-IN"' in xml and "secret-token" not in str(call["form"])
    h.clock.advance(timedelta(hours=3))
    await h.svc.safety.run_due()
    assert len(h.twilio.calls) == 1  # never a second call for the shipment


@pytest.mark.parametrize("change", ["reply", "stop", "takeover"])
async def test_no_call_after_a_reply_stop_or_takeover(h: Harness, change: str) -> None:
    cid, _ = await start(h, 2, language="en")
    if change == "reply":
        await h.say(cid, "let me check")
    elif change == "stop":
        await h.say(cid, "STOP")
    else:
        conv = await h.svc.chat.resolve(cid, "eval")
        async with h.svc.sessionmaker() as s, s.begin():
            (await s.get(Conversation, conv)).owner = "operator:fatima"
    h.clock.advance(timedelta(minutes=41))
    await h.svc.safety.run_due()
    assert h.twilio.calls == []


async def test_daily_call_budget_is_enforced(h: Harness) -> None:
    for i in range(3, 6):
        await start(h, i, language="en")
    h.clock.advance(timedelta(minutes=41))
    results = await h.svc.safety.run_due()
    assert len(h.twilio.calls) == 2
    assert ("voice_call", "CANCELLED", "daily_call_budget") in results


async def test_failed_call_is_recorded_and_never_retried(h: Harness) -> None:
    h.twilio.status = 400
    await start(h, 6, language="ta")
    h.clock.advance(timedelta(minutes=41))
    results = await h.svc.safety.run_due()
    assert ("voice_call", "FAILED", "twilio_http_400") in results
    h.clock.advance(timedelta(hours=1))
    await h.svc.safety.run_due()
    assert len(h.twilio.calls) == 1


async def test_voice_is_off_by_default_and_needs_full_config(tmp_path: Path) -> None:
    assert Settings().voice_enabled is False
    with pytest.raises(ValidationError, match="VOICE_ENABLED needs"):
        Settings(voice_enabled=True, twilio_account_sid=SID)
    with pytest.raises(ValidationError):
        Settings(voice_test_to_number="9876501234")  # must be E.164
