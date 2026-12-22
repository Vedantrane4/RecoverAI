"""Fake TMS as a real HTTP server (separate process) for restart tests and labelled demos.

    python -m app.tms.fake_server --port 9100        # binds 127.0.0.1 only

Never mounted on the application. The ``/__fake/*`` control routes exist only here.
A dropped response is simulated by committing the write and then never answering
(the client times out or is killed), which is what a lost response looks like on the wire.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import timedelta
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from app.tms.fake import FakeTMS, Fault

DROP_HANG_SECONDS = 3600.0
_ERRORS = {"connect": httpx.ConnectError, "read_timeout": httpx.ReadTimeout}


def build_app(tms: FakeTMS | None = None) -> Starlette:
    tms = tms or FakeTMS(serviceable_pincodes={"411021"})

    async def proxy(request: Request) -> Response:
        body = await request.body()
        req = httpx.Request(request.method, str(request.url), headers=request.headers.raw, content=body)
        try:
            resp = tms._handle(req)
        except httpx.TransportError:
            await asyncio.sleep(DROP_HANG_SECONDS)  # committed (or failed) and never answer
            return Response(status_code=504)
        hang = tms.calls[-1].hang_seconds if tms.calls else 0.0
        if hang:
            await asyncio.sleep(hang)
        return Response(content=resp.content, status_code=resp.status_code,
                        headers={k: v for k, v in resp.headers.items() if k.lower() in {"content-type", "retry-after"}})

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def add_tenant(request: Request) -> JSONResponse:
        tms.tenant((await request.json())["api_key"])
        return JSONResponse({"ok": True})

    async def add_ndr(request: Request) -> JSONResponse:
        data = await request.json()
        tms.tenant(data["api_key"]).ndrs.append(data["ndr"])
        tms.seed_shipment_from_ndr(data["api_key"], data["ndr"])
        return JSONResponse({"ok": True})

    async def add_fault(request: Request) -> JSONResponse:
        d = await request.json()
        tms.add_fault(Fault(method=d.get("method", "GET"), path=d.get("path", ""), status=d.get("status"),
                            commit_then_drop=bool(d.get("commit_then_drop")), hang_seconds=float(d.get("hang_seconds", 0)),
                            raise_error=_ERRORS.get(d.get("raise_error") or ""), times=int(d.get("times", 1))))
        return JSONResponse({"ok": True})

    async def timeline_lag(request: Request) -> JSONResponse:
        seconds = float((await request.json()).get("seconds", 0))
        tms.timeline_lag = timedelta(seconds=seconds) if seconds else None
        return JSONResponse({"ok": True})

    async def state(request: Request) -> JSONResponse:
        key, awb = request.query_params["api_key"], request.query_params.get("awb")
        shipment = tms.tenant(key).shipments.get(awb or "", {})
        writes = [c for c in tms.calls if c.method == "POST" and c.path.startswith("/v1/shipments/")]
        out: dict[str, Any] = {
            "effects": tms.committed_effects(key, awb) if awb else None,
            "writes": len(writes),
            "write_outcomes": dict(Counter(c.outcome for c in writes)),
            "idempotency_keys": sorted({c.idempotency_key for c in writes if c.idempotency_key}),
            "timeline_events": [e.get("event") for e in shipment.get("timeline", [])],
            "next_attempt": shipment.get("next_attempt"),
        }
        return JSONResponse(out)

    return Starlette(routes=[
        Route("/__fake/health", health),
        Route("/__fake/tenants", add_tenant, methods=["POST"]),
        Route("/__fake/ndrs", add_ndr, methods=["POST"]),
        Route("/__fake/faults", add_fault, methods=["POST"]),
        Route("/__fake/timeline_lag", timeline_lag, methods=["POST"]),
        Route("/__fake/state", state),
        Route("/v1/{path:path}", proxy, methods=["GET", "POST"]),
    ])


def main() -> None:
    import uvicorn

    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=9100)
    p.add_argument("--host", default="127.0.0.1", choices=["127.0.0.1", "0.0.0.0"])
    args = p.parse_args()
    uvicorn.run(build_app(), host=args.host, port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
