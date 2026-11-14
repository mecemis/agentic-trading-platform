"""Correlation ID plumbing.

A correlation ID (or "trace ID") is a short opaque string that follows
a request through every service it touches. We bind it to:
  - structlog contextvars, so every log line carries it automatically
  - the HTTP response header ``X-Correlation-ID``, so the client can
    report it in bug reports
  - any outbound HTTP calls made via ``bind_to_outgoing_headers``

The middleware accepts an existing ID from the request, or mints one
if missing — keeping distributed traces unbroken across the gateway.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

import structlog
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

CORRELATION_HEADER = "X-Correlation-ID"
_CORRELATION_KEY = "correlation_id"


def get_correlation_id() -> str | None:
    """Return the current correlation ID, if any is bound."""
    ctx = structlog.contextvars.get_contextvars()
    value = ctx.get(_CORRELATION_KEY)
    return str(value) if value is not None else None


def bind_correlation_id(correlation_id: str) -> None:
    """Bind a correlation ID to the current structlog context."""
    structlog.contextvars.bind_contextvars(**{_CORRELATION_KEY: correlation_id})


def clear_correlation_id() -> None:
    """Remove the correlation ID from the current structlog context."""
    structlog.contextvars.unbind_contextvars(_CORRELATION_KEY)


def bind_to_outgoing_headers(headers: dict[str, str]) -> dict[str, str]:
    """Copy the current correlation ID into an outgoing headers dict."""
    cid = get_correlation_id()
    if cid is not None:
        headers = {**headers, CORRELATION_HEADER: cid}
    return headers


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Starlette middleware that ensures every request has a correlation ID."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        cid = request.headers.get(CORRELATION_HEADER) or str(uuid.uuid4())
        bind_correlation_id(cid)
        request.state.correlation_id = cid
        try:
            response = await call_next(request)
        finally:
            # Always clear — context is per-request but the underlying
            # contextvar survives if we do not clean it up explicitly.
            clear_correlation_id()
        response.headers[CORRELATION_HEADER] = cid
        return response
