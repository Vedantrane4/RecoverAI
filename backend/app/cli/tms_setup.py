"""Explicit live setup and inspection against the sandbox TMS. Never runs at app start.

    python -m app.cli.tms_setup create-tenant --name <unique> --env-var TMS_KEY_DEMO
    python -m app.cli.tms_setup create-ndr --env-var TMS_KEY_DEMO --reason CUSTOMER_NOT_REACHABLE --language hi
    python -m app.cli.tms_setup inspect --env-var TMS_KEY_DEMO

Keys are written to the git-ignored repo-root ``.env`` and never printed. Responses are
printed as redacted shapes: field names and types, with values shown only for a small
allowlist of non-personal enum fields.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings
from app.tms.destinations import build_tms_url, path_segment

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
_ENV_NAME = re.compile(r"^TMS_KEY_[A-Z0-9_]{1,40}$")
SHOW_VALUES = {
    "status", "reason_code", "language", "preferred_language", "next_page", "page", "per_page",
    "total", "serviceable", "event", "type", "slot", "mode", "action", "error", "code", "count",
    "payment_mode", "attempt_count", "brand", "date", "opted_out", "replayed", "idempotent",
}


def redact(value: Any, key: str = "", depth: int = 0) -> Any:
    if depth > 6:
        return "<…>"
    if isinstance(value, dict):
        return {k: redact(v, k, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(value[0], key, depth + 1), f"<{len(value)} items>"] if value else []
    if value is None or isinstance(value, bool):
        return value
    if key in SHOW_VALUES and isinstance(value, (str, int, float)) and len(str(value)) <= 40:
        return value
    if isinstance(value, str):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}([T ][\d:.]+)?(Z|[+-]\d{2}:?\d{2})?", value):
            return f"<datetime-like {_shape_of_time(value)}>"
        return f"<str len={len(value)}>"
    return f"<{type(value).__name__}>"


def _shape_of_time(value: str) -> str:
    return re.sub(r"\d", "9", value)


def _read_env_key(name: str) -> str:
    if name in os.environ:
        return os.environ[name]
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf8").splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip()
    raise SystemExit(f"{name} not found in environment or .env")


def _write_env_key(name: str, value: str) -> None:
    existing = ENV_FILE.read_text(encoding="utf8") if ENV_FILE.exists() else ""
    if re.search(rf"^{re.escape(name)}=", existing, flags=re.M):
        raise SystemExit(f"{name} already exists in .env; refusing to overwrite")
    with ENV_FILE.open("a", encoding="utf8") as fh:
        if existing and not existing.endswith("\n"):
            fh.write("\n")
        fh.write(f"{name}={value}\n")


def _find_key(body: Any) -> str | None:
    if isinstance(body, dict):
        for k, v in body.items():
            if isinstance(v, str) and re.search(r"(api_?key|token|^key$)", k, flags=re.I):
                return v
        for v in body.values():
            found = _find_key(v)
            if found:
                return found
    return None


def _print(label: str, response: httpx.Response) -> Any:
    try:
        body = response.json()
    except ValueError:
        body = None
    print(f"\n== {label}: HTTP {response.status_code}")
    retry_after = response.headers.get("retry-after")
    if retry_after:
        print(f"   Retry-After: {retry_after}")
    print("  ", redact(body))
    return body


async def _request(client: httpx.AsyncClient, base: str, method: str, path: str, **kw: Any) -> httpx.Response:
    for attempt in range(4):
        r = await client.request(method, build_tms_url(base, path), **kw)
        if r.status_code == 429:
            await asyncio.sleep(min(60.0, float(r.headers.get("retry-after", "5"))))
            continue
        if r.status_code >= 500 and method == "GET":
            await asyncio.sleep(1.5 * (attempt + 1))
            continue
        return r
    return r


async def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-tenant")
    c.add_argument("--name", required=True)
    c.add_argument("--env-var", required=True)
    n = sub.add_parser("create-ndr")
    n.add_argument("--env-var", required=True)
    n.add_argument("--reason", required=True)
    n.add_argument("--language", default="en")
    n.add_argument("--customer-name", default="Synthetic Tester")
    n.add_argument("--awb", help="request a specific AWB (undocumented; the sandbox may ignore it)")
    i = sub.add_parser("inspect")
    i.add_argument("--env-var", required=True)
    pw = sub.add_parser("probe-write", help="one reattempt write + idempotency replay probes on a sandbox AWB")
    pw.add_argument("--env-var", required=True)
    pw.add_argument("--awb", required=True)
    pa = sub.add_parser("probe-actions", help="one address / payment-mode / rto write on sandbox AWBs")
    pa.add_argument("--env-var", required=True)
    lk = sub.add_parser("lookup-awb", help="count NDRs visible to this key for an AWB")
    lk.add_argument("--env-var", required=True)
    lk.add_argument("--awb", required=True)
    args = p.parse_args(argv)

    if not _ENV_NAME.match(args.env_var):
        raise SystemExit("--env-var must look like TMS_KEY_<NAME>")
    base = Settings().tms_base_url  # allowlist-validated
    async with httpx.AsyncClient(timeout=15.0) as client:
        if args.cmd == "create-tenant":
            r = await _request(client, base, "POST", "/v1/sandbox/tenants", json={"name": args.name})
            body = _print("POST /v1/sandbox/tenants", r)
            key = _find_key(body) if r.is_success else None
            if not key:
                print("No key found in response; nothing written.", file=sys.stderr)
                return 1
            _write_env_key(args.env_var, key)
            print(f"\nKey stored in .env as {args.env_var} (not printed).")
            return 0

        headers = {"Authorization": f"Bearer {_read_env_key(args.env_var)}"}
        if args.cmd == "create-ndr":
            payload = {"reason_code": args.reason, "language": args.language, "customer_name": args.customer_name}
            if args.awb:
                payload["awb"] = args.awb
            r = await _request(client, base, "POST", "/v1/sandbox/ndr", headers=headers, json=payload)
            body = _print("POST /v1/sandbox/ndr", r)
            if args.awb and isinstance(body, dict):
                print(f"   requested AWB honoured: {body.get('awb') == args.awb}")
            return 0 if r.is_success else 1

        if args.cmd == "probe-actions":
            return await _probe_actions(client, base, headers)

        if args.cmd == "probe-write":
            return await _probe_write(client, base, headers, args.awb)

        if args.cmd == "lookup-awb":
            r = await _request(client, base, "GET", "/v1/ndr", headers=headers, params={"awb": args.awb})
            rows = _first_list(r.json()) if r.is_success else []
            print(f"GET /v1/ndr?awb=<awb> -> HTTP {r.status_code}, visible records: {len(rows)}")
            return 0

        r = await _request(client, base, "GET", "/v1/ndr", headers=headers,
                           params={"status": "open", "page": 1, "per_page": 2})
        body = _print("GET /v1/ndr?status=open&page=1&per_page=2", r)
        items = _first_list(body)
        r = await _request(client, base, "GET", "/v1/ndr", headers=headers,
                           params={"status": "closed", "page": 1, "per_page": 2})
        _print("GET /v1/ndr?status=closed&page=1&per_page=2", r)
        if items:
            first = items[0]
            awb = first.get("awb") or first.get("awb_number")
            if awb:
                _print("GET /v1/ndr?awb=<awb>", await _request(
                    client, base, "GET", "/v1/ndr", headers=headers, params={"awb": awb}))
                _print("GET /v1/shipments/<awb>", await _request(
                    client, base, "GET", "/v1/shipments/" + path_segment(str(awb)), headers=headers))
        for pin in ("110001", "411021", "000000"):
            _print(f"GET /v1/pincodes/{pin}", await _request(client, base, "GET", f"/v1/pincodes/{pin}", headers=headers))
        _print("GET /v1/pincodes/41102 (5 digits)",
               await _request(client, base, "GET", "/v1/pincodes/41102", headers=headers))
        _print("GET /v1/ndr with bad key", await _request(
            client, base, "GET", "/v1/ndr", headers={"Authorization": "Bearer invalid-key-probe"}))
    return 0


async def _probe_write(client: httpx.AsyncClient, base: str, headers: dict, awb: str) -> int:
    import uuid
    from datetime import datetime, timedelta

    from app.clock import IST

    today = datetime.now(IST).date()
    valid = next(today + timedelta(days=d) for d in (2, 1, 3) if (today + timedelta(days=d)).weekday() != 6)
    too_far = today + timedelta(days=4)
    sunday = today + timedelta(days=(6 - today.weekday()) % 7 or 7)
    shipment = "/v1/shipments/" + path_segment(awb)
    print(f"IST today {today} ({today:%a}); valid {valid} ({valid:%a}); +4 {too_far}; next Sunday {sunday}")

    _print("GET shipment (before)", await _request(client, base, "GET", shipment, headers=headers))
    key1 = str(uuid.uuid4())
    body1 = {"date": valid.isoformat(), "slot": "afternoon", "note": "Customer confirmed"}
    _print("POST reattempt (key1, body1)", await _request(
        client, base, "POST", shipment + "/reattempt", headers={**headers, "Idempotency-Key": key1}, json=body1))
    _print("GET shipment (after first write)", await _request(client, base, "GET", shipment, headers=headers))
    _print("POST reattempt replay (key1, same body1)", await _request(
        client, base, "POST", shipment + "/reattempt", headers={**headers, "Idempotency-Key": key1}, json=body1))
    _print("POST reattempt (key1, DIFFERENT body: evening)", await _request(
        client, base, "POST", shipment + "/reattempt", headers={**headers, "Idempotency-Key": key1},
        json={**body1, "slot": "evening"}))
    _print("POST reattempt +4 days (new key)", await _request(
        client, base, "POST", shipment + "/reattempt", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
        json={**body1, "date": too_far.isoformat()}))
    _print("POST reattempt Sunday (new key)", await _request(
        client, base, "POST", shipment + "/reattempt", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
        json={**body1, "date": sunday.isoformat()}))
    _print("POST reattempt bad slot (new key)", await _request(
        client, base, "POST", shipment + "/reattempt", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
        json={**body1, "slot": "night"}))
    _print("GET shipment (final)", await _request(client, base, "GET", shipment, headers=headers))
    return 0


async def _probe_actions(client: httpx.AsyncClient, base: str, headers: dict) -> int:
    """One synthetic write of each P4 action on three different sandbox AWBs, plus replay probes."""
    import uuid

    r = await _request(client, base, "GET", "/v1/ndr", headers=headers, params={"status": "open", "page": 4, "per_page": 10})
    awbs = [x["awb"] for x in _first_list(r.json())][:3]
    probes = [
        ("address", {"line1": "Flat 8, Lake Road", "landmark": "Near the library", "city": "Pune", "pincode": "411021"}),
        ("payment-mode", {"mode": "prepaid"}),
        ("rto", {"reason": "Customer confirmed refusal"}),
    ]
    for awb, (action, body) in zip(awbs, probes):
        path = "/v1/shipments/" + path_segment(awb)
        before = (await _request(client, base, "GET", path, headers=headers)).json()
        key = str(uuid.uuid4())
        _print(f"POST {action}", await _request(client, base, "POST", f"{path}/{action}",
                                               headers={**headers, "Idempotency-Key": key}, json=body))
        _print(f"POST {action} replay (same key)", await _request(client, base, "POST", f"{path}/{action}",
                                                                   headers={**headers, "Idempotency-Key": key}, json=body))
        after = (await _request(client, base, "GET", path, headers=headers)).json()
        new = after.get("timeline", [])[len(before.get("timeline", [])):]
        print(f"   new timeline events: {[e.get('event') for e in new]}  detail lengths: {[len(e.get('detail') or '') for e in new]}")
        if action != "address":
            print(f"   details (no personal data in these actions): {[e.get('detail') for e in new]}")
        print(f"   state after: status={after.get('status')} payment_mode={after.get('payment_mode')} "
              f"payment_link={'set' if after.get('payment_link') else after.get('payment_link')} "
              f"address_fields={sorted((after.get('address') or {}).keys())} "
              f"address_matches_sent={(after.get('address') == body) if action == 'address' else 'n/a'}")
    rej = await _request(client, base, "POST", "/v1/shipments/" + path_segment(awbs[0]) + "/address",
                         headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
                         json={"line1": "X", "landmark": "Y", "city": "Z", "pincode": "110001"})
    _print("POST address with an unserviceable PIN", rej)
    rej = await _request(client, base, "POST", "/v1/shipments/" + path_segment(awbs[0]) + "/address",
                         headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"line1": "X", "pincode": "411021"})
    _print("POST address with missing keys", rej)
    rej = await _request(client, base, "POST", "/v1/shipments/" + path_segment(awbs[1]) + "/payment-mode",
                         headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"mode": "cod"})
    _print("POST payment-mode cod", rej)
    rej = await _request(client, base, "POST", "/v1/shipments/" + path_segment(awbs[2]) + "/rto",
                         headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"reason": "Changed mind"})
    _print("POST rto other reason (already RTO)", rej)
    return 0


def _first_list(body: Any) -> list[dict]:
    if isinstance(body, list):
        return [x for x in body if isinstance(x, dict)]
    if isinstance(body, dict):
        for v in body.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return []


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
