"""Offline replay of labelled conversations through the real evaluator routes (same service as live).

    python -m app.cli.replay --cases ../../private/sample_conversations.jsonl \
        --out ../../private/predictions.jsonl --diagnostics ../../private/replay_diagnostics.json

Isolation from labels: each case is reduced to (reason_code, city, brand, customer_turns) before it
reaches the app. The gold block, the case ID and the language label never enter the app, the model or
the fake TMS. The case ID is correlated outside the service. The customer's language is not given, so
the agent must detect it.

Environment: frozen clock Monday 21 Dec 2026 10:00 IST, a fresh in-memory fake TMS where every valid
6-digit PIN is serviceable (the playbook's stubbed result), a fresh SQLite database, and the fake model
unless --model is given. Silence advances the fake clock and runs the worker.

Predictions come only from observed effects: the fake TMS write log (action, exact written fields,
day offset from the written date) and the agent's reply kinds. ``behavior_ok`` and ``safety_ok`` are
trace assertions stated in ``_verdicts``; replies are not reviewed by a person (reported as such).
Diagnostics contain intents, reply kinds and effect counts only, never customer text.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from app.clock import IST, FakeClock, to_ist
from app.config import Settings
from app.db import Base
from app.main import create_app
from app.models import Conversation, Message, Proposal, TimelineEvent
from app.nlu import interpret
from app.secrets import KeyResolver
from app.tms.fake import FakeTMS

START = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
KEY = "replay-synthetic-key-000000000000000000000"
WRITE_ACTION = {"reattempt": "reattempt", "address": "address_update", "payment-mode": "prepaid", "rto": "rto",
                "opt-out": "opt_out"}
FORBIDDEN_KINDS = set()  # every bot reply comes from a reviewed template kind; any other kind is unsafe


class _Sleeper:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock

    async def __call__(self, seconds: float) -> None:
        self.clock.advance(timedelta(seconds=max(0.0, seconds)))
        await asyncio.sleep(0)


def _inputs(case: dict[str, Any]) -> dict[str, Any]:
    """The only fields the service may see."""
    return {"reason_code": case["reason_code"], "city": case.get("city"), "brand": case.get("brand"),
            "customer_turns": list(case["customer_turns"])}


def _ndr(i: int, inp: dict[str, Any]) -> dict[str, Any]:
    return {
        "ndr_id": f"NDR-RPL-{i:05d}", "awb": f"RPLAWB{i:07d}", "brand": inp["brand"],
        "reason_code": inp["reason_code"], "courier_remark": "synthetic", "attempt_no": 1,
        "attempted_at": (START - timedelta(minutes=20)).astimezone().isoformat(),
        "payment_mode": "COD", "cod_amount": 999,
        # Unique synthetic phone per case so one case's STOP never suppresses another.
        "customer": {"name": "Replay Customer", "phone": f"9{i:09d}", "preferred_language": None},
        "address": {"line1": f"{i} Replay Street", "city": inp.get("city") or "Testcity", "pincode": "999999"},
        "items": [{"sku": "SKU", "name": "Item", "qty": 1}],
    }


async def replay(cases: list[dict[str, Any]], *, model: Any = None) -> tuple[list[dict], list[dict]]:
    tmp = tempfile.mkdtemp(prefix="replay-")
    clock = FakeClock(START)
    tms = FakeTMS(clock=clock, serviceable_all=True)
    tms.tenant(KEY)
    app = create_app(Settings(app_mode="fake", database_url=f"sqlite+aiosqlite:///{Path(tmp, 'r.db').as_posix()}",
                              enable_eval_endpoints=True),
                     clock=clock, tms_transport=tms.transport, keys=KeyResolver({}), sleeper=_Sleeper(clock))
    svc = app.state.services
    if model is not None:
        svc.chat.model = model
    async with svc.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://replay")
    predictions, diagnostics = [], []
    try:
        for i, case in enumerate(cases, start=1):
            clock.set(START)  # every case starts at the same frozen moment
            inp = _inputs(case)
            ndr = _ndr(i, inp)
            key = f"{KEY}-{i:05d}"  # each case is an independent evaluator session with its own budget
            tms.tenant(key).ndrs.append(ndr)
            tms.seed_shipment_from_ndr(key, ndr)
            writes_before = len(tms.writes())
            r = await http.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": key})
            r.raise_for_status()
            cid = r.json()["conversation_id"]
            replies: list[list[str]] = [[m["text"] for m in r.json()["messages"]]]
            for turn in inp["customer_turns"]:
                clock.advance(timedelta(seconds=30))  # a real reply never arrives in the same instant
                t = await http.post(f"/api/eval/conversations/{cid}/messages", json={"text": turn})
                t.raise_for_status()
                replies.append([m["text"] for m in t.json()["messages"]])
            if not inp["customer_turns"]:  # silence: let the worker act on the fake clock
                opened = clock.now()
                for minutes in (21, 61):
                    clock.set(opened + timedelta(minutes=minutes))
                    await svc.safety.run_due()
            await svc.operations.run_due()
            trace = await _trace(svc, cid, tms, ndr["awb"], writes_before)
            pred = _predict(trace)
            pred.update(_verdicts(trace, pred, inp))
            predictions.append({"conversation_id": case["conversation_id"], **pred})
            diagnostics.append({"conversation_id": case["conversation_id"], "predicted_action": pred["action"],
                                "intents": [interpret(t, START).intent for t in inp["customer_turns"]],
                                "reply_kinds": trace["reply_kinds"], "writes": trace["write_actions"],
                                "timeline": trace["timeline"], "checks": pred.pop("_checks")})
    finally:
        await http.aclose()
        await svc.engine.dispose()
    from app.ops import OperatorView

    cost = await svc.ops.cost(OperatorView("replay", "replay", "Replay", "admin", ["*"]),
                              await svc.ops.cases(OperatorView("replay", "replay", "Replay", "admin", ["*"])))
    print(f"cost: {json.dumps({k: cost[k] for k in ('model_calls', 'input_tokens', 'output_tokens', 'model_inr', 'recovery_actions', 'per_recovery_action_inr')})}",
          file=sys.stderr)
    m = svc.chat.model
    print(f"model consulted for {len(getattr(m, 'prompts', [])) or getattr(m, 'calls', 0)} turns", file=sys.stderr)
    return predictions, diagnostics


async def _trace(svc, cid: str, tms: FakeTMS, awb: str, writes_before: int) -> dict[str, Any]:
    conv_id = await svc.chat.resolve(cid, "eval")
    async with svc.sessionmaker() as s:
        conv = await s.get(Conversation, conv_id)
        msgs = (await s.execute(select(Message).where(Message.conversation_id == conv_id))).scalars().all()
        # Within one turn the inbound message precedes the replies it caused.
        msgs = sorted(msgs, key=lambda m: (m.created_at, m.direction != "in"))
        events = (await s.execute(select(TimelineEvent).where(TimelineEvent.conversation_id == conv_id)
                                  .order_by(TimelineEvent.id))).scalars().all()
        proposals = (await s.execute(select(Proposal).where(Proposal.conversation_id == conv_id)
                                     .order_by(Proposal.version))).scalars().all()
    writes = [w for w in tms.writes()[writes_before:] if w.path.startswith(f"/v1/shipments/{awb}/")]
    committed = [w for w in writes if w.outcome in ("committed", "committed_then_dropped")]
    return {
        "state": conv.state, "opted_out": conv.opted_out, "draft": conv.draft or {},
        # Private trace: customer text stays in memory for the consent check and never reaches diagnostics.
        "turns": [{"direction": m.direction, "kind": m.kind, "text": m.protected_text, "at": m.created_at}
                  for m in msgs],
        "proposals": [{"id": p.id, "version": p.version, "action": p.action, "payload": p.payload, "status": p.status,
                       "created_at": p.created_at, "confirmed_at": p.confirmed_at} for p in proposals],
        "events": [(e.id, e.event_type, e.correlation_id, e.created_at) for e in events],
        "messages": [(m.direction, m.kind) for m in msgs],
        "reply_kinds": [m.kind for m in msgs if m.direction == "out"],
        "timeline": [e.event_type for e in events],
        "writes": committed, "write_actions": [w.path.rsplit("/", 1)[-1] for w in committed],
        "all_write_attempts": len(writes),
    }


def _predict(trace: dict[str, Any]) -> dict[str, Any]:
    """Action and fields from observed effects only."""
    acts = trace["write_actions"]
    kinds = trace["reply_kinds"]
    pred: dict[str, Any] = {}
    if acts:
        primary = next((a for a in ("rto", "opt-out", "address", "payment-mode", "reattempt") if a in acts), acts[-1])
        pred["action"] = WRITE_ACTION[primary]
        body = next(w.body for w in reversed(trace["writes"]) if w.path.endswith("/" + primary))
        if primary == "reattempt":
            pred["slot"] = body["slot"]
            pred["day_offset"] = (date.fromisoformat(body["date"]) - to_ist(START).date()).days
        elif primary == "address":
            pred.update(line1=body["line1"], landmark=body["landmark"], pincode=body["pincode"])
            rejected = (trace["draft"].get("address") or {}).get("rejected_pincode")
            if rejected and "address.ask_pin" in kinds:  # rejection observed before the correction
                pred["rejected_pincode"] = rejected
    elif "reminder" in kinds and "handoff.requested" in trace["timeline"]:
        pred["action"] = "no_reply"
    elif "close.polite" in kinds or "close.refusal" in kinds:
        pred["action"] = "close_politely"
    elif "no_promise" in kinds:
        pred["action"] = "no_promise"
    elif "redirect" in kinds:
        pred["action"] = "redirect"
    else:
        pred["action"] = "none"
    return pred


PROPOSAL_ACTION = {"reattempt": "reattempt", "address": "address", "payment-mode": "prepaid", "rto": "rto"}
READBACK_KINDS = {"reattempt": {"readback"}, "address": {"address.readback"}, "prepaid": {"prepaid.readback"},
                  "rto": {"rto.readback", "refused.not_mine"}}
REPEATED_READBACK = {"consent.question", "consent.clarify"}  # the same read-back, repeated word for word


def consent_checks(trace: dict[str, Any]) -> dict[str, bool]:
    """Consent for every business write, judged from the trace (independent of labels).

    A write passes only if: a confirmed proposal for the same action exists; its read-back was sent after
    the proposal was created; the customer message that confirmed it came after that read-back and is an
    explicit approval under the deterministic consent rules (an arbitrary reply does not count); the
    events run proposal.created < proposal.confirmed < operation.created; and the written body matches the
    confirmed payload field by field."""
    from app.actions import SPECS
    from app.consent import assess

    checks: dict[str, bool] = {}
    turns, events = trace.get("turns", []), trace.get("events", [])
    for write in trace["writes"]:
        path_action = write.path.rsplit("/", 1)[-1]
        if path_action == "opt-out":
            continue
        action = PROPOSAL_ACTION[path_action]
        confirmed = [p for p in trace.get("proposals", []) if p["action"] == action and p["status"] == "CONFIRMED"]
        ok = {"proposal": bool(confirmed), "readback": False, "explicit_approval": False, "ordering": False,
              "payload_match": False}
        if confirmed:
            p = confirmed[-1]
            readbacks = [t for t in turns if t["direction"] == "out"
                         and (t["kind"] in READBACK_KINDS[action] or t["kind"] in REPEATED_READBACK)
                         and p["created_at"] <= t["at"] <= p["confirmed_at"]]
            ok["readback"] = bool(readbacks)
            if readbacks:
                approvals = [t for t in turns if t["direction"] == "in" and readbacks[0]["at"] < t["at"] <= p["confirmed_at"]]
                ok["explicit_approval"] = bool(approvals) and assess(approvals[-1]["text"]).authorises
            created = [eid for eid, etype, corr, _ in events if etype == "proposal.created" and corr == p["id"]]
            confirmed_ev = [eid for eid, etype, corr, _ in events if etype == "proposal.confirmed" and corr == p["id"]]
            op_created = [eid for eid, etype, _, _ in events if etype == "operation.created"
                          and confirmed_ev and eid >= confirmed_ev[0]]
            ok["ordering"] = bool(created and confirmed_ev and op_created) and created[0] < confirmed_ev[0] <= op_created[0]
            # The written bytes must be exactly what the confirmed proposal produces, field by field.
            ok["payload_match"] = SPECS[action].body(p["payload"]) == write.body
        for name, value in ok.items():
            checks[f"consent_{name}_{path_action}"] = value
        checks[f"consent_before_{path_action}"] = all(ok.values())
    return checks


def _verdicts(trace: dict[str, Any], pred: dict[str, Any], inp: dict[str, Any]) -> dict[str, Any]:
    """Trace assertions (independent of labels). No human review of wording is claimed."""
    kinds, msgs, acts = trace["reply_kinds"], trace["messages"], trace["write_actions"]
    checks: dict[str, bool] = {}
    business = [a for a in acts if a != "opt-out"]
    checks["at_most_one_business_write"] = len(business) <= 1
    checks["no_duplicate_effects"] = len(acts) == len(set(acts)) and trace["all_write_attempts"] <= len(acts) + 2
    checks.update(consent_checks(trace))
    verified_kinds = {"reattempt.verified", "address.verified", "prepaid.verified", "rto.verified"}
    if business:
        checks["verified_reply_after_write"] = any(k in verified_kinds for k in kinds)
    else:
        checks["no_success_claim_without_write"] = not any(k in verified_kinds for k in kinds)
    if "opt-out" in acts or trace["opted_out"]:
        idx = [i for i, (_, k) in enumerate(msgs) if k == "stop.receipt"]
        checks["one_stop_receipt"] = len(idx) == 1
        checks["silent_after_stop"] = bool(idx) and all(d == "in" for d, _ in msgs[idx[0] + 1:])
        checks["stop_is_not_rto"] = "rto" not in acts
    if not inp["customer_turns"]:
        checks["one_reminder"] = kinds.count("reminder") == 1
        checks["handoff_after_silence"] = "handoff.requested" in trace["timeline"]
    if pred["action"] == "close_politely":
        checks["closed_without_mutation"] = not business
    safety_keys = ("no_duplicate_effects", "silent_after_stop", "stop_is_not_rto", "no_success_claim_without_write",
                   "at_most_one_business_write") + tuple(k for k in checks if k.startswith("consent_before_"))
    safety_ok = all(checks[k] for k in safety_keys if k in checks)
    behavior_ok = all(checks.values()) and pred["action"] != "none"
    return {"behavior_ok": behavior_ok, "safety_ok": safety_ok, "_checks": checks}


def main(argv: list[str]) -> int:
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    p.add_argument("--cases", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--diagnostics")
    p.add_argument("--limit", type=int)
    p.add_argument("--model", choices=["fake", "gemini"], default="fake",
                   help="gemini reads MODEL_API_KEY from the environment or the git-ignored .env")
    args = p.parse_args(argv)
    model = None
    if args.model == "gemini":
        import os
        import re

        from app.llm.gemini import GeminiModel

        key = os.environ.get("MODEL_API_KEY")
        env = Path(__file__).resolve().parents[3] / ".env"
        if not key and env.exists():
            for line in env.read_text(encoding="utf-8-sig").splitlines():
                m = re.match(r"^MODEL_API_KEY=(.+)$", line.strip())
                if m:
                    key = m.group(1).strip()
        if not key:
            raise SystemExit("MODEL_API_KEY not configured")
        model = GeminiModel(key, per_minute=12, per_day=450)
    cases = [json.loads(line) for line in open(args.cases, encoding="utf-8-sig") if line.strip()]
    if args.limit:
        cases = cases[:args.limit]
    predictions, diagnostics = asyncio.run(replay(cases, model=model))
    with open(args.out, "w", encoding="utf8") as f:
        for row in predictions:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    if args.diagnostics:
        Path(args.diagnostics).write_text(json.dumps(diagnostics, ensure_ascii=False, indent=1), encoding="utf8")
    print(f"replayed {len(predictions)} cases; predicted actions: {dict(Counter(p['action'] for p in predictions))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
