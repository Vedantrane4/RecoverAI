"""Deterministic business rules. Dates are evaluated in Asia/Kolkata from server time.

Same-day cut-off for slots is an open question for operations (discovery note). Until it is
agreed, today is allowed, matching the sandbox, which accepts today..today+3 except Sunday.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from app.clock import to_ist

SLOTS = ("morning", "afternoon", "evening")
HORIZON_DAYS = 3
SUPPORTED_ACTIONS = frozenset({"reattempt", "address", "prepaid", "rto"})  # opt-out arrives in P5
DEFAULT_ALLOWED_ACTIONS = frozenset({"reattempt", "address", "prepaid", "rto", "opt_out"})


def eligible_dates(now: datetime) -> list[date]:
    today = to_ist(now).date()
    days = (today + timedelta(days=d) for d in range(HORIZON_DAYS + 1))
    return [d for d in days if d.weekday() != 6]


def validate_reattempt(payload: dict[str, Any], now: datetime) -> list[str]:
    """Return violation codes; empty means valid."""
    problems: list[str] = []
    if payload.get("slot") not in SLOTS:
        problems.append("bad_slot")
    try:
        wanted = date.fromisoformat(str(payload.get("date")))
    except ValueError:
        return problems + ["bad_date"]
    today = to_ist(now).date()
    if wanted < today:
        problems.append("date_in_past")
    elif wanted > today + timedelta(days=HORIZON_DAYS):
        problems.append("beyond_horizon")
    if wanted.weekday() == 6:
        problems.append("sunday")
    return problems
