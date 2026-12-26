from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.clock import FakeClock
from app.config import Settings, describe_errors
from app.main import build_services

BACKEND = Path(__file__).resolve().parents[1]
LIVE_OK = dict(
    app_mode="live", tms_provider="http", database_url="postgresql+asyncpg://u:p@db:5432/x",
    session_secret="s" * 32, allowed_origins="https://ops.example.com",
)


def test_defaults_are_fake_and_valid() -> None:
    s = Settings()
    assert s.app_mode == "fake" and s.tms_provider == "fake" and s.model_provider == "fake"
    assert s.enable_eval_endpoints is False


def test_live_mode_with_full_config_is_valid() -> None:
    s = Settings(**LIVE_OK)
    assert s.allowed_origins == ["https://ops.example.com"]


@pytest.mark.parametrize(
    "missing, expected",
    [
        ("session_secret", "SESSION_SECRET"),
        ("allowed_origins", "ALLOWED_ORIGINS"),
        ("tms_provider", "TMS_PROVIDER"),
        ("database_url", "DATABASE_URL"),
    ],
)
def test_live_mode_fails_closed_on_missing_config(missing: str, expected: str) -> None:
    cfg = dict(LIVE_OK)
    cfg.pop(missing)
    with pytest.raises(ValidationError) as exc:
        Settings(**cfg)
    assert expected in str(exc.value)


def test_short_secret_rejected_in_live_mode() -> None:
    with pytest.raises(ValidationError, match="SESSION_SECRET"):
        Settings(**{**LIVE_OK, "session_secret": "short"})


@pytest.mark.parametrize(
    "url",
    [
        "http://d2fx6o52qv8n2b.cloudfront.net",           # not https
        "https://example.com",                            # not allowlisted
        "https://d2fx6o52qv8n2b.cloudfront.net.evil.com",  # suffix trick
        "https://user:pw@d2fx6o52qv8n2b.cloudfront.net",  # embedded credentials
        "https://d2fx6o52qv8n2b.cloudfront.net:8443",     # odd port
    ],
)
def test_tms_base_url_must_be_allowlisted(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(tms_base_url=url)


def test_fake_http_tms_only_in_fake_mode_and_only_local() -> None:
    ok = Settings(tms_provider="fake_http", tms_fake_url="http://127.0.0.1:9100")
    assert ok.effective_tms_base_url == "http://127.0.0.1:9100"
    assert Settings().effective_tms_base_url == "https://d2fx6o52qv8n2b.cloudfront.net"
    with pytest.raises(ValidationError, match="only allowed in fake mode"):
        Settings(**{**LIVE_OK, "tms_provider": "fake_http", "tms_fake_url": "http://127.0.0.1:9100"})
    for url in ("http://evil.example:9100", "http://10.0.0.5:9100", None):
        with pytest.raises(ValidationError, match="local fake TMS"):
            Settings(tms_provider="fake_http", tms_fake_url=url)


def test_local_fake_destination_requires_explicit_opt_in() -> None:
    from app.tms.destinations import DisallowedDestination, build_tms_url

    with pytest.raises(DisallowedDestination):
        build_tms_url("http://127.0.0.1:9100", "/v1/ndr")
    assert build_tms_url("http://127.0.0.1:9100", "/v1/ndr", allow_local_fake=True) == "http://127.0.0.1:9100/v1/ndr"
    with pytest.raises(DisallowedDestination):
        build_tms_url("http://evil.example", "/v1/ndr", allow_local_fake=True)


def test_wildcard_origin_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(allowed_origins="*")


def test_model_key_required_for_real_provider() -> None:
    with pytest.raises(ValidationError, match="MODEL_API_KEY"):
        Settings(model_provider="gemini")


def test_error_description_never_echoes_secret_values() -> None:
    secret = "TOPSECRET-should-not-print"
    with pytest.raises(ValidationError) as exc:
        Settings(**{**LIVE_OK, "session_secret": secret, "allowed_origins": ""})
    assert all(secret not in line for line in describe_errors(exc.value))


def test_live_mode_rejects_fake_clock_and_injected_transport() -> None:
    from datetime import datetime, timezone

    s = Settings(**LIVE_OK)
    with pytest.raises(RuntimeError):
        build_services(s, clock=FakeClock(datetime.now(timezone.utc)))
    import httpx

    with pytest.raises(RuntimeError):
        build_services(s, tms_transport=httpx.MockTransport(lambda r: httpx.Response(200)))


def _run_check(env: dict[str, str]) -> subprocess.CompletedProcess:
    import os

    base = {k: v for k, v in os.environ.items() if k.upper() not in {
        "APP_MODE", "DATABASE_URL", "TMS_PROVIDER", "SESSION_SECRET", "ALLOWED_ORIGINS", "MODEL_PROVIDER"}}
    return subprocess.run([sys.executable, "-m", "app.config"], cwd=BACKEND, env={**base, **env},
                          capture_output=True, text=True, timeout=60)


def test_cli_check_fails_in_live_mode_without_config() -> None:
    result = _run_check({"APP_MODE": "live"})
    assert result.returncode == 1
    assert "Configuration invalid" in result.stderr


def test_cli_check_passes_in_fake_mode() -> None:
    result = _run_check({"APP_MODE": "fake"})
    assert result.returncode == 0, result.stderr


def test_hosted_postgres_url_is_accepted_with_tls() -> None:
    """Neon gives a libpq URL; asyncpg needs its own scheme and TLS through connect_args."""
    from app.db import engine_args

    url, args = engine_args("postgresql://u:p@ep-x-pooler.c-6.ap-southeast-1.aws.neon.tech/neondb"
                            "?sslmode=require&channel_binding=require")
    assert url.startswith("postgresql+asyncpg://u:p@ep-x-pooler.c-6.ap-southeast-1.aws.neon.tech/neondb")
    assert "sslmode" not in url and "channel_binding" not in url
    assert args["ssl"] == "require"
    assert args["statement_cache_size"] == 0 and "prepared_statement_cache_size=0" in url  # pooled endpoint
    direct, dargs = engine_args("postgres://u:p@ep-x.neon.tech/neondb?sslmode=require")
    assert direct == "postgresql+asyncpg://u:p@ep-x.neon.tech/neondb" and dargs == {"ssl": "require"}
    assert engine_args("postgresql+asyncpg://u:p@db:5432/recoverai") == ("postgresql+asyncpg://u:p@db:5432/recoverai", {})
    assert engine_args("sqlite+aiosqlite:///./x.db") == ("sqlite+aiosqlite:///./x.db", {})
