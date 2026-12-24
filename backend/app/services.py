"""Composition root shared by the API, worker and CLIs."""
from __future__ import annotations

import asyncio
import os
import socket
from dataclasses import dataclass, field
from datetime import timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.chat import ChatService
from app.clock import Clock, SystemClock
from app.config import Settings
from app.crypto import FAKE_MODE_DEV_SECRET, KeyBox
from app.db import make_engine, make_sessionmaker
from app.ingest import IngestionService
from app.llm.fake import FakeModel, IntentModel
from app.models import Tenant
from app.operations import OperationPolicy, OperationService
from app.ops import OpsService
from app.safety import SafetyService
from app.secrets import KeyResolver, MissingSecret
from app.tms.client import RetryPolicy, TMSClient
from app.tms.fake import FakeTMS
from app.tms.ratelimit import DbRateLimiter, Sleeper


async def real_sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


@dataclass
class Services:
    settings: Settings
    clock: Clock
    tms_transport: httpx.AsyncBaseTransport
    model: IntentModel
    engine: AsyncEngine
    sessionmaker: async_sessionmaker
    keys: KeyResolver
    sleeper: Sleeper = real_sleep
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    limiter: DbRateLimiter = field(init=False)
    ingestion: IngestionService = field(init=False)

    worker_id: str = field(default_factory=lambda: f"{socket.gethostname()}-{os.getpid()}")
    operations: OperationService = field(init=False)
    chat: ChatService = field(init=False)
    safety: SafetyService = field(init=False)
    ops: OpsService = field(init=False)
    keybox: KeyBox = field(init=False)

    def __post_init__(self) -> None:
        secret = self.settings.session_secret.get_secret_value() if self.settings.session_secret else None
        if secret is None and self.settings.app_mode == "live":
            raise RuntimeError("SESSION_SECRET is required in live mode")
        self.keybox = KeyBox(secret or FAKE_MODE_DEV_SECRET)
        self.limiter = DbRateLimiter(self.sessionmaker, self.clock, self.sleeper)
        self.ingestion = IngestionService(self.sessionmaker, self.clock)
        self.operations = OperationService(
            self.sessionmaker, self.clock, self.tms_client, worker_id=self.worker_id,
            policy=OperationPolicy(lease=timedelta(seconds=self.settings.operation_lease_seconds)),
            data_source=self.data_source)
        self.chat = ChatService(
            self.sessionmaker, self.clock, self.operations, self.ingestion, self.tms_client_for_key, self.keybox,
            data_source=self.data_source,
            eval_session_ttl=timedelta(hours=self.settings.eval_session_hours),
            web_session_ttl=timedelta(hours=self.settings.web_session_hours),
            credential_ttl=timedelta(hours=self.settings.eval_session_hours),
            client_for_tenant=self.tms_client, model=self.model)
        self.safety = SafetyService(
            self.sessionmaker, self.clock, self.tms_client, secret=secret or FAKE_MODE_DEV_SECRET,
            worker_id=self.worker_id, reminder_after=timedelta(minutes=self.settings.reminder_minutes),
            handoff_after=timedelta(minutes=self.settings.handoff_minutes), data_source=self.data_source,
            turn_lock=self.chat._turn_lock, dialer=self._dialer(),
            voice_after=timedelta(minutes=self.settings.voice_after_minutes))
        self.chat.safety = self.safety
        self.ops = OpsService(self.sessionmaker, self.clock, self.safety, self.tms_client, settings=self.settings)

    def _dialer(self):
        s = self.settings
        if not s.voice_enabled:
            return None
        from app.voice import VoiceDialer

        return VoiceDialer(account_sid=s.twilio_account_sid, auth_token=s.twilio_auth_token.get_secret_value(),
                           from_number=s.twilio_from_number, test_to_number=s.voice_test_to_number,
                           max_per_day=s.voice_max_calls_per_day)

    @property
    def data_source(self) -> str:
        """Tenants and operations this process may touch: only those of its own TMS provider."""
        return self.settings.tms_provider

    def tms_client(self, tenant: Tenant) -> TMSClient:
        if tenant.data_source != self.data_source:
            raise MissingSecret("tenant belongs to a different TMS data source")
        if tenant.kind == "evaluator":
            expires = tenant.credential_expires_at
            if expires is not None and expires.tzinfo is None:
                expires = expires.replace(tzinfo=self.clock.now().tzinfo)
            if not tenant.key_ciphertext or expires is None or expires <= self.clock.now():
                raise MissingSecret("evaluator credential expired")
            return self.tms_client_for_key(self.keybox.open(tenant.key_ciphertext))
        return self.tms_client_for_key(self.keys.resolve(tenant.key_ref or ""))

    def tms_client_for_key(self, api_key: str) -> TMSClient:
        return TMSClient(
            base_url=self.settings.effective_tms_base_url, api_key=api_key, transport=self.tms_transport,
            limiter=self.limiter, clock=self.clock, sleeper=self.sleeper,
            timeout=self.settings.tms_timeout_seconds, retry=self.retry,
            allow_local_fake=self.settings.tms_provider == "fake_http",
        )


def build_services(
    settings: Settings,
    clock: Clock | None = None,
    tms_transport: httpx.AsyncBaseTransport | None = None,
    model: IntentModel | None = None,
    *,
    keys: KeyResolver | None = None,
    sleeper: Sleeper | None = None,
    engine: AsyncEngine | None = None,
    retry: RetryPolicy | None = None,
) -> Services:
    if settings.app_mode == "live":
        if clock is not None and not isinstance(clock, SystemClock):
            raise RuntimeError("live mode requires the server clock")
        if tms_transport is not None:
            raise RuntimeError("live mode must not inject a TMS transport")
    if tms_transport is None:
        tms_transport = (FakeTMS(clock=clock).transport if settings.tms_provider == "fake"
                         else httpx.AsyncHTTPTransport(retries=0))  # http and fake_http use real HTTP
    if model is None:
        if settings.model_provider == "gemini":
            from app.llm.gemini import GeminiModel

            model = GeminiModel(settings.model_api_key.get_secret_value(), model=settings.model_name,
                                per_minute=settings.model_per_minute, per_day=settings.model_per_day)
        else:
            model = FakeModel()
    engine = engine or make_engine(settings.database_url)
    return Services(
        settings=settings, clock=clock or SystemClock(), tms_transport=tms_transport, model=model,
        engine=engine, sessionmaker=make_sessionmaker(engine), keys=keys or KeyResolver.from_environment(),
        sleeper=sleeper or real_sleep, retry=retry or RetryPolicy(),
    )
