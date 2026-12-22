"""Shared per-key rate budget: 30 attempts in any rolling 60 s, per key, across workers."""
from __future__ import annotations

import asyncio
from datetime import timedelta

from app.tms.client import key_fingerprint
from app.tms.ratelimit import DbRateLimiter
from tests.conftest import KEY_A, KEY_B, Env


async def test_31_simultaneous_calls_31st_waits_other_key_unaffected(env: Env) -> None:
    t0 = env.clock.now()
    a = env.svc.tms_client(env.tenant_a)
    b = env.svc.tms_client(env.tenant_b)
    await asyncio.gather(*[a.get_pincode("411021") for _ in range(31)], b.get_pincode("411021"))
    calls_a = [c for c in env.tms.calls if c.tenant_key_fingerprint == key_fingerprint(KEY_A)[:12]]
    calls_b = [c for c in env.tms.calls if c.tenant_key_fingerprint == key_fingerprint(KEY_B)[:12]]
    assert len(calls_a) == 31 and len(calls_b) == 1
    at_t0 = [c for c in calls_a if c.at == t0]
    assert len(at_t0) == 30
    late = [c for c in calls_a if c.at > t0]
    assert len(late) == 1 and late[0].at - t0 >= timedelta(seconds=60)
    assert calls_b[0].at == t0  # different key kept its own capacity
    assert all(c.outcome != "throttled" for c in env.tms.calls)  # never tripped the server limit
    await a.aclose()
    await b.aclose()


async def test_background_reads_pause_near_limit_interactive_keeps_headroom(env: Env) -> None:
    t0 = env.clock.now()
    fp = key_fingerprint(KEY_A)
    limiter = env.svc.limiter
    for _ in range(limiter.capacity("background")):
        await limiter.acquire(fp, "background")
    assert env.clock.now() == t0
    for _ in range(limiter.reserve):
        await limiter.acquire(fp, "interactive")
    assert env.clock.now() == t0  # interactive used the reserved slots with no wait
    await limiter.acquire(fp, "background")
    assert env.clock.now() - t0 >= timedelta(seconds=60)


async def test_two_limiter_instances_share_one_budget(env: Env) -> None:
    """Simulates two workers: separate limiter objects, same database."""
    other = DbRateLimiter(env.svc.sessionmaker, env.clock, env.sleeper)
    fp = key_fingerprint(KEY_A)
    t0 = env.clock.now()
    await asyncio.gather(*[env.svc.limiter.acquire(fp, "interactive") for _ in range(20)],
                         *[other.acquire(fp, "interactive") for _ in range(20)])
    assert await env.svc.limiter.used(fp) <= 30
    assert env.clock.now() - t0 >= timedelta(seconds=60)  # the 10 excess waited for the window


async def test_retries_consume_budget(env: Env) -> None:
    from app.tms.fake import Fault

    env.tms.add_fault(Fault(method="GET", path="/v1/pincodes/411021", status=503, times=2))
    async with env.svc.tms_client(env.tenant_a) as c:
        await c.get_pincode("411021")
    assert await env.svc.limiter.used(key_fingerprint(KEY_A)) == 3
