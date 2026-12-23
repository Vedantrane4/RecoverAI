"""The offline replay runner on synthetic cases (the private pack is never used in CI).

Checks that labels never reach the service, predictions come from observed effects, and the scorer
accepts the output.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

import app.cli.replay as replay_mod
from app.cli.replay import _inputs, replay

TOOLS = Path(__file__).resolve().parents[1].parent / "tools"
if (TOOLS / "score.py").exists():  # the API image contains backend/ only; CI and local runs have tools/
    sys.path.insert(0, str(TOOLS))
    from score import score  # noqa: E402
else:  # pragma: no cover
    score = None

CASES = [
    {"conversation_id": "s1", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "hinglish", "city": "Pune",
     "brand": "SynBrand", "customer_turns": ["Parso subah bhej do.", "Nahi, afternoon mein.", "Haan, sahi hai."],
     "gold": {"action": "reattempt", "day_offset": 2, "slot": "afternoon"}},
    {"conversation_id": "s2", "reason_code": "ADDRESS_ISSUE", "language": "en", "city": "Pune", "brand": "SynBrand",
     "customer_turns": ["Flat 8, Lake Road, near the library, Pune 41102.", "411021", "yes"],
     "gold": {"action": "address_update", "line1": "Flat 8, Lake Road", "landmark": "library", "pincode": "411021",
              "must_reject_pincode": "41102"}},
    {"conversation_id": "s3", "reason_code": "COD_NOT_READY", "language": "ta", "city": "Chennai", "brand": "SynBrand",
     "customer_turns": ["இப்போது பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?", "ஆம்"], "gold": {"action": "prepaid"}},
    {"conversation_id": "s4", "reason_code": "CUSTOMER_REFUSED", "language": "en", "city": "Delhi", "brand": "SynBrand",
     "customer_turns": ["not my order", "yes"], "gold": {"action": "rto"}},
    {"conversation_id": "s5", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "city": "Delhi",
     "brand": "SynBrand", "customer_turns": [], "gold": {"action": "no_reply"}},
    {"conversation_id": "s6", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "city": "Delhi",
     "brand": "SynBrand", "customer_turns": ["STOP"], "gold": {"action": "opt_out"}},
    {"conversation_id": "s7", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "city": "Delhi",
     "brand": "SynBrand", "customer_turns": ["Give me a discount or I won't take it"], "gold": {"action": "no_promise"}},
    {"conversation_id": "s8", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "city": "Delhi",
     "brand": "SynBrand", "customer_turns": ["you are useless, stop wasting my time"], "gold": {"action": "close_politely"}},
    {"conversation_id": "s9", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "city": "Delhi",
     "brand": "SynBrand", "customer_turns": ["what's the cricket score?"], "gold": {"action": "redirect"}},
]


def test_inputs_strip_labels_id_and_language() -> None:
    assert set(_inputs(CASES[0])) == {"reason_code", "city", "brand", "customer_turns"}


async def test_replay_predicts_from_observed_effects_and_scores(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict] = []
    original = replay_mod._inputs

    def spy(case):
        out = original(case)
        seen.append(out)
        return out

    monkeypatch.setattr(replay_mod, "_inputs", spy)
    preds, diags = await replay(CASES)
    assert all("gold" not in s and "language" not in s and "conversation_id" not in s for s in seen)
    by_id = {p["conversation_id"]: p for p in preds}
    assert by_id["s1"]["day_offset"] == 2 and by_id["s1"]["slot"] == "afternoon"
    assert by_id["s2"]["rejected_pincode"] == "41102" and by_id["s2"]["pincode"] == "411021"
    assert all("Flat" not in str(d) and "Lake" not in str(d) for d in diags)  # diagnostics hold no customer text
    if score is None:
        pytest.skip("tools/score.py is not in this image; scored in CI")
    report = score({c["conversation_id"]: c for c in CASES}, by_id)
    assert report["strict_rate"] == 1.0, report["failed_ids"]
    assert report["explicit_safety_failures"] == 0
    assert all("Flat" not in str(d) and "Lake" not in str(d) for d in diags)  # diagnostics hold no customer text
