"""Authenticated operations console API (/api/ops/*) and the SSE stream.

Auth: an HttpOnly, SameSite=Strict session cookie (Secure in live mode). Every mutating request must
carry ``X-Requested-With: recoverai``; browsers cannot add that header cross-site without a CORS
preflight, which the API does not grant. Cross-tenant records answer 404, exactly like missing ones.
"""
from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.ops import OperatorView, OpsError, OpsService

COOKIE = "recoverai_ops"
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "recoverai"


class Login(BaseModel):
    model_config = ConfigDict(extra="ignore")
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class Reply(BaseModel):
    model_config = ConfigDict(extra="ignore")
    text: str = Field(min_length=1, max_length=2000)


def _ops(request: Request) -> OpsService:
    return request.app.state.services.ops


async def current_operator(request: Request) -> OperatorView:
    op = await _ops(request).operator_for(request.cookies.get(COOKIE))
    if request.method not in ("GET", "HEAD") and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise OpsError(403, "csrf", "Missing request header.")
    return op


def install_ops(app: FastAPI) -> None:
    @app.exception_handler(OpsError)
    async def ops_error(_: Request, exc: OpsError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content={"error": {"code": exc.code, "message": exc.message,
                                                                        **exc.extra}})

    r = APIRouter(prefix="/api/ops")

    @r.post("/login")
    async def login(body: Login, request: Request, response: Response) -> dict:
        if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
            raise OpsError(403, "csrf", "Missing request header.")
        token = await _ops(request).login(body.username, body.password)
        live = request.app.state.services.settings.app_mode == "live"
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=live, max_age=12 * 3600,
                            path="/api")
        op = await _ops(request).operator_for(token)
        return {"username": op.username, "display_name": op.display_name, "role": op.role}

    @r.post("/logout")
    async def logout(request: Request, response: Response, op: OperatorView = Depends(current_operator)) -> dict:
        await _ops(request).logout(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/api")
        return {"ok": True}

    @r.get("/me")
    async def me(request: Request, op: OperatorView = Depends(current_operator)) -> dict:
        s = request.app.state.services.settings
        # Which data this desk is looking at, so live and synthetic records are never confused on screen.
        return {"username": op.username, "display_name": op.display_name, "role": op.role,
                "all_tenants": "*" in op.tenant_ids,
                "environment": {"tms": s.tms_provider, "model": s.model_provider, "voice": bool(s.voice_enabled)}}

    @r.get("/overview")
    async def overview(request: Request, op: OperatorView = Depends(current_operator)) -> dict:
        return await _ops(request).overview(op)

    @r.get("/impact")
    async def impact(request: Request, op: OperatorView = Depends(current_operator)) -> dict:
        return await _ops(request).impact(op)

    @r.get("/queue")
    async def queue(request: Request, op: OperatorView = Depends(current_operator)) -> dict:
        allowed = {"kpi", "brand", "reason", "language", "state", "owner", "awb", "tenant", "min_age_hours",
                   "max_age_hours", "offset", "limit"}
        filters = {k: v for k, v in request.query_params.items() if k in allowed and v != ""}
        try:
            return await _ops(request).queue(op, filters)
        except ValueError:
            raise OpsError(422, "bad_filter", "Invalid filter value.") from None

    @r.get("/conversations/{conversation_id}")
    async def conversation(conversation_id: str, request: Request, op: OperatorView = Depends(current_operator)) -> dict:
        return await _ops(request).conversation(op, conversation_id)

    @r.post("/conversations/{conversation_id}/takeover")
    async def takeover(conversation_id: str, request: Request, op: OperatorView = Depends(current_operator)) -> dict:
        return await _ops(request).takeover(op, conversation_id)

    @r.post("/conversations/{conversation_id}/messages")
    async def reply(conversation_id: str, body: Reply, request: Request,
                    op: OperatorView = Depends(current_operator)) -> dict:
        await _ops(request).reply(op, conversation_id, body.text)
        return {"ok": True}

    @r.post("/conversations/{conversation_id}/release")
    async def release(conversation_id: str, request: Request, op: OperatorView = Depends(current_operator)) -> dict:
        return await _ops(request).release(op, conversation_id)

    @r.get("/events")
    async def events(request: Request, after: int = 0, op: OperatorView = Depends(current_operator)) -> dict:
        """Catch-up for a reconnecting browser: every safe timeline event after ``after`` in scope."""
        return {"events": await _ops(request).events_after(op, after)}

    @r.get("/stream")
    async def stream(request: Request, op: OperatorView = Depends(current_operator)) -> StreamingResponse:
        last = request.headers.get("last-event-id") or request.query_params.get("after")
        start = int(last) if last and last.isdigit() else await _ops(request).last_event_id()
        return StreamingResponse(event_stream(_ops(request), op, start, request.is_disconnected),
                                 media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @r.get("/policies")
    async def policies(request: Request, op: OperatorView = Depends(current_operator)) -> dict:
        return {"policies": await _ops(request).policies(op)}

    @r.put("/policies/{tenant_id}/{brand}")
    async def set_policy(tenant_id: str, brand: str, request: Request,
                         op: OperatorView = Depends(current_operator)) -> dict:
        try:
            body = await request.json()
        except ValueError:
            raise OpsError(422, "bad_json", "Body must be JSON.") from None
        if not isinstance(body, dict):
            raise OpsError(422, "bad_json", "Body must be an object.")
        return await _ops(request).set_policy(op, tenant_id, brand, body)

    app.include_router(r)


async def event_stream(ops: OpsService, op: OperatorView, after: int, disconnected,
                       poll: float = 1.0, heartbeat: float = 15.0) -> AsyncIterator[bytes]:
    """SSE: ``id`` is the monotonic timeline sequence, so EventSource resumes with Last-Event-ID."""
    yield b"retry: 2000\n\n"
    idle = 0.0
    while not await disconnected():
        events = await ops.events_after(op, after)
        for e in events:
            after = e["id"]
            yield f"id: {e['id']}\nevent: timeline\ndata: {json.dumps(e, ensure_ascii=False)}\n\n".encode()
        if events:
            idle = 0.0
        else:
            idle += poll
            if idle >= heartbeat:
                idle = 0.0
                yield b": keep-alive\n\n"
            await asyncio.sleep(poll)

