"""Typed async TMS client.

* Every attempt (including retries) reserves capacity from the shared per-key rate budget.
* Reads retry transient failures (5xx, timeouts, transport errors, 429) with capped
  exponential backoff and full jitter, a bounded attempt count and an overall deadline.
  429 waits at least ``Retry-After``.
* 400/401/403/404/409/422 are terminal and never retried.
* Writes are sent once per call with the caller's exact bytes and Idempotency-Key. A 429
  or a connection that was never established is ``not_sent`` (safe to resend the same
  bytes and key). A timeout, dropped connection or 5xx after sending is ``unknown`` and is
  handed to the P2 operation ledger for reconciliation; it is never retried blindly here.
* Logs carry method, route template, status and attempt only. No key, query, header or body.
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
from dataclasses import dataclass
from datetime import timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Literal

import httpx
from pydantic import ValidationError

from app.clock import Clock
from app.tms.destinations import build_tms_url, path_segment
from app.tms.errors import (
    TMSAuthError,
    TMSInvalidRequest,
    TMSNotFound,
    TMSResponseInvalid,
    TMSTerminalError,
    TMSUnavailable,
)
from app.tms.ratelimit import Priority, RateLimiter, Sleeper
from app.tms.schemas import NdrPage, Pincode, Shipment

logger = logging.getLogger("recoverai.tms")

WRITE_ACTIONS = ("reattempt", "address", "payment-mode", "rto", "opt-out")
TERMINAL = {400, 401, 403, 404, 405, 409, 410, 422}


def key_fingerprint(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 5
    base_delay: float = 0.5
    max_delay: float = 8.0
    deadline: timedelta = timedelta(seconds=90)
    max_retry_after: float = 120.0

    def backoff(self, attempt: int, rng: Callable[[], float]) -> float:
        return rng() * min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))


WriteStatus = Literal["success", "rejected", "unknown", "not_sent"]


@dataclass(frozen=True)
class WriteResult:
    status: WriteStatus
    http_status: int | None
    error_code: str | None
    body: Any
    attempts: int


class TMSClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        transport: httpx.AsyncBaseTransport,
        limiter: RateLimiter,
        clock: Clock,
        sleeper: Sleeper,
        timeout: float = 10.0,
        retry: RetryPolicy = RetryPolicy(),
        rng: Callable[[], float] = random.random,
        allow_local_fake: bool = False,
    ) -> None:
        if not api_key:
            raise ValueError("api_key required")
        self._local = allow_local_fake
        build_tms_url(base_url, "/v1/ndr", allow_local_fake=allow_local_fake)  # validate once up front
        self._base = base_url
        self._fp = key_fingerprint(api_key)
        self._limiter = limiter
        self._clock = clock
        self._sleep = sleeper
        self._retry = retry
        self._rng = rng
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(timeout),
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            follow_redirects=False,
        )

    def _url(self, path: str) -> str:
        return build_tms_url(self._base, path, allow_local_fake=self._local)

    @property
    def key_fingerprint(self) -> str:
        return self._fp

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "TMSClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    # ---- reads ------------------------------------------------------------------------
    async def list_ndr(self, *, status: str = "open", page: int = 1, per_page: int = 50,
                       priority: Priority = "background") -> NdrPage:
        params: dict[str, Any] = {"status": status, "page": page, "per_page": per_page}
        body = await self._read("/v1/ndr", "/v1/ndr", params, priority)
        return _parse(NdrPage, body, "/v1/ndr")

    async def find_ndr_by_awb(self, awb: str, *, priority: Priority = "background") -> NdrPage:
        body = await self._read("/v1/ndr", "/v1/ndr", {"awb": awb}, priority)
        return _parse(NdrPage, body, "/v1/ndr")

    async def get_shipment(self, awb: str, *, priority: Priority = "interactive") -> Shipment:
        body = await self._read("/v1/shipments/" + path_segment(awb), "/v1/shipments/{awb}", None, priority)
        return _parse(Shipment, body, "/v1/shipments/{awb}")

    async def get_pincode(self, pincode: str, *, priority: Priority = "interactive") -> Pincode:
        body = await self._read("/v1/pincodes/" + path_segment(pincode), "/v1/pincodes/{pincode}", None, priority)
        return _parse(Pincode, body, "/v1/pincodes/{pincode}")

    async def _read(self, path: str, route: str, params: dict | None, priority: Priority) -> Any:
        url = self._url(path)
        started = self._clock.now()
        last = "none"
        for attempt in range(1, self._retry.max_attempts + 1):
            await self._limiter.acquire(self._fp, priority)
            try:
                response = await self._http.get(url, params=params)
            except httpx.TimeoutException:
                last, delay = "timeout", self._retry.backoff(attempt, self._rng)
                logger.warning("tms GET %s timeout attempt=%d", route, attempt)
            except httpx.TransportError as exc:
                last, delay = type(exc).__name__, self._retry.backoff(attempt, self._rng)
                logger.warning("tms GET %s %s attempt=%d", route, last, attempt)
            else:
                logger.info("tms GET %s -> %d attempt=%d", route, response.status_code, attempt)
                if response.is_success:
                    return _json(response, route)
                if response.status_code in TERMINAL:
                    raise _terminal(response, route)
                if response.status_code == 429:
                    last = "429"
                    delay = max(self._retry_after(response), self._retry.backoff(attempt, self._rng))
                elif response.status_code >= 500:
                    last, delay = str(response.status_code), self._retry.backoff(attempt, self._rng)
                else:
                    raise _terminal(response, route)
            if attempt == self._retry.max_attempts:
                break
            if self._clock.now() + timedelta(seconds=delay) - started > self._retry.deadline:
                break
            await self._sleep(delay)
        raise TMSUnavailable(route, attempt, last)

    # ---- writes -----------------------------------------------------------------------
    async def write(self, awb: str, action: str, body: bytes, idempotency_key: str,
                    *, max_throttle_retries: int = 3) -> WriteResult:
        """Send one shipment mutation. ``body`` must be the exact persisted bytes."""
        if action not in WRITE_ACTIONS:
            raise ValueError("unsupported write action")
        if not idempotency_key or len(idempotency_key) > 128:
            raise ValueError("idempotency_key required")
        route = "/v1/shipments/{awb}/" + action
        url = self._url(f"/v1/shipments/{path_segment(awb)}/{action}")
        headers = {"Idempotency-Key": idempotency_key, "Content-Type": "application/json"}
        attempts = 0
        while True:
            attempts += 1
            await self._limiter.acquire(self._fp, "interactive")
            try:
                response = await self._http.post(url, content=body, headers=headers)
            except httpx.ConnectError:
                logger.warning("tms POST %s connect-error (not sent)", route)
                return WriteResult("not_sent", None, "connect_error", None, attempts)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                # A connect timeout never reached the server; anything later is ambiguous.
                if isinstance(exc, httpx.ConnectTimeout):
                    logger.warning("tms POST %s connect-timeout (not sent)", route)
                    return WriteResult("not_sent", None, "connect_timeout", None, attempts)
                logger.warning("tms POST %s %s (outcome unknown)", route, type(exc).__name__)
                return WriteResult("unknown", None, type(exc).__name__, None, attempts)
            logger.info("tms POST %s -> %d attempt=%d", route, response.status_code, attempts)
            if response.is_success:
                return WriteResult("success", response.status_code, None, _json_or_none(response), attempts)
            if response.status_code == 429:
                if attempts > max_throttle_retries:
                    return WriteResult("not_sent", 429, "throttled", None, attempts)
                await self._sleep(max(self._retry_after(response), self._retry.backoff(attempts, self._rng)))
                continue
            if response.status_code >= 500:
                return WriteResult("unknown", response.status_code, _error_code(response), None, attempts)
            return WriteResult("rejected", response.status_code, _error_code(response), None, attempts)

    async def create_sandbox_ndr(self, reason_code: str, language: str | None, customer_name: str) -> dict[str, Any]:
        """Sandbox only: POST /v1/sandbox/ndr creates one synthetic NDR for this key (used by the public demo chat).
        Not a shipment mutation, so no idempotency key; a retry at worst creates one extra synthetic NDR."""
        route = "/v1/sandbox/ndr"
        payload: dict[str, Any] = {"reason_code": reason_code, "customer_name": customer_name}
        if language:
            payload["language"] = language
        body, url, last = encode_body(payload), self._url(route), "none"
        for attempt in range(1, 4):
            await self._limiter.acquire(self._fp, "interactive")
            try:
                response = await self._http.post(url, content=body, headers={"Content-Type": "application/json"})
            except httpx.TransportError as exc:
                last = type(exc).__name__
                delay = self._retry.backoff(attempt, self._rng)
            else:
                logger.info("tms POST %s -> %d attempt=%d", route, response.status_code, attempt)
                if response.is_success:
                    data = _json(response, route)
                    if not isinstance(data, dict):
                        raise TMSUnavailable(route, attempt, "unexpected_body")
                    return data
                if response.status_code not in (429,) and response.status_code < 500:
                    raise _terminal(response, route)
                last = str(response.status_code)
                delay = max(self._retry_after(response), self._retry.backoff(attempt, self._rng))
            if attempt < 3:
                await self._sleep(delay)
        raise TMSUnavailable(route, 3, last)

    async def register_webhook(self, url: str) -> int:
        """POST /v1/webhooks once. Returns the HTTP status; the URL (with its token) is never logged."""
        await self._limiter.acquire(self._fp, "interactive")
        response = await self._http.post(self._url("/v1/webhooks"), content=encode_body({"url": url}),
                                         headers={"Content-Type": "application/json"})
        logger.info("tms POST /v1/webhooks -> %d", response.status_code)
        return response.status_code

    def _retry_after(self, response: httpx.Response) -> float:
        raw = response.headers.get("retry-after")
        if not raw:
            return self._retry.base_delay
        try:
            seconds = float(raw)
        except ValueError:
            try:
                seconds = (parsedate_to_datetime(raw) - self._clock.now()).total_seconds()
            except (TypeError, ValueError):
                seconds = self._retry.base_delay
        return min(max(seconds, 0.0), self._retry.max_retry_after)


def encode_body(payload: dict[str, Any]) -> bytes:
    """Canonical JSON bytes for a write. Persist these and resend them unchanged."""
    return json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()


def _json(response: httpx.Response, route: str) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise TMSResponseInvalid(f"non-JSON 2xx on {route}") from exc


def _json_or_none(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _error_code(response: httpx.Response) -> str | None:
    body = _json_or_none(response)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = body["error"].get("code")
        return str(code)[:64] if code is not None else None
    return None


def _terminal(response: httpx.Response, route: str) -> TMSTerminalError:
    code = _error_code(response)
    if response.status_code in (401, 403):
        return TMSAuthError(response.status_code, code, route)
    if response.status_code == 404:
        return TMSNotFound(response.status_code, code, route)
    return TMSInvalidRequest(response.status_code, code, route)


def _parse(model: type, body: Any, route: str) -> Any:
    try:
        return model.model_validate(body)
    except ValidationError:
        # Do not chain: validation errors embed response values, which may be personal data.
        raise TMSResponseInvalid(f"unexpected response shape on {route}") from None
