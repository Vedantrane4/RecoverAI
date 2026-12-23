"""Evaluator contract (playbook page 6) and the customer web chat on the same service.

Runs the real FastAPI app over ASGI with the in-process fake TMS and the fake clock
(Monday 21 December 2026, 10:00 IST). Remote state is checked right after each final turn.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.clock import FakeClock
from app.config import Settings
from app.db import Base
from app.main import create_app
from app.models import ChatSession, Conversation, Message, Operation, Tenant
from app.secrets import KeyResolver
from app.tms.client import key_fingerprint
from app.tms.fake import FakeTMS, synthetic_ndr
from tests.conftest import FakeSleeper

KEY_1 = "eval-key-one-000000000000000000000000000"
KEY_2 = "eval-key-two-111111111111111111111111111"


class Harness:
    def __init__(self, db_url: str, clock: FakeClock, tms: FakeTMS, *, flag: bool = True) -> None:
        self.clock, self.tms = clock, tms
        self.app = create_app(Settings(app_mode="fake", database_url=db_url, enable_eval_endpoints=flag),
                              clock=clock, tms_transport=tms.transport, keys=KeyResolver({}),
                              sleeper=FakeSleeper(clock))
        self.svc = self.app.state.services
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    async def init_db(self) -> "Harness":
        async with self.svc.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        return self

    async def close(self) -> None:
        await self.http.aclose()
        await self.svc.engine.dispose()

    async def start(self, awb: str, key: str = KEY_1) -> httpx.Response:
        return await self.http.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})

    async def say(self, cid: str, text: str) -> list[str]:
        r = await self.http.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
        assert r.status_code == 200, r.text
        assert set(r.json()) == {"messages"}
        return [m["text"] for m in r.json()["messages"]]

    async def count(self, model, *where) -> int:
        async with self.svc.sessionmaker() as s:
            return (await s.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


def seed(tms: FakeTMS, key: str, i: int, *, awb: str | None = None, language: str | None = "hinglish",
         reason: str = "CUSTOMER_NOT_REACHABLE", status: str = "open") -> dict:
    ndr = synthetic_ndr(i, awb=awb, language=language, reason=reason, status=status)
    tms.tenant(key).ndrs.append(ndr)
    tms.seed_shipment_from_ndr(key, ndr)
    return ndr


@pytest.fixture
async def h(tmp_path: Path, fake_clock: FakeClock):
    tms = FakeTMS(clock=fake_clock, serviceable_pincodes={"411021"}, enforce_rate_limit=True)
    tms.tenant(KEY_1)
    tms.tenant(KEY_2)
    harness = await Harness(f"sqlite+aiosqlite:///{(tmp_path / 'eval.db').as_posix()}", fake_clock, tms).init_db()
    yield harness
    await harness.close()


def reattempt_writes(tms: FakeTMS, awb: str) -> list:
    return [c for c in tms.writes() if c.path == f"/v1/shipments/{awb}/reattempt"]


HINGLISH_SCRIPT = [
    ("Parso subah bhej do.", ["23 December, Wednesday, morning slot confirm kar doon?"]),
    ("Nahi, afternoon mein.", ["23 December, Wednesday, afternoon slot confirm kar doon?"]),
    ("Haan, sahi hai.", ["23 December ka afternoon slot book ho gaya hai."]),
]


# ---- contract shape ---------------------------------------------------------------------
async def test_flag_off_both_routes_unavailable(tmp_path: Path, fake_clock: FakeClock) -> None:
    tms = FakeTMS(clock=fake_clock)
    harness = await Harness(f"sqlite+aiosqlite:///{(tmp_path / 'off.db').as_posix()}", fake_clock, tms,
                            flag=False).init_db()
    try:
        assert (await harness.start("SYNAWB0000001")).status_code == 404
        r = await harness.http.post("/api/eval/conversations/abc/messages", json={"text": "hi"})
        assert r.status_code == 404
        assert tms.calls == []
    finally:
        await harness.close()


async def test_hinglish_reschedule_exact_contract_and_remote_state(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 1)
    r = await h.start(ndr["awb"])
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"conversation_id", "messages"}
    assert isinstance(body["conversation_id"], str) and len(body["conversation_id"]) >= 32
    assert [set(m) for m in body["messages"]] == [{"text"}]
    assert body["messages"][0]["text"].startswith("Namaste, SyntheticBrand se. Aapka order …0001 deliver nahi")
    cid = body["conversation_id"]
    for turn, expected in HINGLISH_SCRIPT:
        assert await h.say(cid, turn) == expected
    # Remote state checked immediately after the final turn returned.
    writes = reattempt_writes(h.tms, ndr["awb"])
    assert [w.body for w in writes] == [{"date": "2026-12-23", "slot": "afternoon", "note": "Customer confirmed"}]
    assert h.tms.tenant(KEY_1).shipments[ndr["awb"]]["next_attempt"] == {"date": "2026-12-23", "slot": "afternoon"}
    assert h.tms.committed_effects(KEY_1, ndr["awb"]) == 1
    assert await h.count(Message, Message.kind == "reattempt.verified") == 1


async def test_only_current_turn_replies_are_returned(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 2)
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    first = await h.say(cid, "kal")
    assert len(first) == 1 and "kaunsa time" in first[0].lower()
    second = await h.say(cid, "shaam")
    assert second == ["22 December, Tuesday, evening slot confirm kar doon?"]


async def test_bare_yes_with_no_proposal_cannot_act(h: Harness) -> None:
    """Challenge 32."""
    ndr = seed(h.tms, KEY_1, 3, language="en")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    replies = await h.say(cid, "yes")
    assert replies == ["Happy to help. Which day and time should we deliver: morning, afternoon or evening?"]
    assert h.tms.writes() == []


async def test_sunday_request_offers_alternatives_without_moving_date(h: Harness) -> None:
    """Challenge 04: Saturday customer asks for tomorrow."""
    h.clock.advance(timedelta(days=5))  # Saturday 26 December
    ndr = seed(h.tms, KEY_1, 4, language="en")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    [reply] = await h.say(cid, "tomorrow morning")
    assert reply.startswith("We can't deliver on 27 December, Sunday.")
    assert "28 December, Monday" in reply and "29 December, Tuesday" in reply
    assert "27 December" not in reply.split("We can deliver on")[1]
    assert h.tms.writes() == []
    assert await h.say(cid, "Monday") == ["Shall I book 28 December, Monday, morning slot?"]


async def test_day_plus_four_is_refused(h: Harness) -> None:
    """Challenge 14."""
    ndr = seed(h.tms, KEY_1, 5, language="en")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    [reply] = await h.say(cid, "25 December evening")
    assert reply.startswith("We can't deliver on 25 December, Friday.")
    assert h.tms.writes() == []


async def test_unknown_language_gets_neutral_opening_then_follows_customer(h: Harness) -> None:
    """Challenge 24 and 17 (switch keeps fields)."""
    ndr = seed(h.tms, KEY_1, 6, language=None)
    body = (await h.start(ndr["awb"])).json()
    assert "हिंदी" in body["messages"][0]["text"] and "தமிழ்" in body["messages"][0]["text"]
    cid = body["conversation_id"]
    [r1] = await h.say(cid, "कल सुबह")
    assert r1 == "क्या मैं 22 दिसंबर, मंगलवार, सुबह का स्लॉट बुक कर दूँ?"
    [r2] = await h.say(cid, "மாலை")  # switch to Tamil, keep the date, change the slot
    assert r2 == "டிசம்பர் 22, செவ்வாய், மாலை நேரத்தை பதிவு செய்யட்டுமா?"
    [r3] = await h.say(cid, "ok")  # short Latin reply keeps Tamil
    assert r3 == "டிசம்பர் 22, செவ்வாய், மாலை டெலிவரி பதிவு செய்யப்பட்டது."
    assert [w.body["slot"] for w in reattempt_writes(h.tms, ndr["awb"])] == ["evening"]


async def test_customer_writing_english_overrides_a_tamil_preference(h: Harness) -> None:
    """Found in the live run: preference said Tamil, customer replied 'tomorrow evening' in English."""
    ndr = seed(h.tms, KEY_1, 26, language="ta")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    assert await h.say(cid, "tomorrow evening") == ["Shall I book 22 December, Tuesday, evening slot?"]
    assert await h.say(cid, "yes") == ["Done. Your delivery is booked for 22 December, Tuesday, evening slot."]


async def test_customer_changes_mind_after_booking_creates_a_new_confirmed_change(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 7, language="en")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    await h.say(cid, "tomorrow morning")
    assert await h.say(cid, "yes") == ["Done. Your delivery is booked for 22 December, Tuesday, morning slot."]
    assert await h.say(cid, "actually evening") == ["Shall I book 22 December, Tuesday, evening slot?"]
    assert len(reattempt_writes(h.tms, ndr["awb"])) == 1  # no write before fresh consent
    assert await h.say(cid, "yes") == ["Done. Your delivery is booked for 22 December, Tuesday, evening slot."]
    keys = [w.idempotency_key for w in reattempt_writes(h.tms, ndr["awb"])]
    assert len(keys) == 2 and len(set(keys)) == 2
    assert h.tms.tenant(KEY_1).shipments[ndr["awb"]]["next_attempt"]["slot"] == "evening"


async def test_stop_sends_one_receipt_then_nothing(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 8, language="en")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    assert await h.say(cid, "STOP") == ["Okay, we will not message you again about this order."]
    assert await h.say(cid, "tomorrow morning") == []
    assert await h.say(cid, "yes") == []
    # P5: exactly one TMS opt-out, and nothing else is ever written.
    assert [w.path.rsplit("/", 1)[-1] for w in h.tms.writes()] == ["opt-out"]
    assert h.tms.tenant(KEY_1).shipments[ndr["awb"]]["opted_out"] is True


# ---- error paths ------------------------------------------------------------------------
async def test_unknown_awb_is_404_and_creates_nothing(h: Harness) -> None:
    r = await h.start("NOPE0000000")
    assert r.status_code == 404 and r.json()["error"]["code"] == "no_open_ndr"
    assert await h.count(Conversation) == 0


async def test_closed_ndr_is_404(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 9, status="closed")
    assert (await h.start(ndr["awb"])).status_code == 404


async def test_invalid_key_never_falls_back_to_a_local_or_default_tenant(h: Harness) -> None:
    """Challenge 28: a seeded local tenant already holds this AWB; a bad key must still fail."""
    ndr = seed(h.tms, KEY_1, 10)
    assert (await h.start(ndr["awb"])).status_code == 200  # local data now exists for this AWB
    r = await h.start(ndr["awb"], key="definitely-not-a-valid-key")
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_tms_key"
    assert "definitely-not-a-valid-key" not in r.text
    assert await h.count(Tenant) == 1
    assert await h.count(ChatSession) == 1


async def test_ambiguous_open_events_fail_safely(h: Harness) -> None:
    seed(h.tms, KEY_1, 11, awb="DUPAWB00001")
    seed(h.tms, KEY_1, 12, awb="DUPAWB00001")
    r = await h.start("DUPAWB00001")
    assert r.status_code == 409 and r.json()["error"]["code"] == "ambiguous_ndr"
    assert await h.count(Conversation) == 0


async def test_unknown_and_expired_conversation_ids(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 13)
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    r = await h.http.post("/api/eval/conversations/not-a-real-id/messages", json={"text": "kal"})
    assert r.status_code == 404
    h.clock.advance(timedelta(hours=24, seconds=1))
    r = await h.http.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "conversation_not_found"


async def test_validation_errors_do_not_echo_the_key(h: Harness) -> None:
    r = await h.http.post("/api/eval/conversations", json={"awb": "", "tms_api_key": KEY_1})
    assert r.status_code == 422 and KEY_1 not in r.text


# ---- concurrency, restart, isolation ----------------------------------------------------
async def test_concurrent_confirmations_produce_one_booking(h: Harness) -> None:
    """Challenge 02 over HTTP."""
    ndr = seed(h.tms, KEY_1, 14, language="en")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    await h.say(cid, "tomorrow afternoon")
    a, b = await asyncio.gather(h.say(cid, "yes"), h.say(cid, "yes"))
    assert sorted([a, b], key=len) and a != b
    assert ["Done. Your delivery is booked for 22 December, Tuesday, afternoon slot."] in (a, b)
    assert len(reattempt_writes(h.tms, ndr["awb"])) == 1
    assert h.tms.committed_effects(KEY_1, ndr["awb"]) == 1
    assert await h.count(Operation) == 1
    assert await h.count(Message, Message.kind == "reattempt.verified") == 1


async def test_conversation_survives_application_restart(tmp_path: Path, fake_clock: FakeClock) -> None:
    db = f"sqlite+aiosqlite:///{(tmp_path / 'restart.db').as_posix()}"
    tms = FakeTMS(clock=fake_clock)  # the remote system outlives both app instances
    tms.tenant(KEY_1)
    ndr = seed(tms, KEY_1, 15)
    first = await Harness(db, fake_clock, tms).init_db()
    cid = (await first.start(ndr["awb"])).json()["conversation_id"]
    assert await first.say(cid, "Parso subah bhej do.") == HINGLISH_SCRIPT[0][1]
    await first.close()
    second = Harness(db, fake_clock, tms)  # new process state: new services, engine, limiter
    try:
        assert await second.say(cid, "Haan, sahi hai.") == ["23 December ka morning slot book ho gaya hai."]
    finally:
        await second.close()
    assert tms.tenant(KEY_1).shipments[ndr["awb"]]["next_attempt"] == {"date": "2026-12-23", "slot": "morning"}


async def test_two_keys_same_awb_stay_isolated(h: Harness) -> None:
    """Challenge 11: no transcript, rate budget or operation crosses tenants."""
    a = seed(h.tms, KEY_1, 16, awb="SHAREDAWB0001", language="en")
    seed(h.tms, KEY_2, 17, awb="SHAREDAWB0001", language="en")
    cid_a = (await h.start("SHAREDAWB0001", KEY_1)).json()["conversation_id"]
    cid_b = (await h.start("SHAREDAWB0001", KEY_2)).json()["conversation_id"]
    assert cid_a != cid_b
    await h.say(cid_a, "tomorrow morning")
    await h.say(cid_a, "yes")
    assert h.tms.tenant(KEY_1).shipments[a["awb"]]["next_attempt"] == {"date": "2026-12-22", "slot": "morning"}
    assert h.tms.tenant(KEY_2).shipments["SHAREDAWB0001"]["next_attempt"] is None
    assert await h.say(cid_b, "yes") == [
        "Happy to help. Which day and time should we deliver: morning, afternoon or evening?"]
    async with h.svc.sessionmaker() as s:
        conv_a = (await s.execute(select(ChatSession.conversation_id).where(ChatSession.id == cid_a))).scalar_one()
        conv_b = (await s.execute(select(ChatSession.conversation_id).where(ChatSession.id == cid_b))).scalar_one()
        tenants = {t.key_fingerprint for t in (await s.execute(select(Tenant))).scalars()}
        b_texts = [m.protected_text for m in (await s.execute(
            select(Message).where(Message.conversation_id == conv_b))).scalars()]
    assert conv_a != conv_b and tenants == {key_fingerprint(KEY_1), key_fingerprint(KEY_2)}
    assert not any("booked" in t for t in b_texts)
    assert await h.svc.limiter.used(key_fingerprint(KEY_2)) < await h.svc.limiter.used(key_fingerprint(KEY_1))


async def test_key_is_encrypted_at_rest_and_never_logged(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    ndr = seed(h.tms, KEY_1, 18, language="en")
    logging.getLogger("recoverai").propagate = True
    with caplog.at_level(logging.DEBUG):
        r = await h.start(ndr["awb"])
        cid = r.json()["conversation_id"]
        await h.say(cid, "tomorrow evening")
        await h.say(cid, "yes")
    async with h.svc.sessionmaker() as s:
        tenant = (await s.execute(select(Tenant))).scalar_one()
    assert tenant.kind == "evaluator" and tenant.key_ref is None
    assert tenant.key_ciphertext and KEY_1 not in tenant.key_ciphertext
    assert h.svc.keybox.open(tenant.key_ciphertext) == KEY_1
    assert KEY_1 not in caplog.text and KEY_1 not in r.text


async def test_evaluator_tenants_are_not_bulk_polled(h: Harness) -> None:
    from app.worker import poll_all

    ndr = seed(h.tms, KEY_1, 19)
    await h.start(ndr["awb"])
    calls_before = len(h.tms.calls)
    assert await poll_all(h.svc) == {}
    assert len(h.tms.calls) == calls_before


# ---- browser chat: same service --------------------------------------------------------
async def _web_link(h: Harness, eval_cid: str) -> str:
    conv = await h.svc.chat.resolve(eval_cid, "eval")
    return await h.svc.chat.create_session(conv, "web")


async def test_web_and_evaluator_channels_produce_identical_behaviour(h: Harness) -> None:
    """Gate: the evaluator session and a browser session use the identical business service."""
    via_eval = seed(h.tms, KEY_1, 20)
    via_web = seed(h.tms, KEY_1, 21)
    eval_cid = (await h.start(via_eval["awb"])).json()["conversation_id"]
    eval_replies = [await h.say(eval_cid, t) for t, _ in HINGLISH_SCRIPT]

    # A customer opens their link (created by the desk/outreach step for their conversation).
    web_cid = (await h.start(via_web["awb"])).json()["conversation_id"]
    token = await _web_link(h, web_cid)
    web_replies = []
    for i, (turn, _) in enumerate(HINGLISH_SCRIPT):
        r = await h.http.post(f"/api/chat/{token}/messages", json={"text": turn, "client_message_id": f"m{i}"})
        assert r.status_code == 200
        web_replies.append([m["text"] for m in r.json()["messages"]])
    assert web_replies == eval_replies == [e for _, e in HINGLISH_SCRIPT]
    for ndr in (via_eval, via_web):
        assert [w.body for w in reattempt_writes(h.tms, ndr["awb"])] == [
            {"date": "2026-12-23", "slot": "afternoon", "note": "Customer confirmed"}]


async def test_web_view_is_customer_safe(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 22)
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    token = await _web_link(h, cid)
    r = await h.http.get(f"/api/chat/{token}")
    assert r.status_code == 200
    view = r.json()
    assert view["brand"] == "SyntheticBrand" and view["awb"] == "…0022"
    assert view["messages"][0]["direction"] == "out"
    assert [d["value"] for d in view["quick"]["days"]] == ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]
    assert {s["value"] for s in view["quick"]["slots"]} == {"morning", "afternoon", "evening"}
    for secret in (KEY_1, ndr["awb"], ndr["customer"]["phone"], ndr["address"]["line1"], ndr["customer"]["name"]):
        assert secret not in r.text
    assert "key" not in r.text.lower()


async def test_web_duplicate_client_message_is_processed_once(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 23, language="en")
    token = await _web_link(h, (await h.start(ndr["awb"])).json()["conversation_id"])
    await h.http.post(f"/api/chat/{token}/messages", json={"text": "tomorrow morning", "client_message_id": "a1"})
    first = await h.http.post(f"/api/chat/{token}/messages", json={"text": "yes", "client_message_id": "a2"})
    again = await h.http.post(f"/api/chat/{token}/messages", json={"text": "yes", "client_message_id": "a2"})
    assert len(first.json()["messages"]) == 1 and again.json()["messages"] == []
    assert len(reattempt_writes(h.tms, ndr["awb"])) == 1


async def test_tokens_are_channel_bound_and_expire(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 24)
    eval_cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    token = await _web_link(h, eval_cid)
    assert (await h.http.get(f"/api/chat/{eval_cid}")).status_code == 404
    r = await h.http.post(f"/api/eval/conversations/{token}/messages", json={"text": "kal"})
    assert r.status_code == 404
    h.clock.advance(timedelta(hours=24, seconds=1))
    assert (await h.http.get(f"/api/chat/{token}")).status_code == 404


async def test_web_chat_works_with_eval_routes_disabled(tmp_path: Path, fake_clock: FakeClock) -> None:
    tms = FakeTMS(clock=fake_clock)
    tms.tenant(KEY_1)
    ndr = seed(tms, KEY_1, 25, language="en")
    harness = await Harness(f"sqlite+aiosqlite:///{(tmp_path / 'web.db').as_posix()}", fake_clock, tms,
                            flag=False).init_db()
    try:
        # Outreach path without the evaluator: a configured tenant, a polled NDR and a link.
        from app.secrets import KeyResolver as KR

        harness.svc.keys = KR({"TMS_KEY_W": KEY_1})
        async with harness.svc.sessionmaker() as s, s.begin():
            tenant = Tenant(name="w", key_ref="TMS_KEY_W", key_fingerprint=key_fingerprint(KEY_1),
                            created_at=fake_clock.now())
            s.add(tenant)
        async with harness.svc.tms_client(tenant) as c:
            await harness.svc.ingestion.poll(tenant, c)
        async with harness.svc.sessionmaker() as s:
            conv = (await s.execute(select(Conversation.id))).scalar_one()
        await harness.svc.chat.ensure_opening(conv)
        token = await harness.svc.chat.create_session(conv, "web")
        r = await harness.http.post(f"/api/chat/{token}/messages", json={"text": "2026-12-23"})
        assert r.json()["messages"] == [
            {"text": "Which time on 23 December, Wednesday suits you: morning, afternoon or evening?"}]
        r = await harness.http.post(f"/api/chat/{token}/messages", json={"text": "evening"})
        r = await harness.http.post(f"/api/chat/{token}/messages", json={"text": "yes"})
        assert r.json()["messages"] == [{"text": "Done. Your delivery is booked for 23 December, Wednesday, evening slot."}]
        assert r.json()["view"]["state"] == "VERIFIED"
    finally:
        await harness.close()
