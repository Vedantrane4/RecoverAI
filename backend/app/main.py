"""FastAPI application factory. Dependencies (clock, TMS transport, model) are injectable."""
from __future__ import annotations

import hashlib
import json
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app import __version__
from app.clock import Clock
from app.config import Settings, get_settings
from app.db import ping
from app.llm.fake import IntentModel
from app.models import Tenant
from app.observability import RequestIdMiddleware, configure_logging, install_error_handlers
from app.ops_routes import install_ops
from app.routes import install_routes
from app.secrets import KeyResolver
from app.services import Services, build_services  # noqa: F401  (re-exported)
from app.tms.ratelimit import Sleeper

logger = logging.getLogger("recoverai.api")
MAX_WEBHOOK_BYTES = 16 * 1024


def create_app(
    settings: Settings | None = None,
    *,
    clock: Clock | None = None,
    tms_transport: httpx.AsyncBaseTransport | None = None,
    model: IntentModel | None = None,
    keys: KeyResolver | None = None,
    sleeper: Sleeper | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    services = build_services(settings, clock, tms_transport, model, keys=keys, sleeper=sleeper)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await services.engine.dispose()

    app = FastAPI(
        title="RecoverAI",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs" if settings.is_fake else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.is_fake else None,
    )
    app.state.services = services
    app.state.engine = services.engine
    app.state.sessionmaker = services.sessionmaker

    install_error_handlers(app)
    install_routes(app)
    install_ops(app)
    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
        )
    app.add_middleware(RequestIdMiddleware)

    @app.get("/api/health")
    async def health(request: Request) -> dict:
        """Liveness: the process is up and configuration is valid."""
        s: Settings = request.app.state.services.settings
        return {"status": "ok", "version": __version__, "mode": s.app_mode}

    @app.get("/api/health/ready")
    async def ready(request: Request) -> JSONResponse:
        """Readiness: the database answers."""
        db_ok = await ping(request.app.state.engine)
        return JSONResponse(
            status_code=200 if db_ok else 503,
            content={"status": "ok" if db_ok else "degraded", "database": "ok" if db_ok else "unavailable"},
        )

    @app.post("/api/webhooks/tms/{token}", status_code=202)
    async def tms_webhook(token: str, request: Request, background: BackgroundTasks) -> dict:
        """ndr.created hint. The payload is untrusted; the event is re-read from the TMS."""
        if len(token) < 32 or len(token) > 128:
            raise HTTPException(404, "not found")
        body = await request.body()
        if len(body) > MAX_WEBHOOK_BYTES:
            raise HTTPException(413, "payload too large")
        try:
            payload: Any = json.loads(body or b"null")
        except ValueError:
            raise HTTPException(400, "invalid json") from None
        svc: Services = request.app.state.services
        digest = hashlib.sha256(token.encode()).hexdigest()
        async with svc.sessionmaker() as session:
            tenant = (await session.execute(select(Tenant).where(Tenant.webhook_token_hash == digest))).scalar_one_or_none()
        if tenant is None:
            raise HTTPException(404, "not found")
        background.add_task(_process_hint, svc, tenant, payload)
        return {"status": "accepted"}

    return app


async def _process_hint(svc: Services, tenant: Tenant, payload: Any) -> None:
    try:
        async with svc.tms_client(tenant) as client:
            await svc.ingestion.handle_webhook_hint(tenant, client, payload)
    except Exception as exc:  # noqa: BLE001 - the next poll reconciles anything missed
        logger.warning("webhook hint failed: %s", type(exc).__name__)


def app_factory() -> FastAPI:
    """Entry point for ``uvicorn --factory app.main:app_factory``."""
    return create_app()
