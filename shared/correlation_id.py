"""Context-local correlation ID system.

Uses Python's contextvars so every async task spawned from an incoming HTTP
request inherits the same request-level identifier.  Background threads /
executors that do not run inside the request coroutine get a generated id
instead (visible as `"source":"generated"`).

Public API:
    set_correlation_id(id: str) -> None   # call in a request middleware
    get_correlation_id() -> str           # reads the current context var
    correlation_id_context()              # dict with current id (for log extra)
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from typing import Dict, Optional


_correlation_id_var: ContextVar[str] = ContextVar(
    "correlation_id", default=""
)


def set_correlation_id(correlation_id: str) -> None:
    """Bind a correlation ID to the current async context."""
    _correlation_id_var.set(correlation_id)


def get_correlation_id() -> str:
    """Return the active correlation ID, generating one if none exists."""
    current = _correlation_id_var.get()
    if not current:
        current = _generate_id()
        _correlation_id_var.set(current)
    return current


def generate_correlation_id() -> str:
    """Create a fresh UUID v4 string suitable for a new request/job."""
    return f"req-{uuid.uuid4().hex[:12]}"


def _generate_id() -> str:
    return f"gen-{uuid.uuid4().hex[:8]}"


def correlation_id_context() -> Dict[str, str]:
    """Return a dict safe to spread into structured-log extra fields."""
    return {"correlation_id": get_correlation_id()}


def reset_context() -> None:
    """Clear the correlation ID for the current context.

    Intended for testing only — resets so subsequent calls regenerate.
    """
    _correlation_id_var.set("")
