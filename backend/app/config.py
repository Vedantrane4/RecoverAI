"""Typed, validated configuration.

Fake mode needs nothing external. Live mode refuses to start unless every value it
needs is present and safe. Run ``python -m app.config`` to validate the current
environment without starting the server (CI uses this to prove live mode fails closed).
"""
from __future__ import annotations

import sys
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from typing_extensions import Annotated

# The only TMS host keys may ever be sent to: the sandbox named in the task statement.
# The pilot pack README names a different host; it is deliberately not listed here.
ALLOWED_TMS_HOSTS: frozenset[str] = frozenset({"d2fx6o52qv8n2b.cloudfront.net"})

MIN_SECRET_LENGTH = 32
# Hosts a local fake TMS server may use (fake mode only). Real keys are never sent here.
LOCAL_FAKE_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "fake-tms"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None, extra="ignore", case_sensitive=False, frozen=True
    )

    app_mode: Literal["fake", "live"] = "fake"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    database_url: str = "sqlite+aiosqlite:///./recoverai-local.db"

    # fake = in-process fake; fake_http = local fake TMS server process (fake mode only); http = real TMS.
    tms_provider: Literal["fake", "fake_http", "http"] = "fake"
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_fake_url: str | None = None
    tms_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    operation_lease_seconds: float = Field(default=30.0, ge=1, le=600)
    # Evaluator conversation IDs (and the encrypted key they reference) and customer chat links expire.
    eval_session_hours: float = Field(default=24.0, gt=0, le=168)
    # Pilot assumptions (configurable, to confirm with operations): one reminder, then desk handoff.
    reminder_minutes: float = Field(default=20.0, gt=0, le=1440)
    handoff_minutes: float = Field(default=60.0, gt=0, le=2880)
    web_session_hours: float = Field(default=24.0, gt=0, le=168)

    model_provider: Literal["fake", "gemini"] = "fake"
    model_api_key: SecretStr | None = None
    model_name: str = Field(default="gemini-3.5-flash-lite", pattern=r"^[a-z0-9.\-]{3,64}$")
    model_per_minute: int = Field(default=12, ge=1, le=1000)
    model_per_day: int = Field(default=450, ge=1, le=100000)

    # Unit-cost inputs for the cost-per-rescue metric. Model prices are the Gemini 3.5 Flash-Lite paid list
    # price; everything else is an assumption or unknown until operations and finance confirm it.
    cost_model_usd_per_1m_input: float = Field(default=0.30, ge=0)
    cost_model_usd_per_1m_output: float = Field(default=2.50, ge=0)
    cost_usd_inr: float = Field(default=85.0, gt=0)
    cost_channel_inr_per_conversation: float = Field(default=0.0, ge=0)
    cost_infra_inr_per_month: float | None = Field(default=None, ge=0)
    cost_labour_inr_per_handoff: float | None = Field(default=None, ge=0)

    # Public demo chat on /about (off by default): creates one synthetic sandbox NDR with a dedicated sandbox key
    # and opens a customer chat for it. Sandbox data only; capped per visitor and per day.
    # Without a key the demo stays off (the app never fails to start because of it).
    demo_chat_enabled: bool = False
    demo_tms_key: SecretStr | None = None
    demo_chat_per_ip_per_hour: int = Field(default=6, ge=1, le=1000)
    demo_chat_per_day: int = Field(default=60, ge=1, le=10000)

    # Bonus voice call (off by default). Calls only VOICE_TEST_TO_NUMBER, never a customer.
    voice_enabled: bool = False
    twilio_account_sid: str | None = Field(default=None, pattern=r"^AC[0-9a-f]{32}$")
    twilio_auth_token: SecretStr | None = None
    twilio_from_number: str | None = Field(default=None, pattern=r"^\+[1-9]\d{7,14}$")
    voice_test_to_number: str | None = Field(default=None, pattern=r"^\+[1-9]\d{7,14}$")
    voice_after_minutes: float = Field(default=40.0, gt=0, le=1440)
    voice_max_calls_per_day: int = Field(default=5, ge=1, le=100)

    @field_validator("twilio_account_sid", "twilio_from_number", "voice_test_to_number", "twilio_auth_token",
                     "demo_tms_key", mode="before")
    @classmethod
    def _blank_voice_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _voice_requirements(self) -> "Settings":
        if self.voice_enabled and not (self.twilio_account_sid and self.twilio_auth_token and self.twilio_from_number
                                       and self.voice_test_to_number):
            raise ValueError("VOICE_ENABLED needs TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER "
                             "and VOICE_TEST_TO_NUMBER")
        return self

    session_secret: SecretStr | None = None
    allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    enable_eval_endpoints: bool = False

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("allowed_origins")
    @classmethod
    def _explicit_origins(cls, value: list[str]) -> list[str]:
        for origin in value:
            if origin == "*" or "*" in origin:
                raise ValueError("wildcard origins are not allowed")
            parts = urlsplit(origin)
            if parts.scheme not in {"http", "https"} or not parts.netloc or parts.path not in {"", "/"}:
                raise ValueError("origins must be scheme://host[:port]")
        return [o.rstrip("/") for o in value]

    @field_validator("model_api_key", "session_secret", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("tms_base_url")
    @classmethod
    def _allowed_tms_host(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme != "https":
            raise ValueError("TMS_BASE_URL must use https")
        if parts.hostname not in ALLOWED_TMS_HOSTS:
            raise ValueError("TMS_BASE_URL host is not an allowed TMS destination")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("TMS_BASE_URL must not contain credentials, query or fragment")
        if parts.port not in (None, 443):
            raise ValueError("TMS_BASE_URL must use the default https port")
        return value.rstrip("/")

    @model_validator(mode="after")
    def _fake_server_only_local(self) -> "Settings":
        if self.tms_provider == "fake_http":
            if self.app_mode != "fake":
                raise ValueError("TMS_PROVIDER=fake_http is only allowed in fake mode")
            parts = urlsplit(self.tms_fake_url or "")
            if parts.scheme not in {"http", "https"} or parts.hostname not in LOCAL_FAKE_HOSTS:
                raise ValueError("TMS_FAKE_URL must point at a local fake TMS server")
        return self

    @property
    def effective_tms_base_url(self) -> str:
        return (self.tms_fake_url or "").rstrip("/") if self.tms_provider == "fake_http" else self.tms_base_url

    @model_validator(mode="after")
    def _live_requirements(self) -> "Settings":
        if self.model_provider != "fake" and self.model_api_key is None:
            raise ValueError("MODEL_API_KEY is required when MODEL_PROVIDER is not fake")
        if self.app_mode != "live":
            return self
        problems: list[str] = []
        if self.tms_provider != "http":
            problems.append("TMS_PROVIDER must be http in live mode")
        if not self.database_url.startswith(("postgresql", "postgres://")):
            problems.append("DATABASE_URL must be a PostgreSQL URL in live mode")
        secret = self.session_secret.get_secret_value() if self.session_secret else ""
        if len(secret) < MIN_SECRET_LENGTH:
            problems.append(f"SESSION_SECRET must be at least {MIN_SECRET_LENGTH} characters in live mode")
        if not self.allowed_origins:
            problems.append("ALLOWED_ORIGINS must list explicit origins in live mode")
        elif any(not o.startswith("https://") for o in self.allowed_origins):
            problems.append("ALLOWED_ORIGINS must be https in live mode")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @property
    def is_fake(self) -> bool:
        return self.app_mode == "fake"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def describe_errors(exc: ValidationError) -> list[str]:
    """Error summary that never echoes submitted values (they may be secrets)."""
    out = []
    for err in exc.errors(include_input=False, include_url=False):
        loc = ".".join(str(p) for p in err["loc"]) or "settings"
        out.append(f"{loc}: {err['msg']}")
    return out


def main() -> int:
    try:
        settings = Settings()
    except ValidationError as exc:
        print("Configuration invalid:", file=sys.stderr)
        for line in describe_errors(exc):
            print(f"  - {line}", file=sys.stderr)
        return 1
    print(f"Configuration valid (mode={settings.app_mode}, tms={settings.tms_provider}, model={settings.model_provider})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
