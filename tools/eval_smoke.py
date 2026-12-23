"""Live evaluator smoke test from outside the app: drive the public evaluator routes, then
check the TMS directly. Standard library only.

    python tools/eval_smoke.py --api http://127.0.0.1:8080 --key-env TMS_KEY_EVAL \
        [--reason CUSTOMER_NOT_REACHABLE] [--turn "Parso subah bhej do." --turn ...] [--web-link-cmd]

The key is read from the environment or the git-ignored .env and is never printed. AWBs are
printed masked. Exit 0 only if the final remote state matches the last read-back.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

TMS = "https://d2fx6o52qv8n2b.cloudfront.net"  # task-statement sandbox only
DEFAULT_TURNS = ["Parso subah bhej do.", "Nahi, afternoon mein.", "Haan, sahi hai."]


def _key(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    env = Path(__file__).resolve().parents[1] / ".env"
    for line in env.read_text(encoding="utf8").splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip()
    sys.exit(f"{name} not found")


def _call(method: str, url: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    """One request; direct TMS GETs are retried on 5xx/429 (the sandbox is documented as flaky)."""
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(5):
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            status, payload = e.code, json.loads(e.read() or b"{}")
        if not (method == "GET" and url.startswith(TMS) and (status >= 500 or status == 429)):
            return status, payload
        time.sleep(2 * (attempt + 1))
    return status, payload


def main() -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a code page without Hindi/Tamil
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    p.add_argument("--api", default="http://127.0.0.1:8080")
    p.add_argument("--key-env", default="TMS_KEY_EVAL")
    p.add_argument("--reason", default="CUSTOMER_NOT_REACHABLE")
    p.add_argument("--skip", type=int, default=0, help="skip N matching NDRs (use a fresh AWB per run)")
    p.add_argument("--turn", action="append")
    p.add_argument("--web", action="store_true",
                   help="after starting, drive the turns through a customer chat link instead of the eval route")
    args = p.parse_args()
    key = _key(args.key_env)
    auth = {"Authorization": f"Bearer {key}"}

    candidates: list[dict] = []
    page_no, status = 1, 200
    while page_no and len(candidates) <= args.skip:  # read further pages only when --skip needs them
        status, page = _call("GET", f"{TMS}/v1/ndr?status=open&page={page_no}&per_page=50", headers=auth)
        if status != 200:
            break
        candidates += [r for r in page.get("data", []) if r.get("reason_code") == args.reason]
        page_no = page.get("next_page")
    if len(candidates) <= args.skip:
        sys.exit(f"could not find {args.skip + 1} open {args.reason} NDRs (HTTP {status}); use a smaller --skip")
    awb = candidates[args.skip]["awb"]
    _, before = _call("GET", f"{TMS}/v1/shipments/{awb}", headers=auth)
    print(f"AWB …{awb[-4:]}  before: status={before.get('status')} next_attempt={before.get('next_attempt')} "
          f"timeline={len(before.get('timeline', []))}")

    status, start = _call("POST", f"{args.api}/api/eval/conversations", {"awb": awb, "tms_api_key": key})
    print(f"POST /api/eval/conversations -> {status} keys={sorted(start)}")
    if status != 200:
        print(json.dumps(start))
        return 1
    assert set(start) == {"conversation_id", "messages"} and all(set(m) == {"text"} for m in start["messages"])
    cid = start["conversation_id"]
    print(f"  bot: {start['messages'][0]['text']}")
    target = f"{args.api}/api/eval/conversations/{cid}/messages"
    if args.web:
        link = subprocess.run(["docker", "compose", "exec", "-T", "api", "python", "-m", "app.cli.chat", "link",
                               "--eval-session", cid], capture_output=True, text=True, check=True).stdout.strip()
        token = link.rsplit("/", 1)[-1]
        with urllib.request.urlopen(f"{args.api}/c/{token}", timeout=30) as r:
            html = r.read().decode()
        print(f"customer link issued (token length {len(token)}); GET /c/<token> -> {r.status}, "
              f"SPA served: {'id=\"root\"' in html}")
        print(f"OPEN IN BROWSER: {args.api}/c/{token}")
        status, view = _call("GET", f"{args.api}/api/chat/{token}")
        raw = json.dumps(view, ensure_ascii=False)
        print(f"GET /api/chat/<token> -> {status}: brand={view.get('brand')} awb={view.get('awb')} "
              f"messages={len(view.get('messages', []))} contains key={key in raw} contains full AWB={awb in raw}")
        target = f"{args.api}/api/chat/{token}/messages"
    for i, turn in enumerate(args.turn or DEFAULT_TURNS):
        body = {"text": turn, "client_message_id": f"smoke{i}"} if args.web else {"text": turn}
        status, reply = _call("POST", target, body)
        assert status == 200 and "messages" in reply, (status, reply)
        print(f"  customer: {turn}")
        for m in reply["messages"]:
            print(f"  bot: {m['text']}")

    _, after = _call("GET", f"{TMS}/v1/shipments/{awb}", headers=auth)
    new = after.get("timeline", [])[len(before.get("timeline", [])):]
    print(f"after (read directly from the TMS): status={after.get('status')} next_attempt={after.get('next_attempt')} "
          f"new timeline events={[e.get('event') for e in new]}")
    addr = after.get("address") or {}
    print(f"remote address fields={sorted(addr)} payment_mode={after.get('payment_mode')} "
          f"payment_link={'present' if after.get('payment_link') else 'none'} opted_out={after.get('opted_out')}")
    print(f"conversation_id length {len(cid)} (opaque; not printed)")
    return 0 if len(new) == 1 else 2  # exactly one remote effect for the conversation


if __name__ == "__main__":
    raise SystemExit(main())
