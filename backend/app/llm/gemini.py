"""Gemini intent classifier (Google AI Studio API). Used only by app.intent on sanitised text.

* Fixed host; the key goes in the ``x-goog-api-key`` header (never in the URL), and is never logged.
* JSON-schema constrained output with enumerated fields. app.intent validates it again (extra=forbid).
* Free-tier friendly: at most ``per_minute`` calls a minute and ``per_day`` a day in this process; over the
  limit, a 429 or any error raises, and the caller falls back to the local rules.
* Google may use free-tier prompts to improve its products. Only redacted text is ever sent (no names,
  digits, addresses, AWBs or keys: see app.intent.sanitise).
"""
from __future__ import annotations

import json
import logging
import time
from collections import deque
from typing import Any

import httpx

logger = logging.getLogger("recoverai.llm")
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

INTENTS = ["reattempt", "confirm", "deny", "prepaid", "rto_request", "not_mine", "want_delivery", "no_promise",
           "offtopic", "abuse", "stop", "unknown"]
SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "intent": {"type": "STRING", "enum": INTENTS},
        "language": {"type": "STRING", "enum": ["en", "hinglish", "hi", "ta"], "nullable": True},
        "day_offset": {"type": "INTEGER", "nullable": True},
        "slot": {"type": "STRING", "enum": ["morning", "afternoon", "evening"], "nullable": True},
        "correction": {"type": "BOOLEAN"},
        "needs_clarification": {"type": "BOOLEAN"},
    },
    "required": ["intent", "needs_clarification"],
}
INSTRUCTION = (
    "You classify one customer chat message about a failed parcel delivery in India. The message may be English, "
    "Hinglish (Hindi in Latin letters), Hindi or Tamil. Personal details are already replaced with <NAME>. "
    "Return only the JSON fields. Intents: reattempt = wants delivery on a specific day and/or time (day_offset is "
    "days from today, 0 to 3; slot is morning, afternoon or evening); confirm = agrees/yes; deny = disagrees/no; "
    "prepaid = wants to pay online instead of cash; rto_request = wants the order returned or cancelled; not_mine = "
    "says they did not order it or is unsure who did; want_delivery = still wants the order but gives no day; "
    "no_promise = asks for a refund, discount, free delivery, cashback or compensation; offtopic = unrelated to the "
    "delivery; abuse = insults or hostile language; stop = asks to stop messages or contact; unknown = none of these "
    "or unclear. Set needs_clarification true whenever you are not confident. Never invent a day or slot."
)


class ModelUnavailable(Exception):
    pass


class GeminiModel:
    def __init__(self, api_key: str, *, model: str = "gemini-3.5-flash-lite", per_minute: int = 12, per_day: int = 450,
                 timeout: float = 5.0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not api_key:
            raise ValueError("Gemini API key required")
        self._key = api_key
        self.model = model
        self.per_minute, self.per_day = per_minute, per_day
        self._recent: deque[float] = deque()
        self._day_start, self._day_count = time.monotonic(), 0
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(timeout), transport=transport, follow_redirects=False)
        self.calls = 0
        self.last_usage: dict[str, int] | None = None

    def _take_budget(self) -> None:
        now = time.monotonic()
        if now - self._day_start >= 86400:
            self._day_start, self._day_count = now, 0
        while self._recent and now - self._recent[0] >= 60:
            self._recent.popleft()
        if len(self._recent) >= self.per_minute or self._day_count >= self.per_day:
            raise ModelUnavailable("local model budget exhausted")
        self._recent.append(now)
        self._day_count += 1

    async def classify(self, sanitised_text: str, context: dict[str, Any]) -> dict[str, Any]:
        self._take_budget()
        hint = {k: v for k, v in context.items() if k in ("failure_reason", "pending_question", "weekday_today")}
        body = {
            "systemInstruction": {"parts": [{"text": INSTRUCTION}]},
            "contents": [{"role": "user", "parts": [{"text": json.dumps({"context": hint, "message": sanitised_text},
                                                                        ensure_ascii=False)}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": SCHEMA,
                                 "temperature": 0, "maxOutputTokens": 128},
        }
        self.calls += 1
        try:
            r = await self._http.post(URL.format(model=self.model), json=body,
                                      headers={"x-goog-api-key": self._key, "Content-Type": "application/json"})
        except httpx.HTTPError as exc:
            logger.warning("model call failed: %s", type(exc).__name__)
            raise ModelUnavailable(type(exc).__name__) from None
        if r.status_code != 200:
            logger.warning("model call returned HTTP %d", r.status_code)
            raise ModelUnavailable(f"http_{r.status_code}")
        try:
            data = r.json()
            usage = data.get("usageMetadata") or {}
            self.last_usage = {"input_tokens": int(usage.get("promptTokenCount") or 0),
                               "output_tokens": int(usage.get("candidatesTokenCount") or 0)}
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            out = json.loads(text)
        except (KeyError, IndexError, ValueError, TypeError):
            raise ModelUnavailable("unparseable model response") from None
        if not isinstance(out, dict):
            raise ModelUnavailable("model response is not an object")
        return {k: out[k] for k in ("intent", "language", "day_offset", "slot", "correction", "needs_clarification")
                if k in out}

    async def aclose(self) -> None:
        await self._http.aclose()
