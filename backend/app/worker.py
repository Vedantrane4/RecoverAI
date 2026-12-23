"""Background worker. Shares the DB rate budget and the operation ledger with the API.

    python -m app.worker                 # loop: operations every --ops-interval s, NDR poll every --interval s
    python -m app.worker --once          # one NDR poll per tenant, print stats, exit
    python -m app.worker --ops-once      # restart recovery + all due operations and jobs once, print, exit

On start (and every cycle) expired operation leases are recovered, so a crash between a TMS
commit and recording its result is reconciled against the shipment timeline.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import time
from dataclasses import asdict

from sqlalchemy import select

from app.config import get_settings
from app.ingest import PollStats
from app.models import Tenant
from app.observability import configure_logging
from app.secrets import MissingSecret
from app.services import Services, build_services
from app.tms.errors import TMSAuthError

logger = logging.getLogger("recoverai.worker")


async def poll_all(svc: Services, tenant_names: list[str] | None = None) -> dict[str, PollStats | str]:
    async with svc.sessionmaker() as session:
        # Only configured tenants of this process's TMS. Evaluator tenants are never bulk-polled:
        # that would spend the evaluator's own rate budget on 2,000 records.
        query = select(Tenant).where(Tenant.kind == "configured", Tenant.data_source == svc.data_source) \
            .order_by(Tenant.name)
        if tenant_names:
            query = query.where(Tenant.name.in_(tenant_names))
        tenants = (await session.execute(query)).scalars().all()
    results: dict[str, PollStats | str] = {}
    for tenant in tenants:
        try:
            async with svc.tms_client(tenant) as client:
                results[tenant.name] = await svc.ingestion.poll(tenant, client)
        except MissingSecret:
            results[tenant.name] = "missing_key"
            logger.warning("tenant %s skipped: key not configured", tenant.id[:8])
        except TMSAuthError:
            results[tenant.name] = "auth_failed"
    return results


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--ops-once", action="store_true")
    parser.add_argument("--interval", type=float, default=300.0)
    parser.add_argument("--ops-interval", type=float, default=2.0)
    parser.add_argument("--no-poll", action="store_true", help="loop on operations only")
    parser.add_argument("--tenant", action="append")
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level)
    svc = build_services(settings)
    try:
        if args.ops_once:
            for op in await svc.operations.run_due():
                print(f"op {op.id[:8]} {op.status} reason={op.review_reason} attempts={op.attempts}")
            for job_type, status, result in await svc.safety.run_due():
                print(f"job {job_type} {status} {result}")
            return 0
        if args.once:
            for name, stats in (await poll_all(svc, args.tenant)).items():
                print(name, asdict(stats) if isinstance(stats, PollStats) else stats)
            return 0
        logger.info("worker %s started", svc.worker_id)
        last_poll = float("-inf")
        while True:
            try:
                await svc.operations.run_due()
                await svc.safety.run_due()  # reminders, silent handoffs, TMS opt-out sync
                if not args.no_poll and time.monotonic() - last_poll >= args.interval:
                    last_poll = time.monotonic()
                    for name, stats in (await poll_all(svc, args.tenant)).items():
                        logger.info("poll %s %s", name, asdict(stats) if isinstance(stats, PollStats) else stats)
            except Exception as exc:  # noqa: BLE001 - keep the loop alive; never log details
                logger.error("worker cycle failed: %s", type(exc).__name__)
                await asyncio.sleep(min(args.interval, 30.0))
                continue
            await asyncio.sleep(args.ops_interval)
    finally:
        await svc.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
