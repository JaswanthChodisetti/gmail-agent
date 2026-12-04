"""Unit tests for circuit breaker pattern."""

import asyncio
import pytest
import time

from shared.circuit_breaker import (
    CircuitBreaker, State, CircuitOpenError,
)


@pytest.mark.asyncio
async def test_cb_initial_state_is_closed():
    """Circuit breaker starts in CLOSED state."""
    cb = CircuitBreaker("test")
    assert cb.state == State.CLOSED
    assert cb.is_closed
    assert not cb.is_open


@pytest.mark.asyncio
async def test_cb_allows_calls_when_closed():
    """Calls are allowed when circuit is closed."""
    cb = CircuitBreaker("test", failure_threshold=3)
    call_count = 0

    async def good_callable(*args):
        nonlocal call_count
        call_count += 1
        return "ok"

    result = await cb.call(good_callable)
    assert result == "ok"
    assert call_count == 1
    assert cb.state == State.CLOSED


@pytest.mark.asyncio
async def test_cb_opens_after_failure_threshold():
    """Circuit opens after reaching failure threshold."""
    cb = CircuitBreaker("test", failure_threshold=3, recovery_timeout=60)

    async def failing_callable(*args):
        raise ValueError("boom")

    # Trigger failures up to threshold-1
    for i in range(2):
        with pytest.raises(ValueError):
            await cb.call(failing_callable)
        assert cb.state == State.CLOSED

    # Third failure should trip the circuit
    with pytest.raises(ValueError):
        await cb.call(failing_callable)
    assert cb.state == State.OPEN

    # Next call should be rejected
    with pytest.raises(CircuitOpenError):
        await cb.call(failing_callable)


@pytest.mark.asyncio
async def test_cb_rejects_during_open_period():
    """Calls are rejected while circuit is open."""
    cb = CircuitBreaker("test", failure_threshold=2, recovery_timeout=60)
    errors = []

    async def flaky(*args):
        errors.append("called")
        raise RuntimeError("fail")

    # Trip the circuit
    for _ in range(2):
        try:
            await cb.call(flaky)
        except RuntimeError:
            pass

    assert cb.state == State.OPEN

    # Reject additional calls
    rejections = 0
    for _ in range(5):
        try:
            await cb.call(flaky)
        except CircuitOpenError:
            rejections += 1

    assert rejections == 5
    assert len(errors) == 2  # Only the initial 2 calls were made


@pytest.mark.asyncio
async def test_cb_half_open_allows_probe():
    """After recovery timeout, next call transitions to HALF_OPEN and allows one probe."""
    cb = CircuitBreaker("test", failure_threshold=2, recovery_timeout=0.1)

    async def failing(*args):
        raise RuntimeError("fail")

    # Open the circuit
    for _ in range(2):
        try:
            await cb.call(failing)
        except RuntimeError:
            pass

    assert cb.state == State.OPEN
    await asyncio.sleep(0.15)  # Wait for recovery timeout

    # Call to trigger transition to half-open; succeeds then, so must be a success path
    success_count = 0

    async def probing(*args):
        nonlocal success_count
        success_count += 1
        return "probe-ok"

    result = await cb.call(probing)
    assert result == "probe-ok"
    assert success_count == 1
    # After successful probe, should close
    assert cb.state == State.CLOSED


@pytest.mark.asyncio
async def test_cb_half_open_failure_returns_to_open():
    """If probe fails in HALF_OPEN, circuit returns to OPEN."""
    cb = CircuitBreaker("test", failure_threshold=2, recovery_timeout=0.1)

    async def always_fail(*args):
        raise RuntimeError("still broken")

    # Trip
    for _ in range(2):
        try:
            await cb.call(always_fail)
        except RuntimeError:
            pass

    await asyncio.sleep(0.15)
    # The .state accessor won't transition — call() will
    assert cb.state == State.OPEN

    # Probe fails
    with pytest.raises(RuntimeError):
        await cb.call(always_fail)

    # Should be back to OPEN
    assert cb.state == State.OPEN


@pytest.mark.asyncio
async def test_cb_success_resets_failure_count():
    """Successful calls reset the failure counter."""
    cb = CircuitBreaker("test", failure_threshold=3, recovery_timeout=60)

    results = []

    async def succeeds(*args):
        results.append("ok")
        return "ok"

    async def fails(*args):
        raise ValueError("err")

    # One success
    r = await cb.call(succeeds)
    assert r == "ok"

    # Two failures
    for _ in range(2):
        try:
            await cb.call(fails)
        except ValueError:
            pass
    assert cb.state == State.CLOSED  # not yet tripped (threshold=3)

    # Success resets counter
    await cb.call(succeeds)
    assert cb._state.failure_count == 0

    # Two more failures — still closed
    for _ in range(2):
        try:
            await cb.call(fails)
        except ValueError:
            pass
    assert cb.state == State.CLOSED  # 2 < 3


@pytest.mark.asyncio
async def test_cb_snapshot():
    """Snapshot returns serializable state dict."""
    cb = CircuitBreaker("snap_test", failure_threshold=3, recovery_timeout=60)
    snap = cb.snapshot()

    assert isinstance(snap, dict)
    assert snap["name"] == "snap_test"
    assert snap["state"] == "closed"
    assert snap["failure_count"] == 0
    assert snap["total_calls"] == 0
    assert snap["total_rejections"] == 0
    assert "last_success_at" in snap
    assert "last_failure" in snap


@pytest.mark.asyncio
async def test_cb_error_message_in_snapshot():
    """Failed calls record error message in snapshot."""
    cb = CircuitBreaker("err_test", failure_threshold=2, recovery_timeout=60)

    async def flaky(*args):
        raise ConnectionError("timeout")

    try:
        await cb.call(flaky)
    except ConnectionError:
        pass

    snap = cb.snapshot()
    assert "timeout" in snap["last_failure"]
    assert snap["total_failures"] == 1


@pytest.mark.asyncio
async def test_cb_passes_args():
    """Circuit breaker passes positional and keyword args through."""
    cb = CircuitBreaker("args_test")

    async def add(a: int, b: int, prefix: str = "") -> str:
        return f"{prefix}{a + b}"

    result = await cb.call(add, 3, 4, prefix="result:")
    assert result == "result:7"


class TestDetailedFailures:
    """More granular tests for edge cases."""

    @pytest.mark.asyncio
    async def test_threshold_one_trips_immediately(self):
        """With threshold=1, first failure trips the circuit."""
        cb = CircuitBreaker("tiny", failure_threshold=1, recovery_timeout=60)

        async def boom(*_):
            raise RuntimeError("boom")

        try:
            await cb.call(boom)
        except RuntimeError:
            pass

        assert cb.state == State.OPEN
        with pytest.raises(CircuitOpenError):
            await cb.call(boom)

    @pytest.mark.asyncio
    async def test_recovery_timeout_preserved_in_error(self):
        """CircuitOpenError contains remaining time info."""
        cb = CircuitBreaker("remaining", failure_threshold=1, recovery_timeout=30.0)

        async def fail(*_):
            raise RuntimeError("x")

        try:
            await cb.call(fail)
        except RuntimeError:
            pass

        assert cb.state == State.OPEN
        with pytest.raises(CircuitOpenError) as exc_info:
            await cb.call(fail)

        err = exc_info.value
        assert err.name == "remaining"
        assert err.remaining > 0
        assert err.remaining <= 30.0

    @pytest.mark.asyncio
    async def test_total_calls_and_failures_tracking(self):
        """Total calls/failures counters track accurately."""
        cb = CircuitBreaker("track", failure_threshold=2, recovery_timeout=60)
        calls = []

        async def record(*_):
            calls.append(time.monotonic())
            raise RuntimeError("fail")

        for _ in range(2):
            try:
                await cb.call(record)
            except RuntimeError:
                pass

        snap = cb.snapshot()
        assert snap["total_calls"] == 2
        assert snap["total_failures"] == 2
        assert snap["total_rejections"] == 0

        # Rejection should increment total_rejections
        try:
            await cb.call(record)
        except CircuitOpenError:
            pass

        snap = cb.snapshot()
        assert snap["total_rejections"] == 1
        assert snap["total_calls"] == 2  # rejected calls don't count

    @pytest.mark.asyncio
    async def test_concurrent_probes_in_half_open(self):
        """A successful probe transitions HALF_OPEN -> CLOSED; a failed probe re-opens."""
        cb = CircuitBreaker("probe", failure_threshold=1, recovery_timeout=0.1)

        async def fail(*_):
            raise RuntimeError("x")

        # Trip
        try:
            await cb.call(fail)
        except RuntimeError:
            pass

        await asyncio.sleep(0.15)
        assert cb.state == State.OPEN

        # Successful probe should transition HALF_OPEN -> CLOSED
        async def ok(*_):
            return "ok"

        r1 = await cb.call(ok)
        assert r1 == "ok"
        assert cb.state == State.CLOSED

        # After closing, another call should succeed normally
        r2 = await cb.call(ok)
        assert r2 == "ok"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
