"""Tenant registry commands.

    python -m app.cli.tenants add --name demo-a --key-ref TMS_KEY_DEMO
    python -m app.cli.tenants list
    python -m app.cli.tenants register-webhook --name demo-a --public-base https://<public-host>
    python -m app.cli.tenants stats

The key stays in the named secret; only its SHA-256 fingerprint is stored. The webhook
path token is generated here, stored as a hash, and sent only to the TMS registration call.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import secrets
import sys
from urllib.parse import urlsplit

from sqlalchemy import func, select

from app.config import get_settings
from app.models import Conversation, NdrEvent, OpsAlert, Tenant
from app.secrets import KEY_REF_RE
from app.services import build_services
from app.tms.client import key_fingerprint


async def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--name", required=True)
    a.add_argument("--key-ref", required=True)
    sub.add_parser("list")
    sub.add_parser("stats")
    w = sub.add_parser("register-webhook")
    w.add_argument("--name", required=True)
    w.add_argument("--public-base", required=True)
    args = p.parse_args(argv)

    svc = build_services(get_settings())
    try:
        if args.cmd == "add":
            if not KEY_REF_RE.match(args.key_ref):
                raise SystemExit("--key-ref must look like TMS_KEY_<NAME>")
            fp = key_fingerprint(svc.keys.resolve(args.key_ref))
            async with svc.sessionmaker() as session, session.begin():
                session.add(Tenant(name=args.name, key_ref=args.key_ref, key_fingerprint=fp,
                                   data_source=svc.data_source, created_at=svc.clock.now()))
            print(f"tenant {args.name} added (key fingerprint {fp[:8]}…, data source {svc.data_source})")
        elif args.cmd == "list":
            async with svc.sessionmaker() as session:
                for t in (await session.execute(select(Tenant).order_by(Tenant.name))).scalars():
                    print(f"{t.name}\tid={t.id[:8]}\tkey_ref={t.key_ref}\tfp={t.key_fingerprint[:8]}"
                          f"\twebhook={'yes' if t.webhook_token_hash else 'no'}")
        elif args.cmd == "stats":
            async with svc.sessionmaker() as session:
                rows = await session.execute(
                    select(Tenant.name,
                           select(func.count()).where(NdrEvent.tenant_id == Tenant.id).scalar_subquery(),
                           select(func.count()).where(Conversation.tenant_id == Tenant.id).scalar_subquery(),
                           select(func.count()).where(OpsAlert.tenant_id == Tenant.id).scalar_subquery())
                    .order_by(Tenant.name))
                for name, events, convs, alerts in rows:
                    print(f"{name}\tevents={events}\tconversations={convs}\talerts={alerts}")
        elif args.cmd == "register-webhook":
            base = urlsplit(args.public_base)
            if base.scheme != "https" or not base.hostname:
                raise SystemExit("--public-base must be an https URL")
            token = secrets.token_urlsafe(32)
            async with svc.sessionmaker() as session, session.begin():
                tenant = (await session.execute(select(Tenant).where(Tenant.name == args.name))).scalar_one()
                tenant.webhook_token_hash = hashlib.sha256(token.encode()).hexdigest()
                key = svc.keys.resolve(tenant.key_ref)
            url = f"{args.public_base.rstrip('/')}/api/webhooks/tms/{token}"
            async with svc.tms_client_for_key(key) as client:
                status = await client.register_webhook(url)
            print(f"webhook registration HTTP {status} (token not printed)")
            return 0 if 200 <= status < 300 else 1
        return 0
    finally:
        await svc.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
