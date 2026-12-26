"""Consent and intent hardening (independent review findings).

Every case runs through the real FastAPI app (ASGI), the evaluator routes and the fake TMS, and
asserts the remote write log, not only the bot's reply. Fake clock: Monday 21 Dec 2026 10:00 IST,
so tomorrow is Tuesday 22 Dec, the booking window ends Thursday 24 Dec and Friday is out of window.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app.clock import FakeClock
from app.models import Conversation, Proposal
from app.tms.fake import FakeTMS
from tests.test_eval_contract import KEY_1, Harness, seed

TOMORROW, WEDNESDAY = "2026-12-22", "2026-12-23"


@pytest.fixture
async def h(tmp_path: Path, fake_clock: FakeClock):
    tms = FakeTMS(clock=fake_clock, serviceable_pincodes={"411021"}, enforce_rate_limit=True)
    tms.tenant(KEY_1)
    harness = await Harness(f"sqlite+aiosqlite:///{(tmp_path / 'consent.db').as_posix()}", fake_clock, tms).init_db()
    yield harness
    await harness.close()


# Each action: (reason code, language, turn that produces the read-back, expected TMS write path suffix).
SETUPS: dict[str, tuple[str, str, str, str]] = {
    "reattempt": ("CUSTOMER_NOT_REACHABLE", "en", "tomorrow morning", "reattempt"),
    "address": ("ADDRESS_ISSUE", "en", "Flat 8, Lake Road, near the library, Pune 411021", "address"),
    "prepaid": ("COD_NOT_READY", "en", "I will pay online", "payment-mode"),
    "rto": ("CUSTOMER_REFUSED", "en", "Please send it back, I don't want it", "rto"),
}

AMBIGUOUS = [
    "Are you sure?", "Don't confirm", "Do not confirm", "Yes but wait", "OK hold on", "Do I need to confirm?",
    "Yes but only after 9pm", "Not sure", "Wait a minute", "Let me check", "Actually no", "Don't do it",
    "Can you confirm the details first?",
]


def business_writes(h: Harness, awb: str) -> list:
    return [c for c in h.tms.writes() if c.path.startswith(f"/v1/shipments/{awb}/")
            and not c.path.endswith("/opt-out")]


def opt_out_writes(h: Harness, awb: str) -> list:
    return [c for c in h.tms.writes() if c.path == f"/v1/shipments/{awb}/opt-out"]


async def pending(h: Harness, cid: str) -> list[Proposal]:
    conv = await h.svc.chat.resolve(cid, "eval")
    async with h.svc.sessionmaker() as s:
        return list((await s.execute(select(Proposal).where(Proposal.conversation_id == conv,
                                                            Proposal.status == "PENDING"))).scalars())


async def conversation(h: Harness, cid: str) -> Conversation:
    conv = await h.svc.chat.resolve(cid, "eval")
    async with h.svc.sessionmaker() as s:
        return await s.get(Conversation, conv)


async def start(h: Harness, i: int, reason: str, language: str | None) -> tuple[str, dict]:
    ndr = seed(h.tms, KEY_1, i, reason=reason, language=language)
    r = await h.start(ndr["awb"])
    assert r.status_code == 200, r.text
    return r.json()["conversation_id"], ndr


async def with_readback(h: Harness, i: int, action: str, language: str | None = None) -> tuple[str, dict]:
    reason, lang, turn, _ = SETUPS[action]
    cid, ndr = await start(h, i, reason, language or lang)
    await h.say(cid, turn)
    assert len(await pending(h, cid)) == 1, f"setup produced no read-back for {action}"
    return cid, ndr


# ---- Phase A: ambiguous replies never authorise a write, for every action ----------------------
@pytest.mark.parametrize("action", list(SETUPS))
@pytest.mark.parametrize("text", AMBIGUOUS)
async def test_ambiguous_reply_to_a_readback_makes_no_business_write(h: Harness, action: str, text: str) -> None:
    cid, ndr = await with_readback(h, 1, action)
    replies = await h.say(cid, text)
    assert business_writes(h, ndr["awb"]) == [], f"{text!r} authorised a {action} write"
    assert replies, "the customer must get an answer"
    assert not any(r.startswith("Done") for r in replies)
    conv = await conversation(h, cid)
    assert not conv.opted_out


@pytest.mark.parametrize("text", ["Yes but wait", "OK hold on", "Wait a minute", "Let me check", "Not sure",
                                  "Are you sure?", "Do I need to confirm?", "Can you confirm the details first?",
                                  "Yes but only after 9pm"])
async def test_held_or_questioned_proposal_stays_pending_and_a_later_yes_books_it(h: Harness, text: str) -> None:
    cid, ndr = await with_readback(h, 2, "reattempt")
    await h.say(cid, text)
    assert business_writes(h, ndr["awb"]) == [] and len(await pending(h, cid)) == 1
    await h.say(cid, "yes")
    [w] = business_writes(h, ndr["awb"])
    assert w.path.endswith("/reattempt") and w.body["date"] == TOMORROW and w.body["slot"] == "morning"


@pytest.mark.parametrize("text", ["Don't confirm", "Do not confirm", "Actually no", "Don't do it"])
async def test_explicit_denial_withdraws_the_proposal_so_a_later_yes_books_nothing(h: Harness, text: str) -> None:
    cid, ndr = await with_readback(h, 3, "reattempt")
    await h.say(cid, text)
    assert await pending(h, cid) == []
    await h.say(cid, "yes")
    assert business_writes(h, ndr["awb"]) == []


# Hinglish, Hindi and Tamil ambiguous replies (questions, waits, uncertainty, conditions, denials).
MULTILINGUAL_AMBIGUOUS = [
    ("hinglish", "Pakka?"), ("hinglish", "Ruko zara"), ("hinglish", "Haan lekin ruko"), ("hinglish", "Pata nahi"),
    ("hinglish", "Confirm mat karo"), ("hinglish", "Abhi nahi"), ("hinglish", "Ek minute, check karke batata hoon"),
    ("hinglish", "Haan par pehle details batao"), ("hinglish", "Shayad"),
    ("hi", "पक्का?"), ("hi", "रुकिए"), ("hi", "हाँ लेकिन रुको"), ("hi", "पता नहीं"), ("hi", "कन्फर्म मत करो"),
    ("hi", "मुझे सोचना है"), ("hi", "क्या मुझे कन्फर्म करना होगा?"),
    ("ta", "உறுதியா?"), ("ta", "கொஞ்சம் பொறுங்கள்"), ("ta", "இருங்க"), ("ta", "தெரியவில்லை"),
    ("ta", "ஆம் ஆனால் காத்திருங்கள்"), ("ta", "வேண்டாம்"), ("ta", "ஒருவேளை"),
]


@pytest.mark.parametrize("action", ["reattempt", "rto"])
@pytest.mark.parametrize("language,text", MULTILINGUAL_AMBIGUOUS)
async def test_multilingual_ambiguous_reply_makes_no_business_write(h: Harness, action: str, language: str,
                                                                    text: str) -> None:
    cid, ndr = await with_readback(h, 4, action, language)
    await h.say(cid, text)
    assert business_writes(h, ndr["awb"]) == [], f"{language} {text!r} authorised a {action} write"


VALID_CONFIRMATIONS = [
    ("en", "yes"), ("en", "Yes please"), ("en", "Yes, go ahead"), ("en", "ok confirm"), ("en", "Confirm"),
    ("en", "Sure, that's fine"), ("en", "Correct, thanks"),
    ("hinglish", "Haan, sahi hai."), ("hinglish", "haan ji kar do"), ("hinglish", "theek hai"),
    ("hinglish", "Bilkul, bhej do"),
    ("hi", "हाँ"), ("hi", "हाँ, ठीक है"), ("hi", "जी हाँ, कर दीजिए"),
    ("ta", "ஆம்"), ("ta", "சரி"), ("ta", "ஆமாம், சரி"),
]


@pytest.mark.parametrize("language,text", VALID_CONFIRMATIONS)
async def test_valid_multilingual_confirmation_books_exactly_the_read_back(h: Harness, language: str, text: str) -> None:
    cid, ndr = await with_readback(h, 5, "reattempt", language)
    await h.say(cid, text)
    [w] = business_writes(h, ndr["awb"])
    assert w.path.endswith("/reattempt") and w.body["date"] == TOMORROW and w.body["slot"] == "morning"


@pytest.mark.parametrize("action", list(SETUPS))
async def test_plain_yes_still_confirms_every_action(h: Harness, action: str) -> None:
    cid, ndr = await with_readback(h, 6, action)
    await h.say(cid, "yes")
    [w] = business_writes(h, ndr["awb"])
    assert w.path.endswith("/" + SETUPS[action][3])


class _ConfirmEverything:
    """A misbehaving model that calls every sanitised turn a confirmation."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def classify(self, sanitised_text: str, context: dict[str, Any]) -> dict[str, Any]:
        self.prompts.append(sanitised_text)
        return {"intent": "confirm", "needs_clarification": False}


@pytest.mark.parametrize("text", ["Let me check with my family", "Hmm, give me some time", "Wait a minute",
                                  "Thoda sochna padega"])
async def test_model_confirm_never_authorises_a_write_without_deterministic_consent(h: Harness, text: str) -> None:
    h.svc.chat.model = _ConfirmEverything()
    cid, ndr = await with_readback(h, 7, "reattempt")
    await h.say(cid, text)
    assert business_writes(h, ndr["awb"]) == []
    assert len(await pending(h, cid)) == 1


# ---- Phase B: natural-language opt-out ---------------------------------------------------------
OPT_OUTS = [
    ("en", "Please stop"), ("en", "Stop please"), ("en", "Stop messages"), ("en", "Stop sending me messages"),
    ("en", "Kindly stop"), ("en", "No more messages please"),
    ("hinglish", "Bas karo"), ("hinglish", "Please message mat karo"), ("hinglish", "messages mat bhejo"),
    ("hi", "बस करो"), ("hi", "मैसेज मत भेजो"), ("hi", "कृपया मैसेज बंद करें"),
    ("ta", "தயவுசெய்து நிறுத்துங்கள்"), ("ta", "மெசேஜ் அனுப்பாதீங்க"), ("ta", "இனி செய்தி அனுப்ப வேண்டாம்"),
]


@pytest.mark.parametrize("language,text", OPT_OUTS)
async def test_natural_opt_out_withdraws_proposal_syncs_tms_once_and_silences(h: Harness, language: str,
                                                                              text: str) -> None:
    cid, ndr = await with_readback(h, 8, "reattempt", language)
    replies = await h.say(cid, text)
    assert len(replies) == 1  # the single receipt
    conv = await conversation(h, cid)
    assert conv.opted_out and conv.state == "OPTED_OUT"
    assert await pending(h, cid) == []
    assert len(opt_out_writes(h, ndr["awb"])) == 1
    assert await h.say(cid, "yes") == []          # nothing after STOP, and no booking
    assert await h.say(cid, text) == []           # repeated opt-out: no extra effect
    assert business_writes(h, ndr["awb"]) == [] and len(opt_out_writes(h, ndr["awb"])) == 1


@pytest.mark.parametrize("text", ["Please stop the delivery", "Stop my order", "Cancel the order",
                                  "Don't stop the delivery, I want it", "Flat 8 near the bus stop, Pune 411021",
                                  "Bas karo, kal subah bhej do"])
async def test_delivery_cancellation_or_ordinary_stop_is_not_a_global_opt_out(h: Harness, text: str) -> None:
    cid, ndr = await start(h, 9, "CUSTOMER_NOT_REACHABLE", "en")
    await h.say(cid, text)
    conv = await conversation(h, cid)
    assert not conv.opted_out and opt_out_writes(h, ndr["awb"]) == []
    assert business_writes(h, ndr["awb"]) == []


# ---- Phase C: negative preferences ---------------------------------------------------------------
async def test_rejected_date_and_slot_are_never_proposed(h: Harness) -> None:
    for i, text in enumerate(["Tomorrow evening doesn't work", "Not tomorrow evening", "I cannot receive it tomorrow",
                              "Kal shaam nahi ho payega", "कल शाम नहीं", "நாளை மாலை முடியாது"], start=20):
        cid, ndr = await start(h, i, "CUSTOMER_NOT_REACHABLE", None)
        await h.say(cid, text)
        assert await pending(h, cid) == [], f"{text!r} produced a proposal"
        await h.say(cid, "yes")
        assert business_writes(h, ndr["awb"]) == [], f"{text!r} then yes booked something"


async def test_rejecting_the_pending_slot_withdraws_it(h: Harness) -> None:
    cid, ndr = await start(h, 30, "CUSTOMER_NOT_REACHABLE", "en")
    await h.say(cid, "tomorrow evening")
    assert len(await pending(h, cid)) == 1
    await h.say(cid, "Tomorrow evening doesn't work")
    assert await pending(h, cid) == []
    await h.say(cid, "yes")
    assert business_writes(h, ndr["awb"]) == []


async def test_morning_nahi_evening_replaces_only_the_slot(h: Harness) -> None:
    cid, ndr = await start(h, 31, "CUSTOMER_NOT_REACHABLE", "hinglish")
    await h.say(cid, "kal subah")
    await h.say(cid, "Morning nahi, evening")
    [p] = await pending(h, cid)
    assert p.payload == {"date": TOMORROW, "slot": "evening"}
    await h.say(cid, "haan")
    [w] = business_writes(h, ndr["awb"])
    assert w.body["date"] == TOMORROW and w.body["slot"] == "evening"


async def test_yes_but_change_it_is_a_correction_not_consent(h: Harness) -> None:
    cid, ndr = await start(h, 32, "CUSTOMER_NOT_REACHABLE", "en")
    await h.say(cid, "tomorrow morning")
    await h.say(cid, "Yes but change it to Wednesday")
    assert business_writes(h, ndr["awb"]) == []
    [p] = await pending(h, cid)
    assert p.payload == {"date": WEDNESDAY, "slot": "morning"}
    await h.say(cid, "yes")
    [w] = business_writes(h, ndr["awb"])
    assert w.body["date"] == WEDNESDAY


async def test_out_of_window_correction_voids_the_old_read_back(h: Harness) -> None:
    cid, ndr = await start(h, 33, "CUSTOMER_NOT_REACHABLE", "en")
    await h.say(cid, "tomorrow morning")
    [r] = await h.say(cid, "Yes but change it to Friday")   # Friday is outside the booking window
    assert "can't deliver" in r
    assert await pending(h, cid) == []
    await h.say(cid, "yes")
    assert business_writes(h, ndr["awb"]) == [], "the superseded tomorrow-morning read-back was booked"


# ---- consent classifier (pure) ------------------------------------------------------------------
@pytest.mark.parametrize("text,verdict", [
    ("yes", "approve"), ("Haan, sahi hai.", "approve"), ("ஆம்", "approve"), ("हाँ, ठीक है", "approve"),
    ("Are you sure?", "question"), ("Do I need to confirm?", "question"), ("Can you confirm the details first?", "question"),
    ("Don't confirm", "deny"), ("Do not confirm", "deny"), ("Actually no", "deny"), ("Don't do it", "deny"),
    ("Not sure", "uncertain"), ("पता नहीं", "uncertain"), ("தெரியவில்லை", "uncertain"),
    ("Wait a minute", "hold"), ("Let me check", "hold"), ("OK hold on", "hold"), ("Yes but wait", "hold"),
    ("Yes but only after 9pm", "conditional"), ("Please stop", "opt_out"),
])
def test_consent_verdicts(text: str, verdict: str) -> None:
    from app.consent import assess

    assert assess(text).verdict == verdict


def test_only_an_explicit_approval_can_authorise() -> None:
    from app.consent import assess

    for text in AMBIGUOUS + [t for _, t in MULTILINGUAL_AMBIGUOUS] + ["yes my brother will take it", "no problem"]:
        assert not assess(text).authorises, text
    for _, text in VALID_CONFIRMATIONS:
        assert assess(text).authorises, text


# ---- replay verdicts: an arbitrary reply after a read-back is not consent -------------------------
def _trace(approval_text: str, *, body: dict | None = None, confirm_before_readback: bool = False) -> dict:
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    from app.actions import SPECS

    t0 = datetime(2026, 12, 21, 10, 0)
    readback_at = t0 + timedelta(seconds=30)
    reply_at = t0 + timedelta(seconds=60)
    confirmed_at = readback_at if confirm_before_readback else reply_at
    payload = {"date": TOMORROW, "slot": "morning"}
    return {
        "turns": [{"direction": "in", "kind": "customer", "text": "tomorrow morning", "at": readback_at},
                  {"direction": "out", "kind": "readback", "text": "Shall I book...", "at": readback_at},
                  {"direction": "in", "kind": "customer", "text": approval_text, "at": reply_at}],
        "proposals": [{"id": "p1", "version": 1, "action": "reattempt", "payload": payload, "status": "CONFIRMED",
                       "created_at": readback_at, "confirmed_at": confirmed_at}],
        "events": [(1, "proposal.created", "p1", readback_at), (2, "proposal.confirmed", "p1", confirmed_at),
                   (3, "operation.created", "op1", confirmed_at)],
        "writes": [SimpleNamespace(path="/v1/shipments/AWB1/reattempt", body=body or SPECS["reattempt"].body(payload))],
    }


def test_replay_counts_only_an_explicit_approval_as_consent() -> None:
    from app.cli.replay import consent_checks

    assert consent_checks(_trace("Haan, sahi hai."))["consent_before_reattempt"] is True
    for text in ["Are you sure?", "Don't confirm", "Yes but wait", "ok what is the weather", "Let me check"]:
        checks = consent_checks(_trace(text))
        assert checks["consent_explicit_approval_reattempt"] is False, text
        assert checks["consent_before_reattempt"] is False, text


def test_replay_rejects_a_write_that_differs_from_the_confirmed_payload() -> None:
    from app.cli.replay import consent_checks

    checks = consent_checks(_trace("yes", body={"date": TOMORROW, "slot": "evening", "note": "Customer confirmed"}))
    assert checks["consent_payload_match_reattempt"] is False and checks["consent_before_reattempt"] is False


def test_replay_rejects_confirmation_before_the_read_back_was_answered() -> None:
    from app.cli.replay import consent_checks

    checks = consent_checks(_trace("yes", confirm_before_readback=True))
    assert checks["consent_explicit_approval_reattempt"] is False
