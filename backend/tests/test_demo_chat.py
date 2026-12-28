"""Public demo chat: a reviewer opens the real customer chat on a fresh synthetic shipment.

Runs through the real FastAPI app, the real chat routes and the fake TMS, and checks the TMS write log.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.clock import FakeClock
from app.config import Settings
from app.db import Base
from app.main import create_app
from app.secrets import KeyResolver
from app.tms.fake import FakeTMS
from tests.conftest import FakeSleeper

DEMO_KEY = "demo-sandbox-key-00000000000000000000000"


class Demo:
    def __init__(self, tmp_path: Path, clock: FakeClock, *, per_ip: int = 50, per_day: int = 500,
                 register_key: bool = True, enabled: bool = True) -> None:
        self.tms = FakeTMS(clock=clock, serviceable_pincodes={"411021"})
        if register_key:
            self.tms.tenant(DEMO_KEY)
        self.app = create_app(
            Settings(app_mode="fake", database_url=f"sqlite+aiosqlite:///{(tmp_path / 'demo.db').as_posix()}",
                     demo_chat_enabled=enabled, demo_tms_key=DEMO_KEY if enabled else None,
                     demo_chat_per_ip_per_hour=per_ip, demo_chat_per_day=per_day),
            clock=clock, tms_transport=self.tms.transport, keys=KeyResolver({}), sleeper=FakeSleeper(clock))
        self.svc = self.app.state.services
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    async def init(self) -> "Demo":
        async with self.svc.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        return self

    async def close(self) -> None:
        await self.http.aclose()
        await self.svc.engine.dispose()

    async def start(self, scenario: str = "schedule", language: str = "en") -> httpx.Response:
        return await self.http.post("/api/demo/chat", json={"scenario": scenario, "language": language})

    async def say(self, url: str, text: str) -> list[str]:
        token = url.rsplit("/", 1)[-1]
        r = await self.http.post(f"/api/chat/{token}/messages", json={"text": text})
        assert r.status_code == 200, r.text
        return [m["text"] for m in r.json()["messages"]]

    def business_writes(self) -> list:
        return [w for w in self.tms.writes() if w.path.startswith("/v1/shipments/") and not w.path.endswith("/opt-out")]


@pytest.fixture
async def demo(tmp_path: Path, fake_clock: FakeClock):
    d = await Demo(tmp_path, fake_clock).init()
    yield d
    await d.close()


async def test_disabled_by_default_and_reported_as_such(tmp_path: Path, fake_clock: FakeClock) -> None:
    d = await Demo(tmp_path, fake_clock, enabled=False).init()
    try:
        assert (await d.http.get("/api/demo/status")).json() == {"enabled": False}
        r = await d.start()
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_enabled"
        assert d.tms.calls == []  # nothing reached the TMS
    finally:
        await d.close()


async def test_enabled_without_a_key_stays_off_and_does_not_break_startup(tmp_path: Path, fake_clock: FakeClock) -> None:
    tms = FakeTMS(clock=fake_clock)
    app = create_app(Settings(app_mode="fake", database_url=f"sqlite+aiosqlite:///{(tmp_path / 'nokey.db').as_posix()}",
                              demo_chat_enabled=True), clock=fake_clock, tms_transport=tms.transport,
                     keys=KeyResolver({}), sleeper=FakeSleeper(fake_clock))
    async with app.state.services.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        assert (await http.get("/api/demo/status")).json() == {"enabled": False}
        r = await http.post("/api/demo/chat", json={"scenario": "schedule", "language": "en"})
        assert r.status_code == 404 and tms.calls == []
    await app.state.services.engine.dispose()


async def test_demo_chat_is_the_real_agent_and_really_writes_to_the_tms(demo: Demo) -> None:
    assert (await demo.http.get("/api/demo/status")).json() == {"enabled": True}
    r = await demo.start("schedule", "hinglish")
    assert r.status_code == 200 and set(r.json()) == {"url"} and re.fullmatch(r"/c/[A-Za-z0-9_-]{43}", r.json()["url"])
    assert DEMO_KEY not in r.text  # the TMS key never reaches the browser
    url = r.json()["url"]
    view = (await demo.http.get(f"/api/chat{url[2:]}")).json()
    assert view["messages"] and "order" in view["messages"][0]["text"].lower()
    assert DEMO_KEY not in str(view)
    assert demo.business_writes() == []
    await demo.say(url, "kal subah")
    await demo.say(url, "Yes but wait")          # consent rules apply to the demo too
    assert demo.business_writes() == []
    await demo.say(url, "haan")
    [w] = demo.business_writes()
    assert w.path.endswith("/reattempt") and w.body["date"] == "2026-12-22" and w.body["slot"] == "morning"


@pytest.mark.parametrize("scenario,phrase", [("schedule", "Which day and time"), ("address", "address problem"),
                                             ("refused", "refused"), ("cod", "cash-on-delivery")])
async def test_each_scenario_opens_the_matching_conversation(demo: Demo, scenario: str, phrase: str) -> None:
    url = (await demo.start(scenario, "en")).json()["url"]
    first = (await demo.http.get(f"/api/chat{url[2:]}")).json()["messages"][0]["text"]
    assert phrase in first


@pytest.mark.parametrize("language,script", [("hi", r"[\u0900-\u097F]"), ("ta", r"[\u0B80-\u0BFF]"), ("en", None)])
async def test_opening_follows_the_chosen_language(demo: Demo, language: str, script: str) -> None:
    url = (await demo.start("schedule", language)).json()["url"]
    first = (await demo.http.get(f"/api/chat{url[2:]}")).json()["messages"][0]["text"]
    if script:
        assert re.search(script, first)
    else:  # English: neither Hindi nor Tamil script
        assert not re.search(r"[\u0900-\u097F\u0B80-\u0BFF]", first)


async def test_each_start_uses_a_fresh_shipment(demo: Demo) -> None:
    a = (await demo.start()).json()["url"]
    b = (await demo.start()).json()["url"]
    assert a != b
    awbs = {n["awb"] for n in demo.tms.tenant(DEMO_KEY).ndrs}
    assert len(awbs) == 2


async def test_per_visitor_limit(tmp_path: Path, fake_clock: FakeClock) -> None:
    d = await Demo(tmp_path, fake_clock, per_ip=3).init()
    try:
        assert [(await d.start()).status_code for _ in range(3)] == [200, 200, 200]
        r = await d.start()
        assert r.status_code == 429 and r.json()["error"]["code"] == "too_many"
        assert len(d.tms.tenant(DEMO_KEY).ndrs) == 3  # the refused request created nothing
    finally:
        await d.close()


async def test_daily_limit_counts_chats_across_visitors(tmp_path: Path, fake_clock: FakeClock) -> None:
    d = await Demo(tmp_path, fake_clock, per_day=2).init()
    try:
        assert [(await d.start()).status_code for _ in range(2)] == [200, 200]
        r = await d.start()
        assert r.status_code == 429 and r.json()["error"]["code"] == "daily_limit"
    finally:
        await d.close()


async def test_rejected_demo_key_is_a_generic_503_without_details(tmp_path: Path, fake_clock: FakeClock) -> None:
    d = await Demo(tmp_path, fake_clock, register_key=False).init()
    try:
        r = await d.start()
        assert r.status_code == 503 and DEMO_KEY not in r.text and "401" not in r.text
    finally:
        await d.close()


@pytest.mark.parametrize("body", [{"scenario": "refund", "language": "en"}, {"scenario": "schedule", "language": "fr"}, {}])
async def test_invalid_choices_are_rejected_before_any_tms_call(demo: Demo, body: dict[str, Any]) -> None:
    r = await demo.http.post("/api/demo/chat", json=body)
    assert r.status_code == 422
    assert demo.tms.calls == []
