"""Operator/demo commands for the operation ledger.

    python -m app.cli.ops reattempt --tenant sandbox-b --pick CUSTOMER_NOT_REACHABLE --slot afternoon \
        [--correct-to evening] [--simulate-lost-response]
    python -m app.cli.ops show --op <op-id-prefix>

``--simulate-lost-response`` is a labelled client-side transport fault: the real request is sent
and the TMS commits, then the client discards the response and reports a dropped connection.
No fault is injected into the hosted TMS.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.models import Conversation, Message, NdrEvent, Operation, Tenant, TimelineEvent
from app.rules import eligible_dates
from app.services import build_services


class LoseFirstWriteResponse(httpx.AsyncBaseTransport):
    """Client-side simulation of a lost response: send, let the server commit, drop the answer."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.armed = True

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self.inner.handle_async_request(request)
        if self.armed and request.method == "POST" and "/v1/shipments/" in request.url.path:
            self.armed = False
            await response.aread()
            await response.aclose()
            print("   [simulated] write response discarded after the TMS answered (client-side)")
            raise httpx.ReadError("simulated lost response", request=request)
        return response

    async def aclose(self) -> None:
        await self.inner.aclose()


async def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("reattempt")
    r.add_argument("--tenant", required=True)
    r.add_argument("--pick", default="CUSTOMER_NOT_REACHABLE", help="reason code of an untouched open NDR")
    r.add_argument("--slot", default="morning", choices=["morning", "afternoon", "evening"])
    r.add_argument("--correct-to", choices=["morning", "afternoon", "evening"])
    r.add_argument("--simulate-lost-response", action="store_true")
    s = sub.add_parser("show")
    s.add_argument("--op", required=True)
    args = p.parse_args(argv)

    settings = get_settings()
    svc = build_services(settings)
    if getattr(args, "simulate_lost_response", False):
        svc.tms_transport = LoseFirstWriteResponse(svc.tms_transport)
    try:
        if args.cmd == "show":
            return await _show(svc, args.op)
        async with svc.sessionmaker() as session:
            tenant = (await session.execute(select(Tenant).where(Tenant.name == args.tenant))).scalar_one()
            row = (await session.execute(
                select(Conversation.id, NdrEvent.awb).join(NdrEvent, NdrEvent.id == Conversation.ndr_event_id)
                .outerjoin(Operation, Operation.conversation_id == Conversation.id)
                .where(Conversation.tenant_id == tenant.id, Conversation.state == "OPEN",
                       NdrEvent.reason_code == args.pick, Operation.id.is_(None))
                .order_by(NdrEvent.ndr_id).limit(1))).first()
        if row is None:
            print("no untouched open conversation found")
            return 1
        conv_id, awb = row
        async with svc.tms_client(tenant) as c:
            before = await c.get_shipment(awb)
        print(f"conversation {conv_id[:8]}  awb …{awb[-4:]}  remote before: status={before.status} "
              f"next_attempt={before.next_attempt} timeline={len(before.timeline)}")
        booking = eligible_dates(svc.clock.now())[-1]
        v = await svc.operations.propose_reattempt(conv_id, booking, args.slot)
        print(f"proposal v{v.version}: {booking:%a %d %b} {args.slot}")
        if args.correct_to:
            v = await svc.operations.propose_reattempt(conv_id, booking, args.correct_to)
            print(f"correction -> proposal v{v.version}: {booking:%a %d %b} {args.correct_to}")
        op = await svc.operations.confirm(conv_id, v.version)
        print(f"confirmed v{v.version} -> operation {op.id[:8]} (Idempotency-Key = operation id)")
        op = await svc.operations.process(op.id)
        print(f"operation {op.id[:8]}: {op.status}  evidence={json.dumps(op.remote_evidence, default=str)}")
        async with svc.tms_client(tenant) as c:
            after = await c.get_shipment(awb)
        scheduled = sum(1 for e in after.timeline if e.event == "REATTEMPT_SCHEDULED") - \
            sum(1 for e in before.timeline if e.event == "REATTEMPT_SCHEDULED")
        print(f"remote after: status={after.status} next_attempt={after.next_attempt} "
              f"timeline={len(after.timeline)} new REATTEMPT_SCHEDULED={scheduled}")
        await _show(svc, op.id[:8])
        return 0 if op.status == "SUCCEEDED" else 2
    finally:
        await svc.engine.dispose()


async def _show(svc, prefix: str) -> int:
    async with svc.sessionmaker() as session:
        op = (await session.execute(select(Operation).where(Operation.id.like(f"{prefix}%")))).scalar_one()
        events = (await session.execute(select(TimelineEvent).where(TimelineEvent.conversation_id == op.conversation_id)
                                        .order_by(TimelineEvent.id))).scalars().all()
        msgs = (await session.execute(select(Message).where(Message.conversation_id == op.conversation_id)
                                      .order_by(Message.created_at))).scalars().all()
    print("timeline:")
    for e in events:
        print(f"  #{e.id} {e.created_at:%H:%M:%S} {e.actor:<9} {e.event_type:<20} {json.dumps(e.data, default=str)}")
    print("customer messages:")
    for m in msgs:
        print(f"  [{m.kind}] {m.protected_text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
