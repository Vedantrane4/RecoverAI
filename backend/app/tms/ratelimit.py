"""Shared per-key TMS rate budget: at most ``limit`` request attempts in any rolling window.

Every attempt (reads, writes, retries) reserves a row in ``rate_reservations`` inside a
transaction that is serialised per key:

* PostgreSQL: ``pg_advisory_xact_lock`` on a hash of the key fingerprint, so every API and
  worker process shares one budget per key.
* SQLite (tests / local only): a per-process asyncio lock plus SQLite's single writer.

Background reads may only use ``limit - interactive_reserve`` slots so interactive work
(customer-facing reads and writes) keeps headroom when the poller is busy.
"""
from __future__ import annotations

import asyncio
import hashlib
import weakref
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Literal, Protocol

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.clock import Clock
from app.models import RateReservation

Priority = Literal["interactive", "background"]
Sleeper = Callable[[float], Awaitable[None]]


class RateLimiter(Protocol):
    async def acquire(self, key_fingerprint: str, priority: Priority) -> None:
        ...


def as_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


class RateBudgetTimeout(Exception):
    pass


_PROCESS_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = (
    weakref.WeakKeyDictionary()
)


class DbRateLimiter:
    def __init__(
        self,
        sessionmaker: async_sessionmaker,
        clock: Clock,
        sleeper: Sleeper,
        *,
        limit: int = 30,
        window: timedelta = timedelta(seconds=60),
        safety_margin: timedelta = timedelta(seconds=1),
        interactive_reserve: int = 5,
        max_wait: timedelta = timedelta(minutes=10),
    ) -> None:
        if not 0 <= interactive_reserve < limit:
            raise ValueError("interactive_reserve must be smaller than limit")
        self._sm = sessionmaker
        self._clock = clock
        self._sleep = sleeper
        self.limit = limit
        self.window = window
        self.margin = safety_margin
        self.reserve = interactive_reserve
        self.max_wait = max_wait
        # Module-level so every limiter in this process serialises on the same key lock.
        self._local_locks = _PROCESS_LOCKS

    def capacity(self, priority: Priority) -> int:
        return self.limit if priority == "interactive" else self.limit - self.reserve

    async def acquire(self, key_fingerprint: str, priority: Priority) -> None:
        started = self._clock.now()
        while True:
            wait = await self._try_reserve(key_fingerprint, priority)
            if wait is None:
                return
            if self._clock.now() + wait - started > self.max_wait:
                raise RateBudgetTimeout("rate budget wait exceeded max_wait")
            await self._sleep(wait.total_seconds())

    async def used(self, key_fingerprint: str) -> int:
        now = self._clock.now()
        async with self._sm() as session:
            rows = await session.execute(
                select(RateReservation.reserved_at).where(RateReservation.key_fingerprint == key_fingerprint)
            )
            return sum(1 for (at,) in rows if as_utc(at) > now - self.window - self.margin)

    async def _try_reserve(self, fp: str, priority: Priority) -> timedelta | None:
        loop_locks = self._local_locks.setdefault(asyncio.get_running_loop(), {})
        lock = loop_locks.setdefault(fp, asyncio.Lock())
        async with lock:
            async with self._sm() as session, session.begin():
                if session.bind.dialect.name == "postgresql":
                    await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _lock_key(fp)})
                now = self._clock.now()
                horizon = now - self.window - self.margin
                await session.execute(
                    delete(RateReservation).where(
                        RateReservation.key_fingerprint == fp, RateReservation.reserved_at <= horizon
                    )
                )
                rows = (
                    await session.execute(
                        select(RateReservation.reserved_at)
                        .where(RateReservation.key_fingerprint == fp, RateReservation.reserved_at > horizon)
                        .order_by(RateReservation.reserved_at)
                    )
                ).scalars().all()
                cap = self.capacity(priority)
                if len(rows) < cap:
                    session.add(RateReservation(key_fingerprint=fp, reserved_at=now, priority=priority))
                    return None
                # The slot frees when the (n - cap + 1)-th oldest reservation leaves the window.
                frees_at = as_utc(rows[len(rows) - cap]) + self.window + self.margin
                return max(frees_at - now, timedelta(milliseconds=10))


def _lock_key(fp: str) -> int:
    # Signed 64-bit integer derived from the fingerprint.
    return int.from_bytes(hashlib.sha256(fp.encode()).digest()[:8], "big", signed=True)
