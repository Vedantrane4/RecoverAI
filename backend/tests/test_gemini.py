"""Gemini adapter, tested with a mock transport (CI never calls Google)."""
from __future__ import annotations

import json
import logging
from datetime import datetime

import httpx
import pytest

from app.clock import IST
from app.intent import classify
from app.llm.gemini import GeminiModel, ModelUnavailable

KEY = "AIza-test-key-000000000000000000000000000000000000"
MON = datetime(2026, 12, 21, 10, 0, tzinfo=IST)


def model_returning(payload, status: int = 200, seen: list | None = None) -> GeminiModel:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": {"status": "RESOURCE_EXHAUSTED"}})
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})
    return GeminiModel(KEY, transport=httpx.MockTransport(handler))


async def test_request_is_schema_constrained_and_key_is_a_header_not_in_the_url() -> None:
    seen: list[httpx.Request] = []
    m = model_returning({"intent": "offtopic", "needs_clarification": False}, seen=seen)
    out = await m.classify("who won yesterday", {"failure_reason": "CUSTOMER_NOT_REACHABLE", "phone": "9999999999"})
    assert out == {"intent": "offtopic", "needs_clarification": False}
    [req] = seen
    assert req.url.host == "generativelanguage.googleapis.com" and "gemini-3.5-flash-lite" in req.url.path
    assert KEY not in str(req.url) and req.headers["x-goog-api-key"] == KEY
    body = json.loads(req.content)
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseSchema"]["properties"]["intent"]["enum"][-1] == "unknown"
    assert "9999999999" not in req.content.decode()  # only whitelisted context keys are sent


@pytest.mark.parametrize("status", [429, 500, 403])
async def test_http_errors_raise_so_rules_take_over(status: int) -> None:
    with pytest.raises(ModelUnavailable):
        await model_returning({}, status=status).classify("hello there friend", {})


async def test_garbage_output_raises() -> None:
    with pytest.raises(ModelUnavailable):
        await model_returning("not json").classify("hello there friend", {})


async def test_local_budget_caps_calls() -> None:
    m = model_returning({"intent": "unknown", "needs_clarification": True})
    m.per_minute = 2
    await m.classify("a b c", {})
    await m.classify("a b c", {})
    with pytest.raises(ModelUnavailable):
        await m.classify("a b c", {})
    assert m.calls == 2


async def test_classify_falls_back_on_model_failure_and_redirects_unrelated_text() -> None:
    it, used = await classify("tell me something interesting please", MON, model_returning({}, status=429))
    assert used and it.intent == "offtopic"


async def test_model_suggestion_is_accepted_only_inside_the_schema() -> None:
    good = model_returning({"intent": "reattempt", "day_offset": 2, "slot": "evening", "correction": False,
                            "needs_clarification": False})
    it, used = await classify("you pick a good time for it", MON, good)
    assert used and it.intent == "reattempt" and it.date == "2026-12-23" and it.slot == "evening"
    too_far = model_returning({"intent": "reattempt", "day_offset": 9, "needs_clarification": False})
    it, _ = await classify("some far future time please", MON, too_far)
    assert it.intent != "reattempt"  # day_offset outside 0..3 fails validation
    stop = model_returning({"intent": "stop", "needs_clarification": False})
    it, _ = await classify("kindly cease all of this now", MON, stop)
    assert it.intent == "stop"


async def test_key_never_appears_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    logging.getLogger("recoverai").propagate = True
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ModelUnavailable):
            await model_returning({}, status=500).classify("hello there friend", {})
    assert KEY not in caplog.text
