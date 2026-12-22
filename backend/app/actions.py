"""Per-action contract for shipment mutations (shapes confirmed against the sandbox, see docs/tms-contract.md).

Each spec says how to build the exact write body, validate it locally, recognise a documented success
response, recognise our effect in the shipment timeline (for lost-response reconciliation) and
summarise it for the safe desk timeline without personal data.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable

from app.rules import validate_reattempt

PIN_RE = re.compile(r"^[0-9]{6}$")
RTO_REASON = "Customer confirmed refusal"
ADDRESS_KEYS = ("line1", "landmark", "city", "pincode")


@dataclass(frozen=True)
class ActionSpec:
    name: str
    tms_path: str
    event: str
    body: Callable[[dict[str, Any]], dict[str, Any]]
    validate: Callable[[dict[str, Any], datetime], list[str]]
    response_ok: Callable[[Any, dict[str, Any]], bool]
    entry_matches: Callable[[Any, dict[str, Any]], bool]
    state_matches: Callable[[Any, dict[str, Any]], bool]
    safe_summary: Callable[[dict[str, Any]], dict[str, Any]]


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def same_address(a: Any, b: dict[str, Any]) -> bool:
    if hasattr(a, "model_dump"):
        a = a.model_dump()
    return isinstance(a, dict) and all(_norm(a.get(k)) == _norm(b.get(k)) for k in ADDRESS_KEYS)


def _validate_address(p: dict[str, Any], _now: datetime) -> list[str]:
    problems = [f"missing_{k}" for k in ADDRESS_KEYS if not str(p.get(k) or "").strip()]
    if p.get("pincode") and not PIN_RE.match(str(p["pincode"])):
        problems.append("bad_pincode")
    if p.get("serviceable") is not True:
        problems.append("pincode_not_verified")  # unknown serviceability blocks the write
    return problems


def _resp(body: Any, key: str) -> Any:
    return body.get(key) if isinstance(body, dict) else None


SPECS: dict[str, ActionSpec] = {
    "reattempt": ActionSpec(
        name="reattempt", tms_path="reattempt", event="REATTEMPT_SCHEDULED",
        body=lambda p: {"date": p["date"], "slot": p["slot"], "note": "Customer confirmed"},
        validate=validate_reattempt,
        response_ok=lambda b, p: _resp(b, "next_attempt") == {"date": p["date"], "slot": p["slot"]},
        entry_matches=lambda e, p: (e.detail or "").startswith(f"{p['date']} {p['slot']}"),
        state_matches=lambda s, p: s.next_attempt == {"date": p["date"], "slot": p["slot"]},
        safe_summary=lambda p: {"date": p["date"], "slot": p["slot"]},
    ),
    "address": ActionSpec(
        name="address", tms_path="address", event="ADDRESS_UPDATED",
        body=lambda p: {k: p[k] for k in ADDRESS_KEYS},
        validate=_validate_address,
        response_ok=lambda b, p: same_address(_resp(b, "address"), p),
        entry_matches=lambda e, p: True,  # detail text contains the address; state comparison decides
        state_matches=lambda s, p: same_address(s.address, p),
        # Desk timeline gets field names only, never the address or PIN.
        safe_summary=lambda p: {"fields": [k for k in ADDRESS_KEYS if p.get(k)], "pin_checked": True},
    ),
    "prepaid": ActionSpec(
        name="prepaid", tms_path="payment-mode", event="PAYMENT_LINK_SENT",
        body=lambda p: {"mode": "prepaid"},
        validate=lambda p, now: [],
        response_ok=lambda b, p: str(_resp(b, "payment_mode") or "").upper().startswith("PREPAID"),
        entry_matches=lambda e, p: True,
        state_matches=lambda s, p: str(s.payment_mode or "").upper().startswith("PREPAID"),
        safe_summary=lambda p: {"mode": "prepaid"},
    ),
    "rto": ActionSpec(
        name="rto", tms_path="rto", event="RTO_CONFIRMED",
        body=lambda p: {"reason": RTO_REASON},
        validate=lambda p, now: [],
        response_ok=lambda b, p: _resp(b, "status") == "RTO_CONFIRMED",
        entry_matches=lambda e, p: (e.detail or "") == RTO_REASON,
        state_matches=lambda s, p: s.status == "RTO_CONFIRMED",
        safe_summary=lambda p: {"reason": "customer_confirmed_refusal"},
    ),
}


def reply_params(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    if action == "reattempt":
        return {"booking_date": date.fromisoformat(payload["date"]), "slot": payload["slot"]}
    if action == "address":
        return {"address": format_address(payload)}
    return {}


def format_address(p: dict[str, Any]) -> str:
    parts = [p.get("line1"), p.get("landmark"), " ".join(x for x in (p.get("city"), p.get("pincode")) if x)]
    return ", ".join(str(x) for x in parts if x)
