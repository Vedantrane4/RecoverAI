"""Request IDs, safe logging and safe error responses.

Logs never include request bodies, headers, query strings or exception messages,
because any of those can carry phone numbers, addresses or TMS keys.
"""
from __future__ import annotations

import logging
import re
import uuid
from contextvars import ContextVar

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_ID = re.compile(r"^[A-Za-z0-9\-]{8,64}$")
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

logger = logging.getLogger("recoverai")


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s rid=%(request_id)s %(message)s"))
    handler.addFilter(RequestIdFilter())
    root = logging.getLogger("recoverai")
    root.handlers[:] = [handler]
    root.setLevel(level)
    root.propagate = False
    # Never log full request lines with query strings from the access logger.
    logging.getLogger("uvicorn.access").disabled = True
    # Prevent HTTP clients and database drivers from dumping URLs, headers, bodies or SQL
    # parameters (which carry protected customer fields) even when LOG_LEVEL=DEBUG.
    for name in ("httpx", "httpcore", "aiosqlite", "asyncpg", "sqlalchemy.engine", "sqlalchemy.pool"):
        logging.getLogger(name).setLevel(logging.WARNING)


class RequestIdMiddleware:
    """Pure ASGI middleware: accepts a safe inbound ID or generates one."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        inbound = ""
        for name, value in scope.get("headers", []):
            if name == b"x-request-id":
                inbound = value.decode("latin-1")
                break
        rid = inbound if _SAFE_ID.match(inbound) else uuid.uuid4().hex
        token = request_id_var.set(rid)
        scope.setdefault("state", {})["request_id"] = rid

        started = False

        async def send_with_id(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"]
                headers.append((b"x-request-id", rid.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:  # noqa: BLE001 - convert to a safe response
            route = scope.get("route")
            logger.error("unhandled %s on %s %s", type(exc).__name__, scope.get("method"),
                         getattr(route, "path", "unmatched"))
            if started:
                raise
            await _body("internal_error", "An internal error occurred.", 500)(scope, receive, send_with_id)
        finally:
            request_id_var.reset(token)


def _body(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "request_id": request_id_var.get()}},
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "request failed"
        response = _body("http_error", detail, exc.status_code)
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Report locations only; never echo submitted values back.
        fields = sorted({".".join(str(p) for p in e.get("loc", ())) for e in exc.errors()})
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "validation_error", "message": "invalid request",
                               "fields": fields, "request_id": request_id_var.get()}},
        )
