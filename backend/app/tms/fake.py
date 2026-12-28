"""Controllable in-process fake TMS for CI, fault tests and offline replay.

Exposed as an ``httpx.MockTransport`` so the real client code path runs without network.
Response shapes follow the sandbox (confirmed 2026-12-21, see docs/tms-contract.md).

Fault controls (test-only):
* ``add_fault(Fault(...))``: return a status (e.g. 500, 429 + Retry-After) or raise a
  transport error for matching requests, a bounded number of times.
* ``Fault(..., commit_then_drop=True)``: apply a write, then drop the response
  (the lost-response case).
* ``next_page_override``: force a repeated or backwards ``next_page``.
* ``enforce_rate_limit``: answer 429 if a key exceeds 30 requests in a rolling 60 s.
* Server-side idempotency (confirmed against the sandbox): a reused key returns the first
  response with no new effect, even if the body differs.
* Reattempt validation as the sandbox: IST today..+3, no Sunday (422 BAD_DATE), slot enum
  (422 BAD_SLOT). Timeline event ``REATTEMPT_SCHEDULED`` with detail ``"<date> <slot>: <note>"``.
* ``timeline_lag``: hide recent timeline events from readers (delayed visibility).

Data is synthetic only. Never seed it from the private pilot pack.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

import httpx

from app.clock import Clock, SystemClock


@dataclass
class RecordedCall:
    method: str
    path: str
    query: dict[str, str]
    idempotency_key: str | None
    body: Any
    tenant_key_fingerprint: str
    at: datetime
    outcome: str = "ok"
    hang_seconds: float = 0.0


@dataclass
class Fault:
    method: str = "GET"
    path: str | re.Pattern = ""
    query: dict[str, str] = field(default_factory=dict)
    status: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    raise_error: type[Exception] | None = None
    commit_then_drop: bool = False
    # Real HTTP fake server only: commit, then hold the response this long (lets a test kill the client).
    hang_seconds: float = 0.0
    times: int = 1

    def matches(self, request: httpx.Request) -> bool:
        if self.times <= 0 or request.method != self.method:
            return False
        path = request.url.path
        ok = bool(self.path.fullmatch(path)) if isinstance(self.path, re.Pattern) else (not self.path or self.path == path)
        return ok and all(request.url.params.get(k) == v for k, v in self.query.items())


@dataclass
class FakeTenant:
    ndrs: list[dict[str, Any]] = field(default_factory=list)
    shipments: dict[str, dict[str, Any]] = field(default_factory=dict)
    idempotency: dict[str, tuple[str, int, Any]] = field(default_factory=dict)
    webhooks: list[str] = field(default_factory=list)


_WRITE_SUFFIXES = {"reattempt", "address", "payment-mode", "rto", "opt-out"}
_EVENT_NAMES = {  # all confirmed against the sandbox
    "reattempt": "REATTEMPT_SCHEDULED", "address": "ADDRESS_UPDATED", "payment-mode": "PAYMENT_LINK_SENT",
    "rto": "RTO_CONFIRMED", "opt-out": "CUSTOMER_OPTED_OUT",
}


class FakeTMS:
    def __init__(self, *, clock: Clock | None = None, serviceable_pincodes: set[str] | None = None,
                 per_page_max: int = 50, enforce_rate_limit: bool = False, serviceable_all: bool = False) -> None:
        self.clock = clock or SystemClock()
        self.tenants: dict[str, FakeTenant] = {}
        # serviceable_all: every syntactically valid PIN is serviceable (the playbook's "stubbed serviceable
        # result" for replay), so serviceability never depends on labels.
        self.serviceable_pincodes = _AllPins() if serviceable_all else set(serviceable_pincodes or ())
        self.per_page_max = per_page_max
        self.enforce_rate_limit = enforce_rate_limit
        self.calls: list[RecordedCall] = []
        self.faults: list[Fault] = []
        self.next_page_override: Callable[[int, int | None], int | None] | None = None
        self.timeline_lag: timedelta | None = None
        # Called after a committed write: (api_key, awb, action). Simulates a competing update.
        self.post_commit_hook: Callable[[str, str, str], None] | None = None
        # Called after any answered request: (request, response). Test-only observation/injection.
        self.after_response_hook: Callable[[httpx.Request, httpx.Response], None] | None = None
        self.on_list_page: Callable[[str, int], None] | None = None

    # ---- setup helpers (test-only) -------------------------------------------------
    def tenant(self, api_key: str) -> FakeTenant:
        return self.tenants.setdefault(api_key, FakeTenant())

    def add_fault(self, fault: Fault) -> Fault:
        self.faults.append(fault)
        return fault

    def writes(self, outcome: str | None = None) -> list[RecordedCall]:
        return [c for c in self.calls if c.method == "POST" and (outcome is None or c.outcome == outcome)]

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    # ---- request handling ----------------------------------------------------------
    def _handle(self, request: httpx.Request) -> httpx.Response:
        response = self._handle_inner(request)
        if self.after_response_hook:
            self.after_response_hook(request, response)
        return response

    def _handle_inner(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        key = auth[7:] if auth.startswith("Bearer ") else ""
        body: Any = None
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                return _error(400, "INVALID_JSON")
        call = RecordedCall(request.method, request.url.path, dict(request.url.params),
                            request.headers.get("idempotency-key"), body, _fingerprint(key), self.clock.now())
        self.calls.append(call)

        if self.enforce_rate_limit and key:
            window_start = call.at - timedelta(seconds=60)
            recent = [c for c in self.calls if c.tenant_key_fingerprint == call.tenant_key_fingerprint
                      and c.at > window_start and c.outcome != "throttled"]
            if len(recent) > 30:
                call.outcome = "throttled"
                return httpx.Response(429, headers={"Retry-After": "60"}, json={"error": {"code": "RATE_LIMITED"}})

        fault = next((f for f in self.faults if f.matches(request)), None)
        if fault and not fault.commit_then_drop:
            fault.times -= 1
            call.outcome = "fault"
            if fault.raise_error is not None:
                raise fault.raise_error("injected fault", request=request)
            return httpx.Response(fault.status or 500, headers=fault.headers, json={"error": {"code": "INJECTED"}})

        if key not in self.tenants:
            call.outcome = "unauthorized"
            return _error(401, "UNAUTHORIZED")
        response = self._route(self.tenants[key], request, body, call)
        if call.outcome == "committed" and self.post_commit_hook:
            m = re.fullmatch(r"/v1/shipments/([^/]+)/([a-z\-]+)", request.url.path)
            if m:
                self.post_commit_hook(key, m.group(1), m.group(2))
        if fault and fault.commit_then_drop:
            fault.times -= 1
            committed = call.outcome == "committed"
            call.outcome = "committed_then_dropped" if committed else call.outcome
            if fault.hang_seconds:
                call.hang_seconds = fault.hang_seconds
                return response
            raise httpx.ReadError("injected: response lost after commit", request=request)
        return response

    def _route(self, tenant: FakeTenant, request: httpx.Request, body: Any, call: RecordedCall) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/v1/ndr":
            return self._list_ndr(tenant, request)
        if request.method == "GET" and (m := re.fullmatch(r"/v1/pincodes/([^/]+)", path)):
            pin = m.group(1)
            valid = bool(re.fullmatch(r"[0-9]{6}", pin))
            return httpx.Response(200, json={"pincode": pin, "valid": valid,
                                             "serviceable": valid and pin in self.serviceable_pincodes})
        if request.method == "GET" and (m := re.fullmatch(r"/v1/shipments/([^/]+)", path)):
            shipment = tenant.shipments.get(m.group(1))
            if not shipment:
                return _error(404, "NOT_FOUND")
            if self.timeline_lag:
                # Delayed visibility: recent events are not yet visible to readers.
                cutoff = (self.clock.now() - self.timeline_lag).isoformat(timespec="milliseconds").replace("+00:00", "Z")
                shipment = dict(shipment, timeline=[e for e in shipment.get("timeline", [])
                                                    if (e.get("at") or "") <= cutoff])
            return httpx.Response(200, json=shipment)
        if request.method == "POST" and path == "/v1/sandbox/ndr":  # sandbox helper: one fresh synthetic NDR
            if not isinstance(body, dict) or not isinstance(body.get("reason_code"), str):
                return _error(422, "INVALID_REASON")
            n = len(tenant.ndrs) + 1
            ndr = synthetic_ndr(900000 + n, reason=body["reason_code"], language=body.get("language"))
            ndr["customer"]["name"] = str(body.get("customer_name") or ndr["customer"]["name"])
            tenant.ndrs.append(ndr)
            tenant.shipments[ndr["awb"]] = {
                "awb": ndr["awb"], "brand": ndr["brand"], "status": "NDR", "payment_mode": ndr["payment_mode"],
                "cod_amount": ndr["cod_amount"], "address": dict(ndr["address"]), "next_attempt": None,
                "opted_out": False, "timeline": [{"at": ndr["attempted_at"], "event": "DELIVERY_FAILED",
                                                  "detail": "synthetic failed attempt"}]}
            return httpx.Response(201, json={k: v for k, v in ndr.items() if k != "status"})
        if request.method == "POST" and path == "/v1/webhooks":
            if not isinstance(body, dict) or not isinstance(body.get("url"), str):
                return _error(422, "INVALID_URL")
            tenant.webhooks.append(body["url"])
            return httpx.Response(201, json={"url": body["url"], "events": ["ndr.created"]})
        if request.method == "POST" and (m := re.fullmatch(r"/v1/shipments/([^/]+)/([a-z\-]+)", path)):
            return self._write(tenant, m.group(1), m.group(2), body, request, call)
        return _error(404, "NOT_FOUND")

    def _write(self, tenant: FakeTenant, awb: str, action: str, body: Any, request: httpx.Request,
               call: RecordedCall) -> httpx.Response:
        if action not in _WRITE_SUFFIXES:
            return _error(404, "NOT_FOUND")
        shipment = tenant.shipments.get(awb)
        if shipment is None:
            return _error(404, "NOT_FOUND")
        idem = request.headers.get("idempotency-key")
        if idem and idem in tenant.idempotency:
            # Sandbox behaviour (confirmed 2026-12-21): a reused key returns the first response
            # with no new effect, even when the body differs.
            _, status, payload = tenant.idempotency[idem]
            call.outcome = "replayed"
            return httpx.Response(status, json=payload)
        if shipment.get("opted_out") and action != "opt-out":
            call.outcome = "rejected"
            return _error(409, "OPTED_OUT")  # sandbox: no mutation after opt-out
        error = {"reattempt": self._validate_reattempt, "address": self._validate_address,
                 "payment-mode": self._validate_mode}.get(action, lambda b: None)(body)
        if error:
            call.outcome = "rejected"
            return _error(422, error)
        if action == "reattempt":
            detail = f"{body.get('date')} {body.get('slot')}: {body.get('note', '')}"
        elif action == "address":
            detail = f"{body.get('line1')}, {body.get('pincode')}"
        elif action == "payment-mode":
            detail = f"https://pay.fake-tms.invalid/{awb}"  # synthetic; the real TMS generates its own link
        elif action == "rto":
            detail = str((body or {}).get("reason", ""))
        else:
            detail = ""
        shipment.setdefault("timeline", []).append(
            {"at": self.clock.now().isoformat(timespec="milliseconds").replace("+00:00", "Z"),
             "event": _EVENT_NAMES[action], "detail": detail})
        if action == "reattempt":
            shipment["next_attempt"] = {"date": body.get("date"), "slot": body.get("slot")}
            shipment["status"] = "REATTEMPT_SCHEDULED"
        elif action == "opt-out":
            shipment["opted_out"] = True
        elif action == "payment-mode":
            shipment["payment_mode"] = "PREPAID_PENDING"
            shipment["payment_link"] = detail
        elif action == "address":
            shipment["address"] = {k: body[k] for k in ("line1", "landmark", "city", "pincode")}
        elif action == "rto":
            shipment["status"] = "RTO_CONFIRMED"
        call.outcome = "committed"
        # Sandbox success body: a shipment summary.
        payload = {"awb": awb, "status": shipment.get("status"), "next_attempt": shipment.get("next_attempt"),
                   "address": shipment.get("address"), "payment_mode": shipment.get("payment_mode"),
                   "payment_link": shipment.get("payment_link"), "opted_out": shipment.get("opted_out", False)}
        if idem:
            tenant.idempotency[idem] = ("", 200, payload)
        return httpx.Response(200, json=payload)

    def _validate_address(self, body: Any) -> str | None:
        keys = ("line1", "landmark", "city", "pincode")
        if not isinstance(body, dict) or any(not str(body.get(k) or "").strip() for k in keys):
            return "BAD_ADDRESS"
        if not re.fullmatch(r"[0-9]{6}", str(body["pincode"])) or body["pincode"] not in self.serviceable_pincodes:
            return "NOT_SERVICEABLE"
        return None

    @staticmethod
    def _validate_mode(body: Any) -> str | None:
        return None if isinstance(body, dict) and body.get("mode") == "prepaid" else "BAD_MODE"

    def _validate_reattempt(self, body: Any) -> str | None:
        from datetime import date as _date

        from app.clock import to_ist

        if not isinstance(body, dict) or body.get("slot") not in {"morning", "afternoon", "evening"}:
            return "BAD_SLOT"
        try:
            wanted = _date.fromisoformat(str(body.get("date")))
        except ValueError:
            return "BAD_DATE"
        today = to_ist(self.clock.now()).date()
        if not (today <= wanted <= today + timedelta(days=3)) or wanted.weekday() == 6:
            return "BAD_DATE"
        return None

    def apply_direct_reattempt(self, api_key: str, awb: str, date: str, slot: str, note: str) -> None:
        """Simulate a change made at the TMS by someone else (e.g. an operator), not through our client."""
        shipment = self.tenant(api_key).shipments[awb]
        shipment.setdefault("timeline", []).append(
            {"at": self.clock.now().isoformat(timespec="milliseconds").replace("+00:00", "Z"),
             "event": "REATTEMPT_SCHEDULED", "detail": f"{date} {slot}: {note}"})
        shipment["next_attempt"] = {"date": date, "slot": slot}
        shipment["status"] = "REATTEMPT_SCHEDULED"

    def committed_effects(self, api_key: str, awb: str, event: str = "REATTEMPT_SCHEDULED") -> int:
        """Remote side effects: timeline entries of ``event`` on one shipment."""
        shipment = self.tenant(api_key).shipments.get(awb) or {}
        return sum(1 for e in shipment.get("timeline", []) if e.get("event") == event)

    def seed_shipment_from_ndr(self, api_key: str, ndr: dict[str, Any]) -> dict[str, Any]:
        shipment = {"awb": ndr["awb"], "brand": ndr.get("brand"), "status": "NDR",
                    "payment_mode": ndr.get("payment_mode"), "cod_amount": ndr.get("cod_amount"),
                    "address": dict(ndr.get("address") or {}), "next_attempt": None, "opted_out": False,
                    "timeline": [{"at": ndr.get("attempted_at"), "event": "DELIVERY_FAILED",
                                  "detail": "synthetic failed attempt"}]}
        self.tenant(api_key).shipments[ndr["awb"]] = shipment
        return shipment

    def _list_ndr(self, tenant: FakeTenant, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if awb := params.get("awb"):
            rows = [dict(n, status=n.get("status", "open")) for n in tenant.ndrs if n.get("awb") == awb]
            return httpx.Response(200, json={"data": rows, "page": 1, "per_page": len(rows), "total": len(rows),
                                             "next_page": None})
        status = params.get("status", "open")
        try:
            page = max(1, int(params.get("page", "1")))
            per_page = min(self.per_page_max, max(1, int(params.get("per_page", "50"))))
        except ValueError:
            return _error(422, "INVALID_PAGING")
        if self.on_list_page:
            self.on_list_page(status, page)
        rows = [{k: v for k, v in n.items() if k != "status"} for n in tenant.ndrs if n.get("status", "open") == status]
        start = (page - 1) * per_page
        chunk = rows[start : start + per_page]
        next_page = page + 1 if start + per_page < len(rows) else None
        if self.next_page_override:
            next_page = self.next_page_override(page, next_page)
        return httpx.Response(200, json={"data": chunk, "page": page, "per_page": per_page, "total": len(rows),
                                         "next_page": next_page})


def synthetic_ndr(i: int, *, awb: str | None = None, reason: str = "CUSTOMER_NOT_REACHABLE",
                  language: str | None = None, status: str = "open") -> dict[str, Any]:
    """Synthetic NDR in the sandbox shape. Names, phones and addresses are obvious fakes."""
    return {
        "ndr_id": f"NDR-SYN-{i:06d}", "awb": awb or f"SYNAWB{i:07d}", "brand": "SyntheticBrand",
        "reason_code": reason, "courier_remark": "synthetic remark", "attempt_no": 1,
        "attempted_at": "2026-12-21T04:00:00.000Z", "payment_mode": "COD", "cod_amount": 999,
        "customer": {"name": f"Synthetic Person {i}", "phone": "0000000000", "preferred_language": language},
        "address": {"line1": f"{i} Synthetic Street", "city": "Testcity", "pincode": "999999"},
        "items": [{"sku": "SKU-SYN", "name": "Thing", "qty": 1}], "status": status,
    }


class _AllPins(set):
    def __contains__(self, pin: object) -> bool:
        return isinstance(pin, str) and bool(re.fullmatch(r"[0-9]{6}", pin))


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": code.replace("_", " ").lower()}})


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12] if key else "anonymous"
