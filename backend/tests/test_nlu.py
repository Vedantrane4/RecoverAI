"""Local interpreter: dates in IST, slots, consent words, language detection, no false matches."""
from __future__ import annotations

from datetime import datetime

import pytest

from app.clock import IST
from app.nlu import detect_language, interpret

MON = datetime(2026, 12, 21, 10, 0, tzinfo=IST)


@pytest.mark.parametrize("text, date, slot", [
    ("Parso subah bhej do.", "2026-12-23", "morning"),
    ("kal shaam", "2026-12-22", "evening"),
    ("aaj dopahar", "2026-12-21", "afternoon"),
    ("Tomorrow afternoon please", "2026-12-22", "afternoon"),
    ("day after tomorrow in the evening", "2026-12-23", "evening"),
    ("23 December morning", "2026-12-23", "morning"),
    ("December 24th, evening", "2026-12-24", "evening"),
    ("2026-12-24", "2026-12-24", None),
    ("Wednesday", "2026-12-23", None),
    ("budhvar ko subah", "2026-12-23", "morning"),
    ("कल सुबह", "2026-12-22", "morning"),
    ("परसों शाम को भेज दीजिए", "2026-12-23", "evening"),
    ("நாளை காலையில்", "2026-12-22", "morning"),
    ("புதன்கிழமை மாலை", "2026-12-23", "evening"),
])
def test_reattempt_fields(text: str, date: str, slot: str | None) -> None:
    it = interpret(text, MON)
    assert it.intent == "reattempt" and it.date == date and it.slot == slot


def test_correction_with_slot_only() -> None:
    it = interpret("Nahi, afternoon mein.", MON)
    assert it.intent == "reattempt" and it.slot == "afternoon" and it.date is None and it.negate


@pytest.mark.parametrize("text", ["Haan, sahi hai.", "yes", "ok", "हाँ", "ஆம்", "theek hai", "Confirm"])
def test_affirm(text: str) -> None:
    it = interpret(text, MON)
    assert it.intent == "confirm" and it.affirm and not it.negate


@pytest.mark.parametrize("text", ["nahi", "no", "नहीं", "இல்லை"])
def test_deny(text: str) -> None:
    assert interpret(text, MON).intent == "deny"


def test_no_is_never_read_as_yes() -> None:
    it = interpret("nahi ji, theek nahi hai", MON)
    assert it.intent == "deny" and not it.affirm


def test_native_words_do_not_match_inside_longer_words() -> None:
    # "निकल" contains "कल" (tomorrow) and "करना" ends with "ना"; neither is a date or a negation.
    it = interpret("पैकेट निकल गया क्या? मुझे करना है", MON)
    assert it.date is None and it.intent != "reattempt" and not it.negate


@pytest.mark.parametrize("text, lang", [
    ("Parso subah bhej do.", "hinglish"), ("Can you deliver tomorrow morning?", "en"),
    ("कल सुबह", "hi"), ("நாளை காலை", "ta"), ("Please do it tomorrow", "en"), ("call me tomorrow", "en"),
])
def test_language_detection(text: str, lang: str) -> None:
    assert detect_language(text.lower()) == lang


def test_stop_is_priority_but_not_inside_an_insult() -> None:
    assert interpret("STOP", MON).intent == "stop"
    assert interpret("please stop messaging me", MON).intent == "stop"
    assert interpret("stop wasting my time", MON).intent != "stop"  # contextual handling (P5)


def test_language_button_choice() -> None:
    it = interpret("தமிழ்", MON)
    assert it.intent == "language" and it.language == "ta"


def test_short_ok_is_not_meaningful() -> None:
    assert not interpret("ok", MON).meaningful
    assert not interpret("yes", MON).meaningful
    assert interpret("parso subah bhej do", MON).meaningful
    assert interpret("tomorrow evening", MON).meaningful  # short but carries content
