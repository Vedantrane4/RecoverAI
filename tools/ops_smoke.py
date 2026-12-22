"""Live P6 gate from outside the app, standard library only (two independent cookie jars = two browsers).

    python tools/ops_smoke.py --api http://127.0.0.1:8080 --key-env TMS_KEY_EVAL --skip 12

1. A customer conversation starts via the evaluator route (fresh sandbox AWB) and replies once.
2. Browser 1 (fatima) opens the "contacted" KPI, finds that shipment in the underlying records, takes over.
3. The customer writes again: the bot must not answer. Browser 1 sends a human reply.
4. Browser 2 (karan) loads the conversation and the SSE stream (from an earlier Last-Event-ID) and must
   see takeover, customer message and operator message, with no bot message after the takeover.
Passwords come from OPERATOR_DEMO_PASSWORD in .env and are never printed.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import sys
import urllib.request

sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from eval_smoke import TMS, _call, _key  # noqa: E402

H = {"Content-Type": "application/json", "X-Requested-With": "recoverai"}


class Browser:
    def __init__(self, api: str) -> None:
        self.api = api
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def req(self, method: str, path: str, body: dict | None = None, headers: dict | None = None,
            raw: bool = False, timeout: float = 60):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.api + path, data=data, method=method, headers={**H, **(headers or {})})
        try:
            resp = self.opener.open(r, timeout=timeout)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
        if raw:
            return resp.status, resp
        return resp.status, json.loads(resp.read() or b"{}")


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    p.add_argument("--api", default="http://127.0.0.1:8080")
    p.add_argument("--key-env", default="TMS_KEY_EVAL")
    p.add_argument("--skip", type=int, default=12)
    args = p.parse_args()
    key, password = _key(args.key_env), _key("OPERATOR_DEMO_PASSWORD")

    _, page = _call("GET", f"{TMS}/v1/ndr?status=open&page=1&per_page=50", headers={"Authorization": f"Bearer {key}"})
    awb = [r for r in page["data"] if r["reason_code"] == "CUSTOMER_NOT_REACHABLE"][args.skip]["awb"]
    _, start = _call("POST", f"{args.api}/api/eval/conversations", {"awb": awb, "tms_api_key": key})
    cid = start["conversation_id"]
    _call("POST", f"{args.api}/api/eval/conversations/{cid}/messages", {"text": "hmm, let me think"})
    print(f"customer conversation started for AWB …{awb[-4:]}")

    one, two = Browser(args.api), Browser(args.api)
    assert one.req("POST", "/api/ops/login", {"username": "fatima", "password": password})[0] == 200
    assert two.req("POST", "/api/ops/login", {"username": "karan", "password": password})[0] == 200
    _, before = two.req("GET", "/api/ops/events?after=0")
    mark = max((e["id"] for e in before["events"]), default=0)

    _, ov = one.req("GET", "/api/ops/overview")
    card = ov["cards"]["contacted"]
    print(f"KPI contacted = {card['value']} of {ov['cards']['eligible']['value']} eligible")
    _, q = one.req("GET", f"/api/ops/queue?kpi=contacted&awb={awb[-6:]}")
    assert q["total"] == 1, q
    conv = q["items"][0]["conversation_id"]
    print(f"opened from KPI: {q['items'][0]['brand']} {q['items'][0]['awb']} next action: {q['items'][0]['next_action']}")
    status, take = one.req("POST", f"/api/ops/conversations/{conv}/takeover")
    print(f"browser 1 takeover -> {status} {take}")
    status, lost = two.req("POST", f"/api/ops/conversations/{conv}/takeover")
    print(f"browser 2 takeover -> {status} owner={lost.get('error', {}).get('owner')}")
    _, bot = _call("POST", f"{args.api}/api/eval/conversations/{cid}/messages", {"text": "tomorrow morning please"})
    print(f"customer writes while a person owns it -> bot replies: {bot['messages']}")
    status, _ = one.req("POST", f"/api/ops/conversations/{conv}/messages", {"text": "Hi, this is Fatima from the desk. I'll call you."})
    print(f"browser 1 human reply -> {status}")

    _, seen = two.req("GET", f"/api/ops/conversations/{conv}")
    types = [e["event_type"] for e in seen["timeline"]]
    take_idx = types.index("operator.takeover")
    outs = [m["sender"] for m in seen["messages"] if m["direction"] == "out"]
    print(f"browser 2 timeline: {types}")
    print(f"browser 2 outbound senders: {outs}")
    status, resp = two.req("GET", "/api/ops/stream", headers={"Last-Event-ID": str(mark), "Accept": "text/event-stream"},
                           raw=True, timeout=5)
    streamed = []
    try:
        for line in resp:
            line = line.decode().strip()
            if line.startswith("data: "):
                e = json.loads(line[6:])
                if e["conversation_id"] == conv:
                    streamed.append(e["event_type"])
                if "operator.message" in streamed:
                    break
    except TimeoutError:
        pass
    print(f"browser 2 SSE (resumed from Last-Event-ID {mark}): {streamed}")
    ok = (take.get("owner") == "operator:fatima" and status == 200 and lost.get("error", {}).get("owner") == "operator:fatima"
          and bot["messages"] == [] and outs[-1] == "operator:fatima" and outs.count("operator:fatima") == 1
          and "bot" not in outs[outs.index("operator:fatima"):] and take_idx < types.index("operator.message")
          and {"operator.takeover", "operator.message"} <= set(streamed))
    print("GATE", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
