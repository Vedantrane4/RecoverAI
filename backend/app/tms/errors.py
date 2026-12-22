"""TMS error types. Messages contain status codes and route templates only, never keys or bodies."""
from __future__ import annotations


class TMSError(Exception):
    pass


class TMSTerminalError(TMSError):
    """Do not retry: the request itself is wrong or not authorised."""

    def __init__(self, status: int, code: str | None, route: str) -> None:
        super().__init__(f"TMS {status} {code or ''} on {route}".strip())
        self.status = status
        self.code = code
        self.route = route


class TMSAuthError(TMSTerminalError):
    pass


class TMSNotFound(TMSTerminalError):
    pass


class TMSInvalidRequest(TMSTerminalError):
    pass


class TMSUnavailable(TMSError):
    """Transient failures persisted past the retry budget or deadline (reads only)."""

    def __init__(self, route: str, attempts: int, last: str) -> None:
        super().__init__(f"TMS unavailable on {route} after {attempts} attempts ({last})")
        self.route = route
        self.attempts = attempts
        self.last = last


class TMSResponseInvalid(TMSError):
    """The TMS answered 2xx with a body we cannot parse."""


class PaginationLoop(TMSError):
    def __init__(self, cursor_ref: str) -> None:
        super().__init__(f"pagination loop detected at {cursor_ref}")
        self.cursor_ref = cursor_ref
