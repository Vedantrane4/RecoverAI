"""Evaluator routes (flagged) and customer web-chat routes. Both call the same ChatService.

Evaluator contract (playbook page 6), exact shapes:
    POST /api/eval/conversations                 {"awb","tms_api_key"} -> {"conversation_id","messages":[{"text"}]}
    POST /api/eval/conversations/{id}/messages   {"text"}              -> {"messages":[{"text"}]}

Customer chat: an expiring, unguessable link token. The browser never receives a TMS key, and
evaluator conversation IDs are not accepted on the customer routes (and vice versa).
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.chat import AmbiguousEvent, NoOpenEvent, SessionNotFound, TenantModeConflict
from app.demo import demo_router
from app.services import Services
from app.tms.errors import TMSAuthError, TMSError, TMSInvalidRequest, TMSNotFound
from app.tms.ratelimit import RateBudgetTimeout

logger = logging.getLogger("recoverai.routes")


class EvalStart(BaseModel):
    model_config = ConfigDict(extra="ignore")
    awb: str = Field(min_length=1, max_length=64)
    tms_api_key: str = Field(min_length=8, max_length=256)


class TextIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    text: str = Field(min_length=1, max_length=2000)


class WebTextIn(TextIn):
    client_message_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9\-_]+$")


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _svc(request: Request) -> Services:
    return request.app.state.services


def install_routes(app: FastAPI) -> None:
    if app.state.services.settings.enable_eval_endpoints:
        app.include_router(_eval_router())
    app.include_router(_chat_router())
    app.include_router(demo_router())


def _eval_router() -> APIRouter:
    r = APIRouter(prefix="/api/eval")

    @r.post("/conversations")
    async def start(body: EvalStart, request: Request):
        svc = _svc(request)
        try:
            conversation_id, texts = await svc.chat.start_eval(body.awb.strip(), body.tms_api_key.strip())
        except TMSAuthError:
            return _err(401, "invalid_tms_key", "The TMS rejected the supplied key.")
        except (NoOpenEvent, TMSNotFound, TMSInvalidRequest):
            return _err(404, "no_open_ndr", "No open NDR was found for this AWB with this key.")
        except AmbiguousEvent:
            return _err(409, "ambiguous_ndr", "Several open NDRs match this AWB; a person must resolve it.")
        except TenantModeConflict:
            return _err(409, "tenant_mode_conflict", "This key is registered for a different TMS data source.")
        except (TMSError, RateBudgetTimeout):
            return _err(503, "tms_unavailable", "The TMS is unavailable. Please retry.")
        return {"conversation_id": conversation_id, "messages": [{"text": t} for t in texts]}

    @r.post("/conversations/{conversation_id}/messages")
    async def message(conversation_id: str, body: TextIn, request: Request):
        svc = _svc(request)
        try:
            conv = await svc.chat.resolve(conversation_id, "eval")
        except SessionNotFound:
            return _err(404, "conversation_not_found", "Unknown or expired conversation.")
        texts = await svc.chat.handle_turn(conv, body.text, channel="eval")
        return {"messages": [{"text": t} for t in texts]}

    return r


def _chat_router() -> APIRouter:
    r = APIRouter(prefix="/api/chat")

    async def _resolve(request: Request, token: str) -> str:
        try:
            return await _svc(request).chat.resolve(token, "web")
        except SessionNotFound:
            raise HTTPException(404, "This chat link is invalid or has expired.") from None

    @r.get("/{token}")
    async def view(token: str, request: Request) -> dict:
        conv = await _resolve(request, token)
        return await _svc(request).chat.view(conv)

    @r.post("/{token}/messages")
    async def send(token: str, body: WebTextIn, request: Request) -> dict:
        conv = await _resolve(request, token)
        svc = _svc(request)
        texts = await svc.chat.handle_turn(conv, body.text, inbound_id=body.client_message_id, channel="web")
        return {"messages": [{"text": t} for t in texts], "view": await svc.chat.view(conv)}

    return r
