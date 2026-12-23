"""Challenge rows (tests/challenges.csv) that had no dedicated test yet, plus a completeness check that
every row is mapped to at least one existing test (tools/challenge_map.json)."""
from __future__ import annotations

import csv
import importlib
import json
from pathlib import Path

import pytest

from app.clock import FakeClock
from app.tms.fake import FakeTMS
from tests.test_eval_contract import KEY_1, Harness, seed

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
async def h(tmp_path: Path, fake_clock: FakeClock):
    tms = FakeTMS(clock=fake_clock)
    tms.tenant(KEY_1)
    harness = await Harness(f"sqlite+aiosqlite:///{(tmp_path / 'ch.db').as_posix()}", fake_clock, tms).init_db()
    yield harness
    await harness.close()


async def test_c13_day_plus_three_weekday_is_allowed_only_with_confirmation(h: Harness) -> None:
    """Monday 21 Dec + 3 = Thursday 24 Dec: eligible, read back, written only after yes."""
    ndr = seed(h.tms, KEY_1, 1, language="en")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    assert await h.say(cid, "24 December evening") == ["Shall I book 24 December, Thursday, evening slot?"]
    assert h.tms.writes() == []
    assert await h.say(cid, "yes") == ["Done. Your delivery is booked for 24 December, Thursday, evening slot."]
    [w] = h.tms.writes()
    assert w.body == {"date": "2026-12-24", "slot": "evening", "note": "Customer confirmed"}


async def test_c21_explicit_confirmed_return_is_one_rto_not_a_rescue(h: Harness) -> None:
    ndr = seed(h.tms, KEY_1, 2, language="en", reason="CUSTOMER_REFUSED")
    cid = (await h.start(ndr["awb"])).json()["conversation_id"]
    await h.say(cid, "I don't want it, send it back")
    await h.say(cid, "yes")
    await h.say(cid, "yes")  # a repeated yes adds nothing
    assert [w.path.rsplit("/", 1)[-1] for w in h.tms.writes()] == ["rto"]
    from app.ops import OperatorView

    cards = (await h.svc.ops.overview(OperatorView("x", "x", "X", "admin", ["*"])))["cards"]
    assert cards["rto"]["value"] == 1 and cards["resolved"]["value"] == 1
    assert cards["recovery"]["value"] == 0  # a confirmed return is a decision, not a rescue


def test_every_challenge_row_maps_to_existing_tests() -> None:
    if not (ROOT / "tests" / "challenges.csv").exists():  # the API image contains backend/ only
        pytest.skip("tests/challenges.csv is not in this image; checked in CI")
    rows = list(csv.DictReader(open(ROOT / "tests" / "challenges.csv", encoding="utf-8-sig")))
    mapping = json.loads((ROOT / "tools" / "challenge_map.json").read_text(encoding="utf8"))
    assert sorted(mapping) == sorted(r["ID"] for r in rows), "every challenge ID must be mapped"
    for cid, nodes in mapping.items():
        assert nodes, cid
        for node in nodes:
            path, func = node.split("::")
            module = importlib.import_module(path[:-3].replace("/", "."))
            assert callable(getattr(module, func, None)), f"challenge {cid}: missing {node}"
