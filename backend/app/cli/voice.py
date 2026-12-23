"""Manual voice test (bonus). Dry run by default: prints the spoken text and the destination, calls nothing.

    python -m app.cli.voice check                         # Twilio credentials, trial number and verified test phone
    python -m app.cli.voice demo --language hi            # dry run
    python -m app.cli.voice demo --language hi --call-my-test-number   # ONE real call to VOICE_TEST_TO_NUMBER

Settings are read from the environment or the git-ignored .env. The call goes only to VOICE_TEST_TO_NUMBER.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import re
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from app.voice import VoiceDialer, twiml

ENV = Path(__file__).resolve().parents[3] / ".env"


def _env() -> dict[str, str]:
    import os

    values = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8-sig").splitlines():
            m = re.match(r"^([A-Z_]+)=(.*)$", line.strip())
            if m:
                values[m.group(1)] = m.group(2).strip()
    values.update({k: v for k, v in os.environ.items() if k.startswith(("TWILIO_", "VOICE_"))})
    return values


def _mask(number: str) -> str:
    return number[:3] + "•" * max(0, len(number) - 6) + number[-3:] if number else "(not set)"


def main(argv: list[str]) -> int:
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    d = sub.add_parser("demo")
    d.add_argument("--language", choices=["en", "hinglish", "hi", "ta"], default="en")
    d.add_argument("--call-my-test-number", action="store_true")
    args = p.parse_args(argv)
    env = _env()
    sid, token = env.get("TWILIO_ACCOUNT_SID", ""), env.get("TWILIO_AUTH_TOKEN", "")
    frm, to = env.get("TWILIO_FROM_NUMBER", ""), env.get("VOICE_TEST_TO_NUMBER", "")

    if args.cmd == "check":
        if not (sid and token):
            print("TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN not set")
            return 1
        auth = {"Authorization": "Basic " + base64.b64encode(f"{sid}:{token}".encode()).decode()}

        def get(path: str) -> dict:
            url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/{path}"
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=auth), timeout=20))

        acct = get(".json")
        owned = [n["phone_number"] for n in get("IncomingPhoneNumbers.json")["incoming_phone_numbers"]]
        verified = [n["phone_number"] for n in get("OutgoingCallerIds.json")["outgoing_caller_ids"]]
        print(f"account: {acct.get('type')} / {acct.get('status')}")
        print(f"TWILIO_FROM_NUMBER {_mask(frm)} owned by this account: {frm in owned} ({len(owned)} number(s))")
        print(f"VOICE_TEST_TO_NUMBER {_mask(to)} verified on this account: {to in verified} ({len(verified)} verified)")
        return 0 if frm in owned and to in verified else 1

    conv = SimpleNamespace(language=args.language)
    event = SimpleNamespace(brand="RecoverAI demo", awb="DEMO0000004321")
    xml = twiml(conv, event)
    print(f"destination: {_mask(to)} (VOICE_TEST_TO_NUMBER only)  from: {_mask(frm)}")
    print(f"spoken (TwiML): {xml}")
    if not args.call_my_test_number:
        print("dry run: no call placed. Add --call-my-test-number to place ONE real call to the test number.")
        return 0
    if not (sid and token and frm and to):
        print("Twilio settings incomplete; no call placed.")
        return 1
    dialer = VoiceDialer(account_sid=sid, auth_token=token, from_number=frm, test_to_number=to)
    call_sid = asyncio.run(dialer.place(xml))
    print(f"call placed to the test number (ref …{call_sid[-6:]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
