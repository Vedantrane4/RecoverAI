"""Issue an expiring customer chat link for a conversation.

    python -m app.cli.chat link --conversation <id-prefix> [--base http://127.0.0.1:8080]
    python -m app.cli.chat link --eval-session <evaluator conversation_id>

Prints the link only. The link carries an opaque token, never the TMS key or the AWB.
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import select

from app.config import get_settings
from app.models import Conversation
from app.services import build_services


async def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    link = sub.add_parser("link")
    group = link.add_mutually_exclusive_group(required=True)
    group.add_argument("--conversation")
    group.add_argument("--eval-session")
    link.add_argument("--base", default="http://127.0.0.1:8080")
    args = p.parse_args(argv)
    svc = build_services(get_settings())
    try:
        if args.eval_session:
            conv_id = await svc.chat.resolve(args.eval_session, "eval")
        else:
            async with svc.sessionmaker() as s:
                conv_id = (await s.execute(select(Conversation.id).where(
                    Conversation.id.like(f"{args.conversation}%")))).scalar_one()
        await svc.chat.ensure_opening(conv_id)
        token = await svc.chat.create_session(conv_id, "web")
        print(f"{args.base.rstrip('/')}/c/{token}")
        return 0
    finally:
        await svc.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
