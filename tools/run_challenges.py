"""Run every challenge row's tests and write docs/challenges.md with the actual results.

    python tools/run_challenges.py            # uses backend/.venv
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PY = BACKEND / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def main() -> int:
    rows = list(csv.DictReader(open(ROOT / "tests" / "challenges.csv", encoding="utf-8-sig")))
    mapping = json.loads((ROOT / "tools" / "challenge_map.json").read_text(encoding="utf8"))
    nodes = sorted({n for ns in mapping.values() for n in ns} | {"tests/test_challenges.py"})
    junit = BACKEND / ".challenges.xml"
    proc = subprocess.run([str(PY if PY.exists() else sys.executable), "-m", "pytest", "-q", "-p", "no:warnings",
                           f"--junitxml={junit}", *nodes], cwd=BACKEND, capture_output=True, text=True)
    outcome: dict[str, str] = {}
    for case in ET.parse(junit).getroot().iter("testcase"):
        name = case.get("classname", "").replace(".", "/") + ".py::" + case.get("name", "").split("[")[0]
        status = "fail" if case.find("failure") is not None or case.find("error") is not None else \
            "skip" if case.find("skipped") is not None else "pass"
        if outcome.get(name) != "fail":
            outcome[name] = status if outcome.get(name) in (None, "pass") or status == "fail" else outcome[name]
    junit.unlink(missing_ok=True)
    lines = [
        "# Challenge suite results (`tests/challenges.csv`)", "",
        f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by `python tools/run_challenges.py`. "
        "Fake TMS, fake clock, in-process app (SQLite); the same tests also run on PostgreSQL in CI.", "",
        "| ID | Trigger | Required observation | Result | Tests |", "|---|---|---|---|---|",
    ]
    failed = 0
    for r in rows:
        tests = mapping[r["ID"]]
        results = [outcome.get(t, "missing") for t in tests]
        verdict = "PASS" if all(x == "pass" for x in results) else "FAIL"
        failed += verdict == "FAIL"
        cell = "<br>".join(f"`{t.split('::')[1]}` ({x})" for t, x in zip(tests, results))
        lines.append(f"| {r['ID']} | {r['Trigger']} | {r['Required observation']} | **{verdict}** | {cell} |")
    lines += ["", f"**{len(rows) - failed} of {len(rows)} rows pass.** Safety, consent and duplicate-booking rows "
              "(01, 02, 03, 07, 10, 19, 22, 27, 28, 29, 32) require zero violations; each test asserts the TMS "
              "write log directly.", ""]
    (ROOT / "docs" / "challenges.md").write_text("\n".join(lines), encoding="utf8")
    print(proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else proc.stderr[-500:])
    print(f"{len(rows) - failed}/{len(rows)} challenge rows pass -> docs/challenges.md")
    return 0 if failed == 0 and proc.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
