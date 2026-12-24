"""Model boundary. Local rules decide first; a model is consulted only when the rules return
"other", only on sanitised text, and only through an enumerated schema.

The model can never choose a URL, supply credentials, execute a tool or write to the TMS: its
output is a suggestion that the same deterministic policy code must accept. If redaction is
uncertain (digits, emails, address words, the customer's own name or AWB), the model is skipped.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.clock import to_ist
from app.llm.fake import IntentModel
from app.nlu import ADDRESS_WORDS, Interpretation, interpret


class ModelIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["reattempt", "confirm", "deny", "prepaid", "rto_request", "not_mine", "want_delivery",
                    "no_promise", "offtopic", "abuse", "stop", "unknown"]
    language: Literal["en", "hinglish", "hi", "ta"] | None = None
    day_offset: int | None = Field(default=None, ge=0, le=3)
    slot: Literal["morning", "afternoon", "evening"] | None = None
    correction: bool = False
    needs_clarification: bool = True


def _fallback(it: Interpretation) -> Interpretation:
    return replace(it, intent="offtopic", needs_clarification=False) if it.unrelated else it


def sanitise(text: str, protected_terms: list[str]) -> str | None:
    """Return text safe for an external model, or None if redaction cannot be trusted."""
    if re.search(r"\d", text) or "@" in text or re.search(ADDRESS_WORDS, text.lower()):
        return None
    safe = text
    for term in protected_terms:
        for token in {t for t in re.split(r"\s+", term or "") if len(t) >= 3}:
            safe = re.sub(re.escape(token), "<NAME>", safe, flags=re.I)
    return safe[:500]


async def classify(text: str, now: datetime, model: IntentModel | None, *,
                   protected_terms: list[str] | None = None, timeout: float = 5.0,
                   context: dict[str, Any] | None = None) -> tuple[Interpretation, bool]:
    """Return (interpretation, model_consulted)."""
    it = interpret(text, now)
    if it.intent != "other":
        return it, False
    if model is None:
        return _fallback(it), False
    safe = sanitise(text, protected_terms or [])
    if safe is None:
        return _fallback(it), False
    try:
        hint = dict(context or {}, weekday_today=to_ist(now).strftime("%A"))
        raw: Any = await asyncio.wait_for(model.classify(safe, hint), timeout)
        suggestion = ModelIntent.model_validate(raw)
    except (asyncio.TimeoutError, ValidationError, Exception):  # noqa: BLE001 - any failure falls back to rules
        return _fallback(it), True
    if suggestion.intent == "unknown" or suggestion.needs_clarification:
        return _fallback(it), True
    date = None
    if suggestion.day_offset is not None:
        date = (to_ist(now).date() + timedelta(days=suggestion.day_offset)).isoformat()
    intent = suggestion.intent
    if intent == "reattempt" and date is None and suggestion.slot is None:
        return _fallback(it), True  # an action without fields is not actionable
    return replace(it, intent=intent, date=date, day_offset=suggestion.day_offset, slot=suggestion.slot,
                   language=suggestion.language or it.language, needs_clarification=False), True
