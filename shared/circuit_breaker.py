"""Circuit-breaker pattern for external-service call protection.

States:
    CLOSED   — normal operation; failures count toward threshold.
    OPEN     — calls are rejected immediately without attempting the service.
    HALF_OPEN — one probe call is allowed; success→CLOSED, failure→OPEN.

Usage:
    cb = CircuitBreaker(name="gemini", failure_threshold=5, recovery_timeout=60)

    @cb.call(on_failure=lambda exc: ...)
    async def call_gemini(...):
        ...
"""

from __future__ import annotations

import asyncio
import enum
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional


class State(enum.Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class CircuitState:
    state: State = State.CLOSED
    failure_count: int = 0
    opened_at: float = 0.0
    last_success_at: float = 0.0
    last_failure: Optional[str] = None
    total_calls: int = 0
    total_failures: int = 0
    total_rejections: int = 0


class CircuitBreaker:
    """Per-provider circuit breaker with automatic half-open recovery."""

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 5,
        recovery_timeout: float = 60.0,
        half_open_max_calls: int = 1,
    ) -> None:
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_max_calls = half_open_max_calls

        self._state = CircuitState()
        self._half_open_in_flight: int = 0
        self._lock = asyncio.Lock()

    @property
    def state(self) -> State:
        return self._state.state

    @property
    def is_closed(self) -> bool:
        return self._state.state == State.CLOSED

    @property
    def is_open(self) -> bool:
        if self._state.state == State.OPEN:
            # Check if recovery timeout has elapsed
            if time.monotonic() - self._state.opened_at >= self.recovery_timeout:
                self._transition(State.HALF_OPEN)
            return False  # Now half-open
        return self._state.state == State.OPEN

    def _transition(self, new_state: State) -> None:
        self._state.state = new_state
        if new_state == State.OPEN:
            self._state.opened_at = time.monotonic()
            self._half_open_in_flight = 0
        elif new_state == State.CLOSED:
            self._state.failure_count = 0
            self._half_open_in_flight = 0

    async def call(
        self,
        coro_callable: Callable[..., Any],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Execute *coro_callable(*args, **kwargs)* through the circuit.

        Raises ``CircuitOpenError`` when the circuit is open.
        """
        async with self._lock:
            if self._state.state == State.OPEN:
                if time.monotonic() - self._state.opened_at >= self.recovery_timeout:
                    self._transition(State.HALF_OPEN)
                else:
                    self._state.total_rejections += 1
                    raise CircuitOpenError(
                        self.name,
                        remaining=self.recovery_timeout - (time.monotonic() - self._state.opened_at),
                    )
            elif self._state.state == State.HALF_OPEN:
                if self._half_open_in_flight >= self.half_open_max_calls:
                    self._state.total_rejections += 1
                    raise CircuitOpenError(
                        self.name,
                        message="half-open probe already in flight",
                    )
                self._half_open_in_flight += 1

        self._state.total_calls += 1

        try:
            result = await coro_callable(*args, **kwargs)
        except Exception as exc:
            await self._on_failure(str(exc))
            raise
        else:
            await self._on_success()
            return result

    async def _on_success(self) -> None:
        async with self._lock:
            self._state.failure_count = 0
            self._state.last_success_at = time.monotonic()
            if self._state.state == State.HALF_OPEN:
                self._transition(State.CLOSED)

    async def _on_failure(self, error_msg: str) -> None:
        async with self._lock:
            self._state.failure_count += 1
            self._state.total_failures += 1
            self._state.last_failure = error_msg[:200]

            if self._state.state == State.HALF_OPEN:
                self._transition(State.OPEN)
            elif self._state.failure_count >= self.failure_threshold:
                self._transition(State.OPEN)

    def snapshot(self) -> Dict[str, Any]:
        """Return a serializable state dict for health reporting."""
        return {
            "name": self.name,
            "state": self._state.state.value,
            "failure_count": self._state.failure_count,
            "total_calls": self._state.total_calls,
            "total_failures": self._state.total_failures,
            "total_rejections": self._state.total_rejections,
            "last_failure": self._state.last_failure,
            "last_success_at": self._state.last_success_at,
        }


class CircuitOpenError(Exception):
    """Raised when a circuit-breaker rejects a call."""

    def __init__(self, name: str, *, remaining: float = 0.0, message: str = "") -> None:
        self.name = name
        self.remaining = remaining
        msg = f"Circuit '{name}' is OPEN ({remaining:.0f}s until half-open)"
        if message:
            msg += f": {message}"
        super().__init__(msg)
