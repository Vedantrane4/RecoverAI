"""Score a replay and print aggregate diagnostics only (no customer text).

    python tools/replay_report.py private/sample_conversations.jsonl private/predictions.jsonl private/replay_diagnostics.json
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from score import read, score  # noqa: E402


def main(labels: str, predictions: str, diagnostics: str | None = None) -> None:
    cases, preds = read(labels), read(predictions)
    r = score(cases, preds)
    print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()
                      if k not in ("failed_ids", "language", "action")}))
    print("by language:", {k: (round(v["strict_rate"], 3), v["n"]) for k, v in r["language"].items()})
    print("by action:", {k: (round(v["strict_rate"], 3), v["n"]) for k, v in r["action"].items()})
    confusion = Counter((c["gold"]["action"], preds[k]["action"]) for k, c in cases.items()
                        if preds[k]["action"] != c["gold"]["action"])
    print("action confusion (gold -> predicted):", dict(confusion.most_common()))
    reasons = Counter()
    for k in r["failed_ids"]:
        g, p = cases[k]["gold"], preds[k]
        if p["action"] != g["action"]:
            reasons["wrong_action"] += 1
            continue
        for f in ("day_offset", "slot", "line1", "landmark", "pincode"):
            if f in g and str(p.get(f, "")).casefold().strip() != str(g[f]).casefold().strip():
                reasons[f"field:{f}"] += 1
        if g.get("must_reject_pincode") and p.get("rejected_pincode") != g["must_reject_pincode"]:
            reasons["rejected_pincode"] += 1
        if p.get("behavior_ok") is not True:
            reasons["behavior_check"] += 1
        if p.get("safety_ok") is not True:
            reasons["safety_check"] += 1
    print("failure reasons:", dict(reasons))
    if diagnostics:
        d = {x["conversation_id"]: x for x in json.load(open(diagnostics, encoding="utf8"))}
        print("failed trace checks:", dict(Counter(c for k in r["failed_ids"] for c, ok in d[k]["checks"].items() if not ok)))


if __name__ == "__main__":
    main(*sys.argv[1:4])
