"""P5: one durable reminder then handoff, STOP as a priority interrupt, PII canaries.

Fake clock (Monday 21 Dec 2026 10:00 IST), in-process fake TMS, captured model prompts and logs,
competing worker instances and app restarts on the same database.
Gate: race STOP against a reminder, restart and send another message; assert one opt-out effect,
zero later replies, zero RTO calls and no canaries.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.clock import FakeClock
from app.crypto import FAKE_MODE_DEV_SECRET
from app.models import Conversation, Job, Message, OpsAlert, TimelineEvent
from app.safety import SafetyService, Suppressed
from app.tms.fake import FakeTMS, Fault
from tests.test_eval_contract import KEY_1, Harness, seed

OPTED = "CUSTOMER_OPTED_OUT"


@pytest.fixture
def db(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{(tmp_path / 'p5.db').as_posix()}"


@pytest.fixture
def tms(fake_clock: FakeClock) -> FakeTMS:
    t = FakeTMS(clock=fake_clock, serviceable_pincodes={"411021", "560099"}, enforce_rate_limit=True)
    t.tenant(KEY_1)
    return t


@pytest.fixture
async def h(db: str, fake_clock: FakeClock, tms: FakeTMS):
    harness = await Harness(db, fake_clock, tms).init_db()
    yield harness
    await harness.close()


def second_worker(h: Harness, name: str = "worker-2") -> SafetyService:
    return SafetyService(h.svc.sessionmaker, h.clock, h.svc.tms_client, secret=FAKE_MODE_DEV_SECRET, worker_id=name,
                         reminder_after=timedelta(minutes=20), handoff_after=timedelta(minutes=60),
                         data_source="fake", turn_lock=h.svc.chat._turn_lock)


async def outbound(h: Harness, cid: str) -> list[Message]:
    conv = await h.svc.chat.resolve(cid, "eval")
    async with h.svc.sessionmaker() as s:
        rows = (await s.execute(select(Message).where(Message.conversation_id == conv,
                                                      Message.direction == "out"))).scalars().all()
    return sorted(rows, key=lambda m: m.created_at)


async def kinds(h: Harness, cid: str) -> list[str]:
    return [m.kind for m in await outbound(h, cid)]


async def start(h: Harness, i: int, **kw) -> tuple[str, dict]:
    ndr = seed(h.tms, KEY_1, i, **kw)
    r = await h.start(ndr["awb"])
    assert r.status_code == 200
    return r.json()["conversation_id"], ndr


# ---- one reminder, then handoff ---------------------------------------------------------
async def test_no_reply_one_reminder_then_handoff_and_no_shipment_change(h: Harness) -> None:
    cid, ndr = await start(h, 1, language="hinglish")
    h.clock.advance(timedelta(minutes=19))
    assert await h.svc.safety.run_due() == []
    h.clock.advance(timedelta(minutes=1))
    assert await h.svc.safety.run_due() == [("reminder", "DONE", "sent")]
    [_, reminder] = await outbound(h, cid)
    assert reminder.protected_text.startswith("SyntheticBrand se ek reminder, order …0001 ke baare mein.")
    assert await h.svc.safety.run_due() == []  # never a second reminder
    h.clock.advance(timedelta(minutes=40))
    assert await h.svc.safety.run_due() == [("handoff", "DONE", "handed_off")]
    assert await kinds(h, cid) == ["opening.schedule", "reminder"]  # handoff sends nothing to the customer
    async with h.svc.sessionmaker() as s:
        conv = (await s.execute(select(Conversation))).scalar_one()
        alerts = [a.kind for a in (await s.execute(select(OpsAlert))).scalars()]
    assert conv.state == "HANDOFF" and alerts == ["handoff_no_reply"]
    assert h.tms.writes() == []
    assert await h.say(cid, "kal subah") == []  # automation stopped; the desk owns it


async def test_any_reply_cancels_the_reminder(h: Harness) -> None:
    cid, _ = await start(h, 2, language="en")
    await h.say(cid, "hmm let me check")
    h.clock.advance(timedelta(hours=2))
    assert await h.svc.safety.run_due() == []
    async with h.svc.sessionmaker() as s:
        jobs = {j.job_type: (j.status, j.result) for j in (await s.execute(select(Job))).scalars()}
    assert jobs == {"reminder": ("CANCELLED", "customer_replied"), "handoff": ("CANCELLED", "customer_replied")}
    assert "reminder" not in await kinds(h, cid)


async def test_competing_workers_send_one_reminder(h: Harness) -> None:
    cid, _ = await start(h, 3, language="en")
    h.clock.advance(timedelta(minutes=21))
    workers = [h.svc.safety, second_worker(h), second_worker(h, "worker-3")]
    results = await asyncio.gather(*[w.run_due() for w in workers])
    assert sum(r == [("reminder", "DONE", "sent")] for r in results) == 1
    assert (await kinds(h, cid)).count("reminder") == 1


async def test_no_reply_across_two_restarts_gives_one_reminder_then_ops(db: str, fake_clock: FakeClock,
                                                                       tms: FakeTMS) -> None:
    """Challenge 16."""
    first = await Harness(db, fake_clock, tms).init_db()
    cid, _ = await start(first, 4, language="en")
    fake_clock.advance(timedelta(minutes=25))
    await first.svc.safety.run_due()
    await first.close()
    second = Harness(db, fake_clock, tms)  # restart 1: reminder already sent, nothing new
    assert await second.svc.safety.run_due() == []
    await second.close()
    fake_clock.advance(timedelta(minutes=40))
    third = Harness(db, fake_clock, tms)  # restart 2: handoff
    try:
        assert await third.svc.safety.run_due() == [("handoff", "DONE", "handed_off")]
        assert await kinds(third, cid) == ["opening.schedule", "reminder"]
    finally:
        await third.close()


async def test_expired_reminder_lease_is_recovered_once(h: Harness) -> None:
    cid, _ = await start(h, 5, language="en")
    h.clock.advance(timedelta(minutes=21))
    async with h.svc.sessionmaker() as s:
        job_id = (await s.execute(select(Job.id).where(Job.job_type == "reminder"))).scalar_one()
    assert await second_worker(h)._claim(job_id) is not None  # claimed, then that worker died
    assert await h.svc.safety.run_due() == []                 # lease still held
    h.clock.advance(timedelta(minutes=2))
    assert await h.svc.safety.run_due() == [("reminder", "DONE", "sent")]
    assert (await kinds(h, cid)).count("reminder") == 1


async def test_reminder_rechecks_ownership_at_dispatch(h: Harness) -> None:
    cid, _ = await start(h, 6, language="en")
    conv = await h.svc.chat.resolve(cid, "eval")
    async with h.svc.sessionmaker() as s, s.begin():
        (await s.get(Conversation, conv)).owner = "operator:fatima"
    h.clock.advance(timedelta(minutes=21))
    assert await h.svc.safety.run_due() == [("reminder", "CANCELLED", "human_owner")]


# ---- STOP -------------------------------------------------------------------------------
async def test_stop_before_reminder_due_cancels_all_contact(h: Harness) -> None:
    """Challenge 07 (ordered case): suppression wins before dispatch."""
    cid, ndr = await start(h, 7, language="en")
    assert await h.say(cid, "stop") == ["Okay, we will not message you again about this order."]
    h.clock.advance(timedelta(hours=2))
    assert await h.svc.safety.run_due() == []
    assert await kinds(h, cid) == ["opening.schedule", "stop.receipt"]
    assert h.tms.committed_effects(KEY_1, ndr["awb"], OPTED) == 1


async def test_repeated_stop_has_no_extra_receipt_or_effect(h: Harness) -> None:
    """Challenge 22."""
    cid, ndr = await start(h, 8, language="en")
    await h.say(cid, "STOP")
    assert await h.say(cid, "STOP") == []
    assert await h.say(cid, "please stop messaging me") == []
    assert (await kinds(h, cid)).count("stop.receipt") == 1
    assert len([w for w in h.tms.writes() if w.path.endswith("/opt-out")]) == 1
    assert h.tms.committed_effects(KEY_1, ndr["awb"], OPTED) == 1


async def test_stop_is_never_an_rto_and_cancels_a_pending_proposal(h: Harness) -> None:
    cid, ndr = await start(h, 9, language="en", reason="CUSTOMER_REFUSED")
    await h.say(cid, "I don't want it")          # RTO read-back pending
    await h.say(cid, "stop")
    await h.say(cid, "yes")                      # would have confirmed the RTO
    assert [w.path.rsplit("/", 1)[-1] for w in h.tms.writes()] == ["opt-out"]


async def test_insult_with_stop_wasting_my_time_is_not_an_opt_out(h: Harness) -> None:
    cid, ndr = await start(h, 10, language="en")
    [r] = await h.say(cid, "stop wasting my time")
    assert r.startswith("I'm sorry for the trouble.")
    assert h.tms.writes() == []
    async with h.svc.sessionmaker() as s:
        conv = (await s.execute(select(Conversation))).scalar_one()
    assert not conv.opted_out and conv.state == "CLOSED"


async def test_opt_out_sync_failure_keeps_suppression_and_retries_without_reopening(h: Harness) -> None:
    cid, ndr = await start(h, 11, language="en")
    h.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{ndr['awb']}/opt-out", status=503, times=1))
    h.tms.add_fault(Fault(method="GET", path=f"/v1/shipments/{ndr['awb']}", status=503, times=50))
    assert await h.say(cid, "STOP") == ["Okay, we will not message you again about this order."]
    assert h.tms.committed_effects(KEY_1, ndr["awb"], OPTED) == 0
    assert await h.say(cid, "hello?") == []
    h.tms.faults.clear()
    h.clock.advance(timedelta(minutes=5))
    assert await h.svc.safety.run_due() == [("tms_opt_out", "DONE", "verified_response")]
    assert h.tms.committed_effects(KEY_1, ndr["awb"], OPTED) == 1
    keys = {w.idempotency_key for w in h.tms.writes() if w.path.endswith("/opt-out")}
    assert len(keys) == 1  # one stable key across attempts
    assert await kinds(h, cid) == ["opening.schedule", "stop.receipt"]


async def test_opt_out_lost_response_is_verified_from_shipment_state(h: Harness) -> None:
    cid, ndr = await start(h, 12, language="en")
    h.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{ndr['awb']}/opt-out", commit_then_drop=True))
    await h.say(cid, "STOP")
    async with h.svc.sessionmaker() as s:
        job = (await s.execute(select(Job).where(Job.job_type == "tms_opt_out"))).scalar_one()
    assert (job.status, job.result) == ("DONE", "verified_remote")
    assert h.tms.committed_effects(KEY_1, ndr["awb"], OPTED) == 1
    assert len([w for w in h.tms.writes() if w.path.endswith("/opt-out")]) == 1


async def test_opt_out_applies_to_other_conversations_for_the_same_recipient(h: Harness) -> None:
    cid_a, _ = await start(h, 13, language="en")
    other = seed(h.tms, KEY_1, 14, language="en")  # same synthetic phone, different order
    await h.say(cid_a, "STOP")
    r = await h.start(other["awb"])
    assert r.status_code == 200 and r.json()["messages"] == []  # no opening to an opted-out recipient
    assert await h.say(r.json()["conversation_id"], "tomorrow morning") == []
    assert [w.path.rsplit("/", 1)[-1] for w in h.tms.writes()] == ["opt-out"]


async def test_operator_path_obeys_ownership_and_stop(h: Harness) -> None:
    cid, _ = await start(h, 15, language="en")
    conv = await h.svc.chat.resolve(cid, "eval")
    with pytest.raises(Suppressed, match="does not own"):
        await h.svc.safety.send_operator_message(conv, "operator:fatima", "Hello")
    async with h.svc.sessionmaker() as s, s.begin():
        (await s.get(Conversation, conv)).owner = "operator:fatima"
    await h.svc.safety.send_operator_message(conv, "operator:fatima", "Hello, this is Fatima from the desk.")
    async with h.svc.sessionmaker() as s, s.begin():
        (await s.get(Conversation, conv)).opted_out = True
    with pytest.raises(Suppressed, match="opted out"):
        await h.svc.safety.send_operator_message(conv, "operator:fatima", "One more thing")
    assert (await kinds(h, cid)).count("operator") == 1


# ---- the gate -----------------------------------------------------------------------------
CANARY = {"name": "Zephyrine Quillfeather", "phone": "9123409876", "line1": "Flat 77, Canary Lane",
          "pincode": "560099", "awb": "CANARYAWB7731"}
CANARY_KEY = "canary-tms-key-00000000000000000000000000"


class RecordingModel:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def classify(self, text: str, context: dict) -> dict:
        self.prompts.append(text)
        return {"intent": "unknown", "needs_clarification": True}


def _canaries_in(blob: str) -> list[str]:
    values = list(CANARY.values()) + [CANARY_KEY, CANARY["name"].split()[0], CANARY["phone"][-6:]]
    return [v for v in values if v in blob]


@pytest.mark.parametrize("order", ["stop_first", "reminder_first", "concurrent"])
async def test_gate_stop_races_reminder_restart_then_another_message(
        db: str, fake_clock: FakeClock, tms: FakeTMS, caplog: pytest.LogCaptureFixture, order: str) -> None:
    tms.tenant(CANARY_KEY)
    ndr = seed(tms, CANARY_KEY, 40, awb=CANARY["awb"], language="en", reason="ADDRESS_ISSUE")
    ndr["customer"].update(name=CANARY["name"], phone=CANARY["phone"])
    tms.tenant(CANARY_KEY).shipments[CANARY["awb"]]["address"] = {"line1": CANARY["line1"], "city": "Testcity",
                                                                   "pincode": CANARY["pincode"]}
    logging.getLogger("recoverai").propagate = True
    caplog.set_level(logging.DEBUG)

    h = await Harness(db, fake_clock, tms).init_db()
    model = RecordingModel()
    h.svc.chat.model = model
    cid = (await h.start(CANARY["awb"], CANARY_KEY)).json()["conversation_id"]
    await h.say(cid, f"{CANARY['line1']}, near the canary tower, {CANARY['pincode']}")  # address read-back
    await h.say(cid, f"hi this is {CANARY['name']} calling about my parcel")              # reaches the model
    # Reply cancelled the reminder; reopen silence by re-arming one (as a fresh nudge would be).
    conv = await h.svc.chat.resolve(cid, "eval")
    async with h.svc.sessionmaker() as s, s.begin():
        job = (await s.execute(select(Job).where(Job.conversation_id == conv, Job.job_type == "reminder"))).scalar_one()
        job.status, job.due_at = "PENDING", fake_clock.now()
        await s.execute(Message.__table__.delete().where(Message.conversation_id == conv, Message.direction == "in"))
        (await s.get(Conversation, conv)).state = "COLLECTING"
    worker2 = second_worker(h)

    if order == "stop_first":
        await h.say(cid, "STOP")
        await asyncio.gather(h.svc.safety.run_due(), worker2.run_due())
    elif order == "reminder_first":
        await asyncio.gather(h.svc.safety.run_due(), worker2.run_due())
        await h.say(cid, "STOP")
    else:
        await asyncio.gather(h.say(cid, "STOP"), h.svc.safety.run_due(), worker2.run_due())
    await h.close()

    fake_clock.advance(timedelta(hours=3))
    restarted = Harness(db, fake_clock, tms)  # restart
    try:
        await restarted.svc.safety.run_due()
        await restarted.svc.operations.run_due()
        later = await restarted.say(cid, "actually yes please update it")
        assert later == [], "zero replies after STOP"
        msgs = await outbound(restarted, cid)
        receipt_at = [i for i, m in enumerate(msgs) if m.kind == "stop.receipt"]
        assert len(receipt_at) == 1 and receipt_at[0] == len(msgs) - 1, [m.kind for m in msgs]
        assert [m.kind for m in msgs].count("reminder") <= 1
        if order == "stop_first":
            assert "reminder" not in [m.kind for m in msgs]
        assert tms.committed_effects(CANARY_KEY, CANARY["awb"], OPTED) == 1, "one opt-out effect"
        writes = [w.path.rsplit("/", 1)[-1] for w in tms.writes()]
        assert "rto" not in writes and writes == ["opt-out"], writes  # no RTO, no address write
        async with restarted.svc.sessionmaker() as s:
            timeline = json.dumps([[e.event_type, e.data] for e in (await s.execute(select(TimelineEvent))).scalars()])
            alerts = json.dumps([a.detail for a in (await s.execute(select(OpsAlert))).scalars()])
            jobs = json.dumps([[j.job_type, j.result] for j in (await s.execute(select(Job))).scalars()])
        bad = restarted.http.post("/api/eval/conversations", json={"awb": CANARY["awb"], "tms_api_key": "x" * 12})
        err = (await bad).text
    finally:
        await restarted.close()
    assert model.prompts and all(_canaries_in(p) == [] for p in model.prompts), model.prompts
    for label, blob in (("logs", caplog.text), ("timeline", timeline), ("alerts", alerts), ("jobs", jobs),
                        ("error response", err)):
        assert _canaries_in(blob) == [], f"canary in {label}"


async def test_exception_paths_do_not_leak_canaries(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    logging.getLogger("recoverai").propagate = True
    ndr = seed(h.tms, KEY_1, 41, awb=CANARY["awb"], language="en")
    ndr["customer"]["phone"] = CANARY["phone"]
    h.tms.add_fault(Fault(path="/v1/ndr", raise_error=httpx.ReadTimeout, times=50))
    with caplog.at_level(logging.DEBUG):
        r = await h.start(CANARY["awb"])
    assert r.status_code == 503
    assert _canaries_in(r.text + caplog.text) == []
