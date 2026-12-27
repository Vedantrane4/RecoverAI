"""Async SQLAlchemy engine and session factory."""
from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


CONNECT_TIMEOUT_SECONDS = 15
_SSL_MODES = {"require", "verify-ca", "verify-full", "prefer"}
# libpq-only options asyncpg does not understand; TLS is passed through connect_args instead.
_LIBPQ_ONLY = {"sslmode", "channel_binding", "options", "target_session_attrs", "gssencmode"}


def engine_args(url: str) -> tuple[str, dict]:
    """Accept a hosted provider's libpq URL (e.g. Neon: postgresql://...?sslmode=require&channel_binding=require).

    Returns an asyncpg SQLAlchemy URL and connect_args. TLS stays required when the URL asks for it.
    A transaction-pooling endpoint (host contains "-pooler") cannot keep prepared statements, so the
    statement caches are switched off there."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if not url.startswith("postgresql"):
        return url, {}
    parts = urlsplit(url)
    scheme = "postgresql+asyncpg" if parts.scheme in ("postgresql", "postgresql+asyncpg") else parts.scheme
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    connect_args: dict = {}
    if query.get("sslmode") in _SSL_MODES or query.get("ssl") in _SSL_MODES:
        connect_args["ssl"] = "require"
    query = {k: v for k, v in query.items() if k not in _LIBPQ_ONLY and k != "ssl"}
    if "-pooler" in (parts.hostname or ""):
        connect_args["statement_cache_size"] = 0
        query["prepared_statement_cache_size"] = "0"
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)), connect_args


def make_engine(url: str) -> AsyncEngine:
    url, connect_args = engine_args(url)
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("postgresql"):
        kwargs.update(pool_size=5, max_overflow=5)
        connect_args.setdefault("timeout", CONNECT_TIMEOUT_SECONDS)  # never hang on an unreachable database
    if connect_args:
        kwargs["connect_args"] = connect_args
    return create_async_engine(url, **kwargs)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)


async def ping(engine: AsyncEngine) -> bool:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 - readiness must never raise
        return False
