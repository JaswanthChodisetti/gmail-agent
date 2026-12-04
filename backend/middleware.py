"""Correlation ID FastAPI middleware.

Generates a unique request-scoped UUID on every incoming HTTP request and makes
it available via the ``X-Correlation-ID`` response header plus a dependency
injection that callers can use directly.

Background tasks spawned inside a request handler inherit the same correlation
ID through Python's contextvars, so logs emitted by email processors and AI
classifiers trace back to the originating request.
"""

from __future__ import annotations

import uuid
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware


def generate_correlation_id() -> str:
    """Return a compact UUID v4 string suitable for log correlation."""
    return f"req-{uuid.uuid4().hex[:12]}"


def get_current_correlation_id() -> str:
    """Read the current async-context correlation ID.

    Raises RuntimeError if no middleware has bound one yet (should never happen
    in production — middleware runs before every request).
    """
    # Kept as a convenience function; the actual ContextVar lives in
    # shared/correlation_id.py which is imported at app startup.
    from shared.correlation_id import get_correlation_id
    return get_correlation_id()


class CorrelationIDMiddleware(BaseHTTPMiddleware):
    """Inject a correlation ID on every request and expose it downstream."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Prefer an explicit ID supplied by a caller (e.g., a gateway or proxy)
        incoming = request.headers.get("X-Correlation-ID")
        if incoming:
            cid = incoming
        else:
            cid = generate_correlation_id()

        # Bind into the async context so background tasks & nested calls read it
        from shared.correlation_id import set_correlation_id
        set_correlation_id(cid)

        response = await call_next(request)

        # Echo back so clients can correlate their own traces
        response.headers["X-Correlation-ID"] = cid
        return response
