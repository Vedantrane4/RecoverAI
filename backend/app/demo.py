"""Public demo chat: lets a reviewer open the customer chat on a fresh synthetic shipment.

POST /api/demo/chat {"scenario", "language"} creates one synthetic NDR in the TMS sandbox with a dedicated
sandbox key (DEMO_TMS_KEY, server side only), starts the normal conversation for it through the same service
the evaluator hooks use, and returns an expiring customer chat link. Nothing is scripted: replies come from the
real agent, and any change really is written to the sandbox TMS.

Safety: off unless DEMO_CHAT_ENABLED; sandbox data only; a dedicated key (never an evaluator's); capped per
visitor per hour and per day (so it cannot exhaust the sandbox rate budget or the database); the TMS key is
never sent to the browser; visitor addresses are used for counting in memory only and are never stored or logged.
"""
from __future__ import annotations

import logging
from collections import defaultdict, deque
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.chat import AmbiguousEvent, NoOpenEvent, TenantModeConflict
from app.models import ChatSession
from app.tms.errors import TMSAuthError, TMSError

logger = logging.getLogger("recoverai.demo")

SCENARIOS = {  # what the customer's failed delivery was about
    "schedule": "CUSTOMER_NOT_REACHABLE",
    "address": "ADDRESS_ISSUE",
    "refused": "CUSTOMER_REFUSED",
    "cod": "COD_NOT_READY",
}
LANGUAGES = {"en": "en", "hi": "hi", "ta": "ta", "hinglish": None}  # Hinglish: no preference, detected from replies
CUSTOMER_NAME = "Demo Visitor"
MAX_TRACKED_VISITORS = 2000


class DemoStart(BaseModel):
    model_config = ConfigDict(extra="ignore")
    scenario: Literal["schedule", "address", "refused", "cod"]
    language: Literal["en", "hi", "ta", "hinglish"] = "en"


class VisitorLimiter:
    """Sliding one-hour window per visitor, in memory only (counts timestamps, stores nothing else)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[datetime]] = defaultdict(deque)

    def allow(self, visitor: str, now: datetime, limit: int) -> bool:
        window = self._hits[visitor]
        while window and now - window[0] > timedelta(hours=1):
            window.popleft()
        if len(window) >= limit:
            return False
        window.append(now)
        if len(self._hits) > MAX_TRACKED_VISITORS:  # drop idle visitors so memory stays bounded
            for key in [k for k, v in self._hits.items() if not v or now - v[-1] > timedelta(hours=1)]:
                self._hits.pop(key, None)
        return True


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def demo_router() -> APIRouter:
    r = APIRouter(prefix="/api/demo")
    limiter = VisitorLimiter()

    @r.get("/status")
    async def status(request: Request) -> dict:
        s = request.app.state.services.settings
        return {"enabled": bool(s.demo_chat_enabled and s.demo_tms_key is not None)}

    @r.post("/chat")
    async def start(body: DemoStart, request: Request):
        svc = request.app.state.services
        s = svc.settings
        if not s.demo_chat_enabled or s.demo_tms_key is None:
            return _err(404, "not_enabled", "The demo chat is not enabled on this deployment.")
        now = svc.clock.now()
        visitor = request.client.host if request.client else "unknown"
        if not limiter.allow(visitor, now, s.demo_chat_per_ip_per_hour):
            return _err(429, "too_many", "You have opened several demo chats already. Please try again in an hour.")
        async with svc.sessionmaker() as session:
            today = (await session.execute(select(func.count()).select_from(ChatSession).where(
                ChatSession.channel == "web", ChatSession.created_at > now - timedelta(hours=24)))).scalar_one()
        if today >= s.demo_chat_per_day:
            return _err(429, "daily_limit", "The demo chat has reached today's limit. Please try again tomorrow.")
        key = s.demo_tms_key.get_secret_value()
        try:
            async with svc.tms_client_for_key(key) as client:
                ndr = await client.create_sandbox_ndr(SCENARIOS[body.scenario], LANGUAGES[body.language], CUSTOMER_NAME)
            awb = str(ndr.get("awb") or "")
            eval_token, _ = await svc.chat.start_eval(awb, key)
            conversation_id = await svc.chat.resolve(eval_token, "eval")
            token = await svc.chat.create_session(conversation_id, "web")
        except (NoOpenEvent, AmbiguousEvent, TenantModeConflict):
            return _err(503, "demo_unavailable", "The demo could not start a conversation. Please try again.")
        except TMSAuthError:
            logger.error("demo key rejected by the TMS")
            return _err(503, "demo_unavailable", "The demo is temporarily unavailable.")
        except TMSError:
            return _err(503, "demo_unavailable", "The test TMS is busy right now. Please try again in a moment.")
        return {"url": f"/c/{token}"}

    return r
