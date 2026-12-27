"""P6: authenticated desk console. Two independent browser sessions (separate cookie jars) against the
real app over ASGI, the in-process fake TMS and the fake clock.

Gate: from a KPI, open the underlying shipment, take over, send a permitted human message and verify the
timeline from a second browser. No bot message may race the operator.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

import app.chat_flows as chat_flows
from app.clock import FakeClock
from app.models import Message, Operator, Tenant
from app.ops import hash_password
from app.ops_routes import event_stream
from app.tms.client import key_fingerprint
from app.tms.fake import FakeTMS, Fault
from tests.test_eval_contract import KEY_1, KEY_2, Harness, seed

H = {"X-Requested-With": "recoverai"}
PASSWORD = "correct-horse-battery"


@pytest.fixture
async def h(tmp_path: Path, fake_clock: FakeClock):
    tms = FakeTMS(clock=fake_clock, serviceable_pincodes={"411021"})
    tms.tenant(KEY_1)
    tms.tenant(KEY_2)
    harness = await Harness(f"sqlite+aiosqlite:///{(tmp_path / 'p6.db').as_posix()}", fake_clock, tms).init_db()
    yield harness
    await harness.close()


async def tenant_id(h: Harness, key: str) -> str:
    async with h.svc.sessionmaker() as s:
        return (await s.execute(select(Tenant.id).where(Tenant.key_fingerprint == key_fingerprint(key)))).scalar_one()


async def add_operator(h: Harness, username: str, tenants: list[str], role: str = "operator") -> None:
    async with h.svc.sessionmaker() as s, s.begin():
        s.add(Operator(username=username, display_name=username.title(), password_hash=hash_password(PASSWORD),
                       role=role, tenant_ids=tenants, created_at=h.clock.now()))


async def browser(h: Harness, username: str) -> httpx.AsyncClient:
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=h.app), base_url="http://test")
    r = await c.post("/api/ops/login", json={"username": username, "password": PASSWORD}, headers=H)
    assert r.status_code == 200, r.text
    return c


async def eval_chat(h: Harness, i: int, key: str = KEY_1, language: str = "en", reason: str = "CUSTOMER_NOT_REACHABLE"):
    ndr = seed(h.tms, key, i, language=language, reason=reason)
    r = await h.start(ndr["awb"], key)
    assert r.status_code == 200
    return r.json()["conversation_id"], ndr


async def conv_of(h: Harness, cid: str) -> str:
    return await h.svc.chat.resolve(cid, "eval")


# ---- access ------------------------------------------------------------------------------
async def test_console_requires_login_and_csrf_header(h: Harness) -> None:
    anon = httpx.AsyncClient(transport=httpx.ASGITransport(app=h.app), base_url="http://test")
    for path in ("/api/ops/overview", "/api/ops/queue", "/api/ops/stream", "/api/ops/events", "/api/ops/me"):
        assert (await anon.get(path)).status_code == 401
    assert (await anon.post("/api/ops/login", json={"username": "x", "password": "y"})).status_code == 403
    await add_operator(h, "fatima", ["*"])
    bad = await anon.post("/api/ops/login", json={"username": "fatima", "password": "wrong"}, headers=H)
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_login"
    nobody = await anon.post("/api/ops/login", json={"username": "ghost", "password": "wrong"}, headers=H)
    # An unknown user gets exactly the same answer as a wrong password.
    assert nobody.status_code == 401 and nobody.json() == bad.json()
    b = await browser(h, "fatima")
    cid, _ = await eval_chat(h, 1)
    r = await b.post(f"/api/ops/conversations/{await conv_of(h, cid)}/takeover")  # no CSRF header
    assert r.status_code == 403
    await anon.aclose()
    await b.aclose()


async def test_session_cookie_is_httponly_and_strict(h: Harness) -> None:
    await add_operator(h, "fatima", ["*"])
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=h.app), base_url="http://test")
    r = await c.post("/api/ops/login", json={"username": "fatima", "password": PASSWORD}, headers=H)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/api" in cookie
    assert PASSWORD not in r.text
    env = (await c.get("/api/ops/me")).json()["environment"]
    assert env == {"tms": "fake", "model": "fake", "voice": False}  # labels the data source; no secrets
    await c.aclose()


async def test_cross_tenant_reads_writes_and_streams_are_blocked(h: Harness) -> None:
    cid_a, _ = await eval_chat(h, 2, KEY_1)
    cid_b, _ = await eval_chat(h, 3, KEY_2)
    await add_operator(h, "desk_a", [await tenant_id(h, KEY_1)])
    a = await browser(h, "desk_a")
    conv_b = await conv_of(h, cid_b)
    assert (await a.get(f"/api/ops/conversations/{conv_b}")).status_code == 404
    assert (await a.post(f"/api/ops/conversations/{conv_b}/takeover", headers=H)).status_code == 404
    assert (await a.post(f"/api/ops/conversations/{conv_b}/messages", json={"text": "hi"}, headers=H)).status_code == 404
    assert (await a.post(f"/api/ops/conversations/{conv_b}/release", headers=H)).status_code == 404
    q = (await a.get("/api/ops/queue")).json()
    assert q["total"] == 1 and q["items"][0]["conversation_id"] == await conv_of(h, cid_a)
    events = (await a.get("/api/ops/events?after=0")).json()["events"]
    assert events and all(e["conversation_id"] != conv_b for e in events)
    assert (await a.get("/api/ops/overview")).json()["cards"]["eligible"]["value"] == 1
    op = await h.svc.ops.operator_for(a.cookies.get("recoverai_ops"))
    calls = iter([False, True])
    streamed = [chunk async for chunk in event_stream(h.svc.ops, op, 0, lambda: _async(next(calls)), poll=0)]
    assert streamed and all(conv_b.encode() not in chunk for chunk in streamed)
    assert any(b"event: timeline" in chunk for chunk in streamed)
    await a.aclose()


async def _async(value):
    return value


# ---- the gate ----------------------------------------------------------------------------
async def test_gate_kpi_to_takeover_to_human_reply_seen_from_second_browser(h: Harness) -> None:
    done, done_ndr = await eval_chat(h, 4)
    await h.say(done, "tomorrow morning")
    await h.say(done, "yes")                                        # one verified booking
    waiting, _ = await eval_chat(h, 5)
    await add_operator(h, "fatima", ["*"])
    await add_operator(h, "karan", ["*"])
    first = await browser(h, "fatima")
    second = await browser(h, "karan")

    cards = (await first.get("/api/ops/overview")).json()["cards"]
    assert cards["contacted"]["value"] == 2 and cards["resolved"]["value"] == 1 and cards["recovery"]["value"] == 1
    assert cards["verified_rescues"]["value"] is None and "Unavailable" in cards["verified_rescues"]["note"]
    # The KPI card opens its underlying records.
    resolved = (await first.get("/api/ops/queue?kpi=resolved")).json()
    assert resolved["total"] == cards["resolved"]["value"]
    contacted = (await first.get("/api/ops/queue?kpi=contacted")).json()
    assert contacted["total"] == cards["contacted"]["value"]
    target = next(i for i in contacted["items"] if i["state"] == "COLLECTING")
    conv = target["conversation_id"]
    detail = (await first.get(f"/api/ops/conversations/{conv}")).json()
    assert detail["owner"] == "bot" and detail["shipment"]["awb"].startswith("…")

    r = await first.post(f"/api/ops/conversations/{conv}/takeover", headers=H)
    assert r.json() == {"owner": "operator:fatima"}
    assert await h.say(waiting, "hello, can someone call me?") == []      # the bot does not answer
    h.clock.advance(timedelta(hours=2))
    assert await h.svc.safety.run_due() == []                              # paused jobs never fire
    r = await first.post(f"/api/ops/conversations/{conv}/messages", json={"text": "Hi, this is Fatima. I'll call you at 4."},
                         headers=H)
    assert r.status_code == 200

    seen = (await second.get(f"/api/ops/conversations/{conv}")).json()
    types = [e["event_type"] for e in seen["timeline"]]
    assert types.index("operator.takeover") < types.index("customer.message_for_human") < types.index("operator.message")
    assert seen["owner"] == "operator:fatima"
    outs = [m for m in seen["messages"] if m["direction"] == "out"]
    after_takeover = outs[1:]
    assert [m["sender"] for m in after_takeover] == ["operator:fatima"], "no bot message raced the operator"
    feed = (await second.get("/api/ops/events?after=0")).json()["events"]
    assert {"operator.takeover", "operator.message"} <= {e["event_type"] for e in feed if e["conversation_id"] == conv}
    assert (await second.get("/api/ops/queue?owner=human")).json()["items"][0]["next_action"] == "Owned by fatima"
    await first.aclose()
    await second.aclose()


async def test_two_operators_race_for_takeover_one_wins(h: Harness) -> None:
    cid, _ = await eval_chat(h, 6)
    conv = await conv_of(h, cid)
    await add_operator(h, "fatima", ["*"])
    await add_operator(h, "karan", ["*"])
    a, b = await browser(h, "fatima"), await browser(h, "karan")
    ra, rb = await asyncio.gather(a.post(f"/api/ops/conversations/{conv}/takeover", headers=H),
                                  b.post(f"/api/ops/conversations/{conv}/takeover", headers=H))
    statuses = sorted([ra.status_code, rb.status_code])
    assert statuses == [200, 409]
    loser = ra if ra.status_code == 409 else rb
    winner = ra if ra.status_code == 200 else rb
    assert loser.json()["error"]["owner"] == winner.json()["owner"]
    other = b if loser is rb else a
    r = await other.post(f"/api/ops/conversations/{conv}/messages", json={"text": "me too"}, headers=H)
    assert r.status_code == 409  # the loser cannot speak in someone else's conversation
    await a.aclose()
    await b.aclose()


async def test_in_flight_bot_draft_is_discarded_when_a_person_takes_over(h: Harness, monkeypatch) -> None:
    cid, ndr = await eval_chat(h, 7)
    conv = await conv_of(h, cid)
    await add_operator(h, "fatima", ["*"])
    op = None
    original = chat_flows.decide

    async def slow_decide(svc, conversation_id, text_in, turn):
        await original(svc, conversation_id, text_in, turn)   # the bot has drafted its reply...
        await h.svc.ops.takeover(op, conversation_id)           # ...and an operator takes over before it is sent

    b = await browser(h, "fatima")
    op = await h.svc.ops.operator_for(b.cookies.get("recoverai_ops"))
    monkeypatch.setattr(chat_flows, "decide", slow_decide)
    assert await h.say(cid, "tomorrow morning") == []
    async with h.svc.sessionmaker() as s:
        bot_after = (await s.execute(select(Message).where(Message.conversation_id == conv, Message.sender == "bot",
                                                           Message.kind != "opening.schedule"))).scalars().all()
    assert bot_after == []
    types = [e["event_type"] for e in (await b.get(f"/api/ops/conversations/{conv}")).json()["timeline"]]
    assert "draft.discarded" in types and "operator.takeover" in types
    await b.aclose()


async def test_dispatched_operation_is_tracked_until_reconciled_after_takeover(h: Harness) -> None:
    cid, ndr = await eval_chat(h, 8)
    conv = await conv_of(h, cid)
    await h.say(cid, "tomorrow evening")
    h.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{ndr['awb']}/reattempt", commit_then_drop=True))

    def tms_reads_fail_after_commit(key, awb, action):  # the pre-write snapshot read must still succeed
        h.tms.add_fault(Fault(method="GET", path=f"/v1/shipments/{awb}", status=503, times=6))
        h.tms.post_commit_hook = None

    h.tms.post_commit_hook = tms_reads_fail_after_commit
    assert await h.say(cid, "yes") == ["We are confirming your booking with the courier and will update you shortly."]
    await add_operator(h, "fatima", ["*"])
    b = await browser(h, "fatima")
    item = (await b.get("/api/ops/queue")).json()["items"][0]
    assert (item["next_action"], item["priority"]) == ("Check TMS", 0)    # unknown writes first
    [change] = (await b.get(f"/api/ops/conversations/{conv}")).json()["changes"]
    assert change["operator_action"] == "Check TMS" and change["status"] == "UNKNOWN"
    assert change["approved_fields"] == {"date": "2026-12-22", "slot": "evening"} and change["proposal_version"] == 1
    assert len(change["operation_ref"]) == 8 and change["confirmed_at"]
    await b.post(f"/api/ops/conversations/{conv}/takeover", headers=H)
    h.tms.faults.clear()
    h.clock.advance(timedelta(minutes=5))
    [op] = await h.svc.operations.run_due()
    assert op.status == "SUCCEEDED" and h.tms.committed_effects(KEY_1, ndr["awb"]) == 1
    detail = (await b.get(f"/api/ops/conversations/{conv}")).json()
    assert detail["changes"][0]["status"] == "SUCCEEDED" and detail["changes"][0]["operator_action"] is None
    assert detail["changes"][0]["remote_evidence"]["source"] == "timeline"
    assert not any(m["kind"] == "reattempt.verified" for m in detail["messages"])  # the person owns the reply
    await b.aclose()


async def test_release_requires_owner_and_rereads_the_tms(h: Harness) -> None:
    cid, ndr = await eval_chat(h, 9)
    conv = await conv_of(h, cid)
    await add_operator(h, "fatima", ["*"])
    await add_operator(h, "karan", ["*"])
    a, b = await browser(h, "fatima"), await browser(h, "karan")
    await a.post(f"/api/ops/conversations/{conv}/takeover", headers=H)
    assert (await b.post(f"/api/ops/conversations/{conv}/release", headers=H)).status_code == 409
    h.tms.apply_direct_reattempt(KEY_1, ndr["awb"], "2026-12-23", "evening", "Booked by desk on call")
    reads_before = len([c for c in h.tms.calls if c.path == f"/v1/shipments/{ndr['awb']}"])
    r = await a.post(f"/api/ops/conversations/{conv}/release", headers=H)
    assert r.json() == {"owner": "bot", "state": "VERIFIED", "remote_status": "REATTEMPT_SCHEDULED"}
    assert len([c for c in h.tms.calls if c.path == f"/v1/shipments/{ndr['awb']}"]) == reads_before + 1
    event = (await a.get(f"/api/ops/conversations/{conv}")).json()["timeline"][-1]
    assert event["event_type"] == "operator.release" and event["data"]["next_attempt"]["slot"] == "evening"
    await a.aclose()
    await b.aclose()


async def test_operator_cannot_message_an_opted_out_customer(h: Harness) -> None:
    cid, _ = await eval_chat(h, 10)
    conv = await conv_of(h, cid)
    await h.say(cid, "STOP")
    await add_operator(h, "fatima", ["*"])
    a = await browser(h, "fatima")
    await a.post(f"/api/ops/conversations/{conv}/takeover", headers=H)
    r = await a.post(f"/api/ops/conversations/{conv}/messages", json={"text": "Are you sure?"}, headers=H)
    assert r.status_code == 409 and "opted out" in r.json()["error"]["message"]
    await a.aclose()


# ---- reconnect recovery -------------------------------------------------------------------
async def test_disconnected_browser_recovers_missed_updates(h: Harness) -> None:
    cid, _ = await eval_chat(h, 11)
    await add_operator(h, "fatima", ["*"])
    b = await browser(h, "fatima")
    op = await h.svc.ops.operator_for(b.cookies.get("recoverai_ops"))
    seen = max(e["id"] for e in (await b.get("/api/ops/events?after=0")).json()["events"])
    # The browser is offline while things happen.
    await h.say(cid, "tomorrow morning")
    await h.say(cid, "yes")
    missed = (await b.get(f"/api/ops/events?after={seen}")).json()["events"]
    assert [e["event_type"] for e in missed][:2] == ["proposal.created", "proposal.confirmed"]
    assert "operation.verified" in [e["event_type"] for e in missed]
    # EventSource reconnects with Last-Event-ID = seen and receives exactly the missed events.
    flags = iter([False, True])
    chunks = [c async for c in event_stream(h.svc.ops, op, seen, lambda: _async(next(flags)), poll=0)]
    ids = [int(line[4:]) for c in chunks for line in c.decode().splitlines() if line.startswith("id: ")]
    assert ids == [e["id"] for e in missed]
    await b.aclose()


# ---- queue, metrics, policy ---------------------------------------------------------------
async def test_queue_filters_are_server_side(h: Harness) -> None:
    await eval_chat(h, 12, language="hi")
    _, ndr = await eval_chat(h, 13, language="ta", reason="ADDRESS_ISSUE")
    await add_operator(h, "fatima", ["*"])
    b = await browser(h, "fatima")
    async def total(q: str) -> int:
        return (await b.get(f"/api/ops/queue?{q}")).json()["total"]
    assert await total("") == 2
    assert await total("language=ta") == 1 and await total("reason=ADDRESS_ISSUE") == 1
    assert await total(f"awb={ndr['awb'][-4:]}") == 1 and await total("brand=SyntheticBrand") == 2
    assert await total("owner=human") == 0 and await total("owner=bot") == 2
    assert await total("min_age_hours=100000") == 0
    assert (await b.get("/api/ops/queue?min_age_hours=abc")).status_code == 422
    items = (await b.get("/api/ops/queue")).json()["items"]
    assert all("awb_full" not in i and i["awb"].startswith("…") for i in items)
    await b.aclose()


async def test_policy_editor_cannot_weaken_safety(h: Harness) -> None:
    cid, ndr = await eval_chat(h, 14, language="hi", reason="COD_NOT_READY")
    tid = await tenant_id(h, KEY_1)
    await add_operator(h, "desk", ["*"])
    await add_operator(h, "boss", ["*"], role="admin")
    desk, boss = await browser(h, "desk"), await browser(h, "boss")
    url = f"/api/ops/policies/{tid}/SyntheticBrand"
    body = {"allowed_actions": ["reattempt"], "enabled_languages": ["en"]}
    assert (await desk.put(url, json=body, headers=H)).status_code == 403
    for bad in ({"allowed_actions": ["reattempt", "refund"], "enabled_languages": ["en"]},
                {"allowed_actions": ["opt_out"], "enabled_languages": ["en"]},
                {"allowed_actions": [], "enabled_languages": []}):
        assert (await boss.put(url, json=bad, headers=H)).status_code == 422
    assert (await boss.put(url, json={"allowed_actions": [], "enabled_languages": ["en"]}, headers=H)).json()["version"] == 1
    [policy] = (await boss.get("/api/ops/policies")).json()["policies"]
    assert policy["allowed_actions"] == [] and "STOP / opt-out" in policy["locked"]
    # Hindi is disabled for this brand, prepaid is not allowed, and STOP still works.
    [r] = await h.say(cid, "ऑनलाइन पेमेंट कर दूँगा")
    assert r.startswith("Online payment isn't available")
    assert await h.say(cid, "STOP") == ["Okay, we will not message you again about this order."]
    assert [w.path.rsplit("/", 1)[-1] for w in h.tms.writes()] == ["opt-out"]
    await desk.aclose()
    await boss.aclose()


async def test_metrics_have_denominators_and_unavailable_values_stay_unavailable(h: Harness) -> None:
    a, _ = await eval_chat(h, 15)
    await h.say(a, "tomorrow morning")
    await h.say(a, "yes")
    b, _ = await eval_chat(h, 16, reason="CUSTOMER_REFUSED")
    await h.say(b, "send it back")
    await h.say(b, "yes")
    await add_operator(h, "fatima", ["*"])
    c = await browser(h, "fatima")
    o = (await c.get("/api/ops/overview")).json()
    cards = o["cards"]
    assert cards["contacted"]["denominator"] == "eligible" and cards["replied"]["rate"] == 1.0
    assert cards["resolved"]["value"] == 2 and cards["recovery"]["value"] == 1 and cards["rto"]["value"] == 1
    # Known cost is ₹0 here (fake model, own web chat); hosting and labour are reported as not provided.
    assert cards["cost_per_recovery"]["value"] == 0.0 and "Not yet included: hosting, desk labour" in cards["cost_per_recovery"]["note"]
    assert cards["cost_per_rescue"]["value"] is None and cards["verified_rescues"]["value"] is None
    assert o["cost"]["infra_inr"] is None and o["cost"]["labour_inr"] is None and o["cost"]["recovery_actions"] == 1
    assert cards["median_resolution_minutes"]["value"] is not None
    reasons = {row["key"]: row for row in o["breakdown"]["reason"]}
    assert reasons["CUSTOMER_REFUSED"]["rto"] == 1 and reasons["CUSTOMER_NOT_REACHABLE"]["recovery"] == 1
    await c.aclose()


async def test_cost_per_recovery_uses_recorded_tokens_and_stated_unit_costs(h: Harness) -> None:
    from app.config import Settings
    from app.models import TimelineEvent
    from app.ops import OperatorView

    a, _ = await eval_chat(h, 40)
    await h.say(a, "tomorrow morning")
    await h.say(a, "yes")
    b, _ = await eval_chat(h, 41)
    conv_b = await conv_of(h, b)
    async with h.svc.sessionmaker() as s, s.begin():  # one recorded model call and one desk handoff
        tenant = (await s.execute(select(Tenant.id))).scalars().first()
        s.add(TimelineEvent(tenant_id=tenant, conversation_id=conv_b, actor="bot", event_type="model.consulted",
                            data={"intent": "offtopic", "input_tokens": 1_000_000, "output_tokens": 100_000},
                            created_at=h.clock.now()))
        s.add(TimelineEvent(tenant_id=tenant, conversation_id=conv_b, actor="bot", event_type="handoff.requested",
                            data={}, created_at=h.clock.now()))
    h.svc.ops._settings = Settings(cost_channel_inr_per_conversation=0.5, cost_infra_inr_per_month=3000,
                                   cost_labour_inr_per_handoff=20, cost_usd_inr=80)
    admin = OperatorView("x", "x", "X", "admin", ["*"])
    c = await h.svc.ops.cost(admin, await h.svc.ops.cases(admin))
    # model: (1M x $0.30 + 0.1M x $2.50) / 1M x 80 = ₹44; channel 2 x 0.5 = ₹1; infra 1 day = ₹100; labour ₹20
    assert (c["model_inr"], c["channel_inr"], c["infra_inr"], c["labour_inr"]) == (44.0, 1.0, 100.0, 20.0)
    assert c["total_known_inr"] == 165.0 and c["recovery_actions"] == 1 and c["per_recovery_action_inr"] == 165.0
    assert "All cost inputs provided" in c["note"]


async def test_brand_tone_changes_voice_but_never_outcomes_or_safety(h: Harness) -> None:
    from datetime import timedelta

    from app.models import BrandPolicy

    tid_ndr = seed(h.tms, KEY_1, 50, language="hi")
    friendly = (await h.start(tid_ndr["awb"])).json()["messages"][0]["text"]
    tid = await tenant_id(h, KEY_1)
    await add_operator(h, "boss", ["*"], role="admin")
    boss = await browser(h, "boss")
    url = f"/api/ops/policies/{tid}/SyntheticBrand"
    assert (await boss.put(url, json={"allowed_actions": ["reattempt"], "enabled_languages": ["hi"], "tone": "loud"},
                           headers=H)).status_code == 422
    r = await boss.put(url, json={"allowed_actions": ["reattempt", "address", "prepaid", "rto"],
                                  "enabled_languages": ["en", "hinglish", "hi", "ta"], "tone": "formal"}, headers=H)
    assert r.status_code == 200
    [policy] = (await boss.get("/api/ops/policies")).json()["policies"]
    assert policy["tone"] == "formal"
    ndr = seed(h.tms, KEY_1, 51, language="hi")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    formal = (await outbound_texts(h, cid))[0]
    assert friendly.startswith("नमस्ते, SyntheticBrand से।") and formal.startswith("नमस्कार, SyntheticBrand की ओर से।")
    h.clock.advance(timedelta(minutes=21))
    await h.svc.safety.run_due()
    assert (await outbound_texts(h, cid))[1].startswith("SyntheticBrand की ओर से ऑर्डर …0051 के संबंध में एक विनम्र स्मरण।")
    # Outcome and safety wording is the same for every brand.
    other = seed(h.tms, KEY_1, 52, language="en")
    cid2 = (await h.start(other["awb"])).json()["conversation_id"]
    assert await h.say(cid2, "tomorrow morning") == ["Shall I book 22 December, Tuesday, morning slot?"]
    assert await h.say(cid2, "yes") == ["Done. Your delivery is booked for 22 December, Tuesday, morning slot."]
    assert await h.say(cid2, "STOP") == ["Okay, we will not message you again about this order."]
    async with h.svc.sessionmaker() as s:
        assert (await s.execute(select(BrandPolicy.tone))).scalar_one() == "formal"
    await boss.aclose()


async def outbound_texts(h: Harness, cid: str) -> list[str]:
    conv = await conv_of(h, cid)
    async with h.svc.sessionmaker() as s:
        rows = (await s.execute(select(Message).where(Message.conversation_id == conv, Message.direction == "out")
                                .order_by(Message.created_at))).scalars().all()
    return [m.protected_text for m in rows]


# ---- impact and trust ------------------------------------------------------------------------
async def test_impact_and_trust_counts_come_from_stored_records(h: Harness) -> None:
    a, _ = await eval_chat(h, 50)
    await h.say(a, "tomorrow morning")
    await h.say(a, "yes")                                   # one verified reattempt
    b, _ = await eval_chat(h, 51, reason="CUSTOMER_REFUSED")
    await h.say(b, "send it back")
    await h.say(b, "yes")                                   # one verified return
    d, _ = await eval_chat(h, 53)
    await h.say(d, "day after tomorrow at 3am")             # unsafe slot: refused before any write
    await add_operator(h, "fatima", ["*"])
    await add_operator(h, "other", ["another-tenant"])
    ops = await browser(h, "fatima")
    await ops.post(f"/api/ops/conversations/{await conv_of(h, d)}/takeover", headers=H)
    # STOP last: synthetic NDRs share one recipient, and opt-out is recipient-wide by design.
    c, _ = await eval_chat(h, 52)
    await h.say(c, "STOP")
    await h.say(c, "hello?")                                # nothing may be sent after STOP
    await h.say(c, "tomorrow evening")
    # STOP last: synthetic NDRs share one recipient, and opt-out is recipient-wide by design.

    anon = httpx.AsyncClient(transport=httpx.ASGITransport(app=h.app), base_url="http://test")
    assert (await anon.get("/api/ops/impact")).status_code == 401
    r = (await ops.get("/api/ops/impact")).json()
    funnel = {f["key"]: f["value"] for f in r["funnel"]}
    assert funnel == {"eligible": 4, "contacted": 4, "replied": 4, "resolved": 2, "recovery": 1}
    assert r["outcomes"] == {"reattempt": 1, "address": 0, "prepaid": 0, "rto": 1}
    assert r["verified_recovery_actions"] == 1
    t = r["trust"]
    assert t["consent"] == {"writes": 2, "with_confirmation": 2}
    assert t["stop"]["opted_out"] == 1 and t["stop"]["receipts"] == 1 and t["stop"]["messages_after_stop"] == 0
    assert t["writes"]["verified"] == 2 and t["writes"]["open_checks"] == 0
    assert t["humans"]["takeovers"] == 1
    assert "money" not in str(r).lower() and "saved" not in str(r).lower()  # no invented savings

    # Another tenant's operator sees none of it.
    other = await browser(h, "other")
    o = (await other.get("/api/ops/impact")).json()
    assert {f["key"]: f["value"] for f in o["funnel"]}["eligible"] == 0
    assert o["trust"]["consent"]["writes"] == 0 and o["trust"]["stop"]["opted_out"] == 0
    for client in (anon, ops, other):
        await client.aclose()


# ---- read-only demo login ------------------------------------------------------------------
async def test_viewer_sees_everything_but_cannot_change_anything(h: Harness) -> None:
    cid, _ = await eval_chat(h, 60)
    conv = await conv_of(h, cid)
    tid = await tenant_id(h, KEY_1)
    await add_operator(h, "demo", ["*"], role="viewer")
    v = await browser(h, "demo")
    for path in ("/api/ops/me", "/api/ops/overview", "/api/ops/impact", "/api/ops/queue", "/api/ops/policies",
                 f"/api/ops/conversations/{conv}", "/api/ops/events?after=0"):
        assert (await v.get(path)).status_code == 200, path
    assert (await v.get("/api/ops/me")).json()["role"] == "viewer"
    for path, body in ((f"/api/ops/conversations/{conv}/takeover", None),
                       (f"/api/ops/conversations/{conv}/messages", {"text": "hello"}),
                       (f"/api/ops/conversations/{conv}/release", None)):
        r = await v.post(path, json=body, headers=H)
        assert r.status_code == 403 and r.json()["error"]["code"] == "read_only", path
    r = await v.put(f"/api/ops/policies/{tid}/SyntheticBrand",
                    json={"allowed_actions": ["reattempt"], "enabled_languages": ["en"]}, headers=H)
    assert r.status_code == 403
    detail = (await v.get(f"/api/ops/conversations/{conv}")).json()
    assert detail["owner"] == "bot"                       # nothing changed
    assert [r for r in await h.say(cid, "tomorrow morning") if r]  # the bot still answers the customer
    await v.aclose()
