"""Create desk operators. The password is read from OPERATOR_PASSWORD or prompted; never printed.

    python -m app.cli.operators add --username fatima --name "Fatima" --role admin --tenants "*"
    python -m app.cli.operators add --username desk2 --name "Desk 2" --tenants <tenant-id>,<tenant-id>
    python -m app.cli.operators list
    python -m app.cli.operators set-role --username reviewer --role viewer   # viewer = read-only demo login
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import re
import sys

from sqlalchemy import delete, select

from app.config import get_settings
from app.models import Operator, OperatorSession
from app.ops import hash_password
from app.services import build_services


async def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--username", required=True)
    a.add_argument("--name", required=True)
    a.add_argument("--role", choices=["viewer", "operator", "admin"], default="operator",
                   help="viewer = read-only (safe to publish as a demo login)")
    a.add_argument("--tenants", default="*", help='"*" or comma-separated tenant ids')
    sub.add_parser("list")
    sr = sub.add_parser("set-role")
    sr.add_argument("--username", required=True)
    sr.add_argument("--role", choices=["viewer", "operator", "admin"], required=True)
    args = p.parse_args(argv)
    svc = build_services(get_settings())
    try:
        if args.cmd == "list":
            async with svc.sessionmaker() as s:
                for o in (await s.execute(select(Operator).order_by(Operator.username))).scalars():
                    print(f"{o.username}\t{o.role}\ttenants={','.join(o.tenant_ids)}")
            return 0
        if args.cmd == "set-role":
            async with svc.sessionmaker() as s, s.begin():
                op = (await s.execute(select(Operator).where(Operator.username == args.username))).scalar_one_or_none()
                if op is None:
                    raise SystemExit(f"no operator named {args.username}")
                op.role = args.role
                # End existing sign-ins so the new role applies immediately.
                await s.execute(delete(OperatorSession).where(OperatorSession.operator_id == op.id))
            print(f"operator {args.username} is now {args.role}")
            return 0
        if not re.fullmatch(r"[a-z0-9_.-]{2,64}", args.username):
            raise SystemExit("username: lowercase letters, digits, . _ - only")
        password = os.environ.get("OPERATOR_PASSWORD") or getpass.getpass("Password: ")
        if len(password) < 10:
            raise SystemExit("password must be at least 10 characters")
        tenants = ["*"] if args.tenants.strip() == "*" else [t.strip() for t in args.tenants.split(",") if t.strip()]
        async with svc.sessionmaker() as s, s.begin():
            s.add(Operator(username=args.username, display_name=args.name, password_hash=hash_password(password),
                           role=args.role, tenant_ids=tenants, created_at=svc.clock.now()))
        print(f"operator {args.username} added ({args.role}, tenants={','.join(tenants)})")
        return 0
    finally:
        await svc.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
