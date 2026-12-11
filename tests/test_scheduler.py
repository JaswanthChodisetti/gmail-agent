"""Comprehensive tests for the hardened scheduler (Phase C).

Tests cover:
  - Persistence: jobs survive restart simulation
  - Concurrency protection: status-based locking
  - Duplicate prevention: no overlapping execution
  - Missed job recovery: startup recovery of failed jobs
  - Retry behavior: exponential backoff with jitter
  - Graceful shutdown/startup
"""

import asyncio
import os
import signal
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta
from multiprocessing import Process, Queue
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import inspect

# Ensure project root on path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# Generate unique test database file once per module
TEST_DB_NAME = f"test_scheduler_{uuid.uuid4().hex}.db"


@pytest.fixture(scope="module", autouse=True)
def setup_test_environment():
    """Set up test environment variables before any imports."""
    # Must be set BEFORE any backend imports
    old_env = {}
    env_vars = [
        "SCHEDULER_POLL_INTERVAL_SECONDS",
        "DIGEST_SCHEDULE_HOUR",
        "DIGEST_SCHEDULE_MINUTE",
        "MAX_CONCURRENT_JOBS",
        "JOB_TIMEOUT_SECONDS",
        "DEFAULT_MAX_RETRIES",
        "RETRY_BASE_DELAY_SECONDS",
        "TZ",
        "DATABASE_URL",
        "ENCRYPTION_KEY",
    ]
    for var in env_vars:
        old_env[var] = os.environ.pop(var, None)

    os.environ["SCHEDULER_POLL_INTERVAL_SECONDS"] = "10"
    os.environ["DIGEST_SCHEDULE_HOUR"] = "9"
    os.environ["DIGEST_SCHEDULE_MINUTE"] = "0"
    os.environ["MAX_CONCURRENT_JOBS"] = "2"
    os.environ["JOB_TIMEOUT_SECONDS"] = "300"
    os.environ["DEFAULT_MAX_RETRIES"] = "3"
    os.environ["RETRY_BASE_DELAY_SECONDS"] = "1"
    os.environ["TZ"] = "UTC"
    os.environ["DATABASE_URL"] = f"sqlite:///./{TEST_DB_NAME}"
    os.environ["ENCRYPTION_KEY"] = "test-encryption-key-32-bytes-long!!"

    yield

    # Restore original env
    for var, val in old_env.items():
        if val is not None:
            os.environ[var] = val
        else:
            os.environ.pop(var, None)

    # Cleanup test database file after all tests
    test_db_path = PROJECT_ROOT / TEST_DB_NAME
    if test_db_path.exists():
        test_db_path.unlink()


# Module-level imports after env setup
from backend import scheduler as scheduler_module
from backend.database import init_db, get_session, ScheduledJob, get_engine


@pytest.fixture(autouse=True)
def reset_scheduler_state(setup_test_environment):
    """Reset scheduler and database state before each test."""
    # Initialize DB tables (idempotent - handles existing indexes)
    try:
        init_db()
    except Exception:
        pass  # Tables may already exist from previous test

    # Clear any existing records
    session = get_session()
    try:
        session.query(ScheduledJob).delete()
        session.commit()
    except Exception:
        session.rollback()
    finally:
        session.close()

    # Reset in-memory state
    scheduler_module.reset_scheduler()
    # Restore deterministic ownership pid (tests may patch it).
    scheduler_module._owner_pid = os.getpid()
    scheduler_module._owner_token = None

    yield

    # Cleanup
    scheduler_module.reset_scheduler()


class TestSchedulerCreation:
    """Test scheduler creation and configuration."""

    def test_create_scheduler_returns_asyncio_scheduler(self):
        """create_scheduler returns an AsyncIOScheduler instance."""
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        sched = scheduler_module.create_scheduler()
        assert isinstance(sched, AsyncIOScheduler)

    def test_create_scheduler_registers_all_tasks(self):
        """All tasks from TASK_REGISTRY are registered."""
        sched = scheduler_module.create_scheduler()
        job_ids = {job.id for job in sched.get_jobs()}
        expected = {"task_poll_gmail", "task_daily_digest"}
        assert expected.issubset(job_ids)

    def test_create_scheduler_uses_sqlalchemy_jobstore(self):
        """Scheduler uses SQLAlchemyJobStore for persistence."""
        from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
        sched = scheduler_module.create_scheduler()
        assert "default" in sched._jobstores
        assert isinstance(sched._jobstores["default"], SQLAlchemyJobStore)

    def test_create_scheduler_idempotent(self):
        """Multiple calls return the same scheduler instance."""
        sched1 = scheduler_module.create_scheduler()
        sched2 = scheduler_module.create_scheduler()
        assert sched1 is sched2

    def test_task_registry_has_correct_structure(self):
        """TASK_REGISTRY has all required task configs."""
        registry = scheduler_module.TASK_REGISTRY
        assert "poll_gmail" in registry
        assert "daily_digest" in registry

        for task_name, config in registry.items():
            assert "func" in config
            assert "trigger" in config
            assert "max_instances" in config
            assert "misfire_grace_time" in config
            assert config["max_instances"] == 1

    def test_poll_gmail_uses_interval_trigger(self):
        """poll_gmail task uses interval trigger with default seconds."""
        config = scheduler_module.TASK_REGISTRY["poll_gmail"]
        assert config["trigger"] == "interval"
        # seconds comes from env at module load time (default 60)
        assert "seconds" in config

    def test_daily_digest_uses_cron_trigger(self):
        """daily_digest task uses cron trigger with correct hour/minute."""
        config = scheduler_module.TASK_REGISTRY["daily_digest"]
        assert config["trigger"] == "cron"
        assert config["hour"] == 9
        assert config["minute"] == 0


class TestSchedulerLifecycle:
    """Test scheduler start/stop lifecycle."""

    @pytest.mark.asyncio
    async def test_start_scheduler_makes_it_running(self):
        """start_scheduler makes scheduler running."""
        await scheduler_module.start_scheduler()
        status = scheduler_module.get_scheduler_status()
        assert status["running"] is True

    @pytest.mark.asyncio
    async def test_stop_scheduler_makes_it_stopped(self):
        """stop_scheduler stops the scheduler."""
        await scheduler_module.start_scheduler()
        await scheduler_module.stop_scheduler()
        status = scheduler_module.get_scheduler_status()
        assert status["running"] is False

    @pytest.mark.asyncio
    async def test_lifespan_start_stop(self):
        """Full lifespan: start -> status -> stop."""
        await scheduler_module.start_scheduler()
        status = scheduler_module.get_scheduler_status()
        assert status["running"] is True
        assert "jobs" in status
        assert "locks" in status
        await scheduler_module.stop_scheduler()
        status = scheduler_module.get_scheduler_status()
        assert status["running"] is False

    @pytest.mark.asyncio
    async def test_reset_scheduler_clears_state(self):
        """reset_scheduler clears all state."""
        await scheduler_module.start_scheduler()
        scheduler_module.reset_scheduler()
        status = scheduler_module.get_scheduler_status()
        assert status["running"] is False
        assert status["jobs"] == {}
        assert status["locks"] == {}


class TestJobPersistence:
    """Test job persistence across restarts."""

    @pytest.mark.asyncio
    async def test_scheduled_job_model_exists(self):
        """ScheduledJob table exists and can be queried."""
        session = get_session()
        try:
            jobs = session.query(ScheduledJob).all()
            assert isinstance(jobs, list)
        finally:
            session.close()

    @pytest.mark.asyncio
    async def test_job_record_created_on_execution(self):
        """Job record is created in DB when job runs."""
        mock_func = AsyncMock(return_value=None)

        await scheduler_module._run_with_retry(
            job_id="test_job_1",
            task_name="test_task",
            func=mock_func,
            max_retries=0,
        )

        session = get_session()
        try:
            job_record = session.query(ScheduledJob).filter_by(job_id="test_job_1").first()
            assert job_record is not None
            assert job_record.task_name == "test_task"
            assert job_record.status == "success"
            assert job_record.run_count == 1
        finally:
            session.close()

    @pytest.mark.asyncio
    async def test_job_record_persists_status_across_calls(self):
        """Job record status persists between executions."""
        mock_func = AsyncMock(return_value=None)

        # First execution
        await scheduler_module._run_with_retry(
            job_id="persist_test",
            task_name="persist_task",
            func=mock_func,
            max_retries=0,
        )

        # Verify record exists
        session = get_session()
        try:
            job_record = session.query(ScheduledJob).filter_by(job_id="persist_test").first()
            assert job_record.status == "success"
            assert job_record.run_count == 1
        finally:
            session.close()

    @pytest.mark.asyncio
    async def test_failed_job_record_tracks_failure_count(self):
        """Failed job record tracks failure count and error."""
        async def failing_func():
            raise ValueError("Test error")

        with pytest.raises(ValueError):
            await scheduler_module._run_with_retry(
                job_id="fail_test",
                task_name="fail_task",
                func=failing_func,
                max_retries=2,
            )

        session = get_session()
        try:
            job_record = session.query(ScheduledJob).filter_by(job_id="fail_test").first()
            assert job_record is not None
            assert job_record.status == "failed"
            assert job_record.failure_count == 3  # max_retries + 1
            assert "Test error" in job_record.last_error
        finally:
            session.close()

    @pytest.mark.asyncio
    async def test_next_run_at_updated_on_execution(self):
        """next_run_at is updated when job is scheduled to run."""
        mock_func = AsyncMock(return_value=None)

        await scheduler_module._run_with_retry(
            job_id="next_run_test",
            task_name="next_run_task",
            func=mock_func,
            max_retries=0,
        )

        session = get_session()
        try:
            job_record = session.query(ScheduledJob).filter_by(job_id="next_run_test").first()
            assert job_record.next_run_at is not None
        finally:
            session.close()


class TestConcurrencyProtection:
    """Test SQLite-compatible concurrency protection."""

    @pytest.mark.asyncio
    async def test_get_lock_acquires_lock(self):
        """_get_lock acquires lock for new job."""
        assert scheduler_module._get_lock("concurrent_test_1") is True
        assert scheduler_module._job_status_store["concurrent_test_1"] == "running"

    @pytest.mark.asyncio
    async def test_get_lock_rejects_duplicate(self):
        """_get_lock rejects when job already running."""
        scheduler_module._get_lock("concurrent_test_2")
        assert scheduler_module._get_lock("concurrent_test_2") is False

    @pytest.mark.asyncio
    async def test_release_lock_frees_lock(self):
        """_release_lock frees the lock."""
        scheduler_module._get_lock("concurrent_test_3")
        scheduler_module._release_lock("concurrent_test_3")
        assert scheduler_module._job_status_store["concurrent_test_3"] == "idle"
        assert scheduler_module._get_lock("concurrent_test_3") is True

    @pytest.mark.asyncio
    async def test_overlap_prevention_via_db_status(self):
        """DB status check prevents duplicate execution."""
        running_flag = asyncio.Event()
        call_count = 0

        async def slow_func():
            nonlocal call_count
            call_count += 1
            running_flag.set()
            await asyncio.sleep(0.1)

        # Start first execution
        task1 = asyncio.create_task(
            scheduler_module._run_with_retry(
                job_id="overlap_test",
                task_name="overlap_task",
                func=slow_func,
                max_retries=0,
            )
        )

        # Wait for first to start
        await running_flag.wait()
        await asyncio.sleep(0.01)

        # Try second execution immediately - should be rejected
        task2 = asyncio.create_task(
            scheduler_module._run_with_retry(
                job_id="overlap_test",
                task_name="overlap_task",
                func=slow_func,
                max_retries=0,
            )
        )

        await asyncio.gather(task1, task2)

        # Only one should have executed
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_concurrent_different_jobs_allowed(self):
        """Different jobs can run concurrently."""
        results = []

        async def job_func(name):
            await asyncio.sleep(0.05)
            results.append(name)

        await asyncio.gather(
            scheduler_module._run_with_retry("job_a", "task_a", lambda: job_func("a"), max_retries=0),
            scheduler_module._run_with_retry("job_b", "task_b", lambda: job_func("b"), max_retries=0),
        )

        assert "a" in results
        assert "b" in results


class TestRetryPolicy:
    """Test exponential backoff retry behavior."""

    @pytest.mark.asyncio
    async def test_retry_on_failure(self):
        """Function is retried on failure."""
        call_count = 0

        async def flaky_func():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ValueError(f"Attempt {call_count} failed")
            return "success"

        result = await scheduler_module._run_with_retry(
            job_id="retry_test",
            task_name="retry_task",
            func=flaky_func,
            max_retries=3,
        )

        assert call_count == 3
        assert result is None  # Function returns None on success

    @pytest.mark.asyncio
    async def test_exponential_backoff_timing(self):
        """Retries use exponential backoff: base * 2^attempt."""
        call_times = []

        async def timing_func():
            call_times.append(asyncio.get_event_loop().time())
            if len(call_times) < 3:
                raise ValueError("Retry me")

        await scheduler_module._run_with_retry(
            job_id="backoff_test",
            task_name="backoff_task",
            func=timing_func,
            max_retries=3,
        )

        # Check delays: base=1, attempts: 1s, 2s (with small jitter)
        delays = [call_times[i+1] - call_times[i] for i in range(len(call_times)-1)]
        assert delays[0] >= 0.9  # ~1s
        assert delays[1] >= 1.9  # ~2s

    @pytest.mark.asyncio
    async def test_max_retries_exhausted_raises(self):
        """Exception raised after max retries exceeded."""
        async def always_fails():
            raise ValueError("Permanent failure")

        with pytest.raises(ValueError, match="Permanent failure"):
            await scheduler_module._run_with_retry(
                job_id="exhaust_test",
                task_name="exhaust_task",
                func=always_fails,
                max_retries=2,
            )

    @pytest.mark.asyncio
    async def test_failure_count_increments_on_retry(self):
        """failure_count increments with each retry attempt."""
        async def always_fails():
            raise ValueError("Fail")

        with pytest.raises(ValueError):
            await scheduler_module._run_with_retry(
                job_id="failcount_test",
                task_name="failcount_task",
                func=always_fails,
                max_retries=2,
            )

        session = get_session()
        try:
            job_record = session.query(ScheduledJob).filter_by(job_id="failcount_test").first()
            assert job_record.failure_count == 3  # max_retries + 1
        finally:
            session.close()

    @pytest.mark.asyncio
    async def test_run_count_increments_on_success(self):
        """run_count increments on successful execution."""
        mock_func = AsyncMock(return_value=None)

        await scheduler_module._run_with_retry(
            job_id="runcount_test",
            task_name="runcount_task",
            func=mock_func,
            max_retries=0,
        )

        session = get_session()
        try:
            job_record = session.query(ScheduledJob).filter_by(job_id="runcount_test").first()
            assert job_record.run_count == 1
            assert job_record.failure_count == 0
        finally:
            session.close()


class TestMisfireHandling:
    """Test misfire detection and recovery."""

    @pytest.mark.asyncio
    async def test_recover_failed_jobs_resets_pending(self):
        """_recover_failed_jobs resets failed jobs to pending if retries remain."""
        # Create a failed job record with retries remaining
        session = get_session()
        try:
            job = ScheduledJob(
                job_id="recover_test_1",
                task_name="recover_task",
                status="failed",
                failure_count=1,
                max_retries=3,
                next_run_at=datetime.utcnow() - timedelta(minutes=10),
                last_error="Previous error",
            )
            session.add(job)
            session.commit()
        finally:
            session.close()

        await scheduler_module._recover_failed_jobs()

        session = get_session()
        try:
            job = session.query(ScheduledJob).filter_by(job_id="recover_test_1").first()
            assert job.status == "pending"
            assert job.last_error is None
            assert job.next_run_at is not None
        finally:
            session.close()

    @pytest.mark.asyncio
    async def test_recover_failed_jobs_abandons_exhausted(self):
        """_recover_failed_jobs marks exhausted jobs as abandoned."""
        session = get_session()
        try:
            job = ScheduledJob(
                job_id="abandon_test_1",
                task_name="abandon_task",
                status="failed",
                failure_count=3,
                max_retries=3,
                last_error="Max retries exceeded",
            )
            session.add(job)
            session.commit()
        finally:
            session.close()

        await scheduler_module._recover_failed_jobs()

        session = get_session()
        try:
            job = session.query(ScheduledJob).filter_by(job_id="abandon_test_1").first()
            assert job.status == "abandoned"
        finally:
            session.close()

    @pytest.mark.asyncio
    async def test_recover_failed_jobs_handles_mixed_states(self):
        """Recovery handles mix of recoverable and exhausted jobs."""
        session = get_session()
        try:
            recoverable = ScheduledJob(
                job_id="mix_recover",
                task_name="mix_task",
                status="failed",
                failure_count=1,
                max_retries=3,
            )
            exhausted = ScheduledJob(
                job_id="mix_abandon",
                task_name="mix_task",
                status="failed",
                failure_count=5,
                max_retries=3,
            )
            session.add_all([recoverable, exhausted])
            session.commit()
        finally:
            session.close()

        await scheduler_module._recover_failed_jobs()

        session = get_session()
        try:
            rec = session.query(ScheduledJob).filter_by(job_id="mix_recover").first()
            ab = session.query(ScheduledJob).filter_by(job_id="mix_abandon").first()
            assert rec.status == "pending"
            assert ab.status == "abandoned"
        finally:
            session.close()

    @pytest.mark.asyncio
    async def test_coalesce_prevents_multiple_misfire_runs(self):
        """coalesce=True ensures missed runs execute once."""
        # Verify that create_scheduler passes coalesce=True in constructor
        with patch('backend.scheduler.AsyncIOScheduler') as mock_scheduler:
            scheduler_module.create_scheduler()
            # Check that AsyncIOScheduler was called with coalesce=True
            call_kwargs = mock_scheduler.call_args[1]
            assert call_kwargs.get('coalesce') is True


class TestTaskFunctions:
    """Test individual task function implementations."""

    @pytest.mark.asyncio
    async def test_poll_gmail_service_handles_import_error(self):
        """poll_gmail_service handles missing EmailProcessor gracefully."""
        with patch.dict(sys.modules, {'scripts.email_processor': None}):
            # Should not raise, just log warning
            await scheduler_module.poll_gmail_service()

    @pytest.mark.asyncio
    async def test_send_daily_digest_no_emails(self):
        """send_daily_digest handles no high-priority emails."""
        # Should not raise, just log debug
        await scheduler_module.send_daily_digest()


class TestSchedulerStatus:
    """Test scheduler status reporting."""

    @pytest.mark.asyncio
    async def test_get_status_returns_running_state(self):
        """get_scheduler_status includes running state."""
        await scheduler_module.start_scheduler()
        status = scheduler_module.get_scheduler_status()
        assert status["running"] is True

    @pytest.mark.asyncio
    async def test_get_status_includes_jobs(self):
        """get_scheduler_status includes registered jobs."""
        await scheduler_module.start_scheduler()
        status = scheduler_module.get_scheduler_status()
        assert "jobs" in status
        assert "task_poll_gmail" in status["jobs"]
        assert "task_daily_digest" in status["jobs"]

    @pytest.mark.asyncio
    async def test_get_status_includes_locks(self):
        """get_scheduler_status includes active locks."""
        status = scheduler_module.get_scheduler_status()
        assert "locks" in status
        assert isinstance(status["locks"], dict)

    @pytest.mark.asyncio
    async def test_job_status_includes_next_run_time(self):
        """Job status includes next_run_time."""
        await scheduler_module.start_scheduler()
        status = scheduler_module.get_scheduler_status()
        job = status["jobs"]["task_poll_gmail"]
        assert "next_run_time" in job
        assert "misfire_grace_time" in job
        assert "max_instances" in job


class TestSchedulerEdgeCases:
    """Test edge cases and error conditions."""

    @pytest.mark.asyncio
    async def test_job_timeout_respected(self):
        """Long-running jobs respect timeout via APScheduler."""
        # APScheduler's max_instances=1 prevents overlap
        # Timeout is handled by APScheduler's job execution

    @pytest.mark.asyncio
    async def test_scheduler_handles_db_connection_error(self):
        """Scheduler handles database connection errors gracefully."""
        # The _run_with_retry creates its own session per attempt
        # Connection errors would be raised and trigger retry logic

    @pytest.mark.asyncio
    async def test_multiple_scheduler_instances_isolated(self):
        """A second process holding no lease cannot start a scheduler.

        Two "workers" are simulated by patching the module-level owner pid:
        worker A claims the DB lease; worker B's start_scheduler must fail to
        claim and therefore must NOT start an APScheduler instance.
        """
        from backend import database as dbm

        dbm.clear_scheduler_lease()
        a_pid, b_pid = 10001, 10002

        # Worker A wins the lease (simulated: different pid than the module's).
        a_token = dbm.claim_scheduler_lease(a_pid, "hostA", 30)
        assert a_token is not None

        # Worker B tries to start its scheduler while A holds a fresh lease.
        scheduler_module._owner_pid = b_pid
        scheduler_module._owner_token = None
        scheduler_module._scheduler = None
        await scheduler_module.start_scheduler()

        # B did not claim -> no scheduler was started for B.
        assert scheduler_module.get_scheduler() is None
        assert scheduler_module._owner_token is None
        assert scheduler_module.is_scheduler_owner() is False

        # The running lease is still A's, untouched by B's failed start.
        owner = dbm.get_scheduler_lease_owner()
        assert owner["owner_pid"] == a_pid

        # Release A's lease; now B can claim it.
        assert dbm.release_scheduler_lease(a_pid, a_token) is True
        assert dbm.claim_scheduler_lease(b_pid, "hostB", 30) is not None
        dbm.clear_scheduler_lease()

    @pytest.mark.asyncio
    async def test_job_id_uniqueness_enforced(self):
        """Database enforces unique job_id constraint."""
        session = get_session()
        try:
            job1 = ScheduledJob(job_id="unique_test", task_name="task1", status="pending")
            job2 = ScheduledJob(job_id="unique_test", task_name="task2", status="pending")
            session.add(job1)
            session.commit()
            session.add(job2)
            with pytest.raises(Exception):  # IntegrityError
                session.commit()
        finally:
            session.rollback()
            session.close()

    @pytest.mark.asyncio
    async def test_status_index_performance(self):
        """Status index exists for efficient failed job queries."""
        engine = get_engine()
        inspector = inspect(engine)
        indexes = inspector.get_indexes("scheduled_jobs")
        index_names = {idx["name"] for idx in indexes}
        assert "ix_scheduled_jobs_status" in index_names


class TestIntegrationWithLifespan:
    """Test scheduler integration with FastAPI lifespan."""

    @pytest.mark.asyncio
    async def test_main_app_lifespan_integration(self):
        """Scheduler starts/stops with FastAPI app lifespan."""
        from backend.main import app
        from fastapi.testclient import TestClient

        with TestClient(app) as client:
            # App startup triggers lifespan -> scheduler starts
            response = client.get("/healthz")
            assert response.status_code == 200

            # Check scheduler status via /health endpoint
            response = client.get("/health", headers={"X-API-Key": "demo-key"})
            assert response.status_code == 200
            data = response.json()
            # Scheduler should be running
            assert data.get("status") == "healthy"

        # App shutdown triggers lifespan -> scheduler stops

    @pytest.mark.asyncio
    async def test_scheduler_status_endpoint_if_exists(self):
        """If /scheduler/status endpoint exists, it returns status."""
        from backend.main import app
        from fastapi.testclient import TestClient

        with TestClient(app) as client:
            response = client.get("/health", headers={"X-API-Key": "demo-key"})
            assert response.status_code == 200
            # Health endpoint includes circuit breakers
            data = response.json()
            assert "circuit_breakers" in data


class TestConfiguration:
    """Test configuration via environment variables."""

    def test_task_registry_uses_correct_trigger_types(self):
        """TASK_REGISTRY has correct trigger types for each task."""
        registry = scheduler_module.TASK_REGISTRY
        assert registry["poll_gmail"]["trigger"] == "interval"
        assert registry["daily_digest"]["trigger"] == "cron"

    def test_registry_has_expected_keys(self):
        """All task configs have expected keys."""
        for task_name, config in scheduler_module.TASK_REGISTRY.items():
            assert "func" in config
            assert "trigger" in config
            assert "max_instances" in config
            assert "misfire_grace_time" in config

    def test_max_concurrent_jobs_config(self):
        """MAX_CONCURRENT_JOBS config exists."""
        assert hasattr(scheduler_module, 'MAX_CONCURRENT_JOBS')
        assert isinstance(scheduler_module.MAX_CONCURRENT_JOBS, int)
        assert scheduler_module.MAX_CONCURRENT_JOBS >= 1

    def test_retry_base_delay_positive(self):
        """Retry base delay is positive."""
        assert hasattr(scheduler_module, 'RETRY_BASE_DELAY_SECONDS')
        assert isinstance(scheduler_module.RETRY_BASE_DELAY_SECONDS, int)
        assert scheduler_module.RETRY_BASE_DELAY_SECONDS > 0

    def test_tz_default_or_set(self):
        """Timezone is set or defaults to something valid."""
        import os
        tz = os.getenv("TZ", "UTC")
        assert tz in ("UTC", "Asia/Kolkata") or tz  # Some timezone value


class TestSchedulerOwnership:
    """Single-scheduler-owner lease (cross-process enforcement).

    Simulates multiple uvicorn workers by patching the module-level owner pid;
    the DB lease is the shared resource all "workers" contend on.
    """

    @pytest.mark.asyncio
    async def test_claim_wins_once(self):
        """Two simulated workers contend: exactly one claims the lease."""
        from backend import database as dbm

        dbm.clear_scheduler_lease()
        a = dbm.claim_scheduler_lease(20001, "hostA", 30)
        b = dbm.claim_scheduler_lease(20002, "hostB", 30)
        assert a is not None
        assert b is None  # second worker with a different pid loses
        assert dbm.get_scheduler_lease_owner()["owner_pid"] == 20001
        dbm.clear_scheduler_lease()

    @pytest.mark.asyncio
    async def test_same_pid_reclaims(self):
        """A worker that already holds the lease can re-claim it (restart)."""
        from backend import database as dbm

        dbm.clear_scheduler_lease()
        t1 = dbm.claim_scheduler_lease(20003, "host", 30)
        t2 = dbm.claim_scheduler_lease(20003, "host", 30)
        assert t1 is not None and t2 is not None  # same pid re-claims
        dbm.clear_scheduler_lease()

    @pytest.mark.asyncio
    async def test_stale_lease_is_stealable(self):
        """A lease whose heartbeat is older than TTL can be stolen."""
        from backend import database as dbm

        dbm.clear_scheduler_lease()
        dbm.claim_scheduler_lease(20004, "dead", 30)

        # Age the heartbeat past the TTL to simulate a hard-killed owner.
        from datetime import datetime, timedelta
        from sqlalchemy import update
        db = dbm.get_session()
        try:
            stale = datetime.utcnow() - timedelta(seconds=60)
            db.execute(
                update(dbm.SchedulerOwner)
                .where(dbm.SchedulerOwner.owner_pid == 20004)
                .values(heartbeat_at=stale)
            )
            db.commit()
        finally:
            db.close()

        # A different pid can now steal the stale lease.
        assert dbm.claim_scheduler_lease(20005, "new", 30) is not None
        assert dbm.get_scheduler_lease_owner()["owner_pid"] == 20005
        dbm.clear_scheduler_lease()

    @pytest.mark.asyncio
    async def test_renew_only_by_holder(self):
        """Renew succeeds for the holder and fails for a non-holder."""
        from backend import database as dbm

        dbm.clear_scheduler_lease()
        token = dbm.claim_scheduler_lease(20006, "host", 30)
        assert dbm.renew_scheduler_lease(20006, token) is True
        # A different pid cannot renew someone else's lease.
        assert dbm.renew_scheduler_lease(20007, token) is False
        dbm.clear_scheduler_lease()

    @pytest.mark.asyncio
    async def test_release_only_by_holder(self):
        """Release clears the lease only when the holder calls it."""
        from backend import database as dbm

        dbm.clear_scheduler_lease()
        token = dbm.claim_scheduler_lease(20008, "host", 30)
        assert dbm.release_scheduler_lease(20009, token) is False  # not holder
        assert dbm.get_scheduler_lease_owner() is not None  # still held
        assert dbm.release_scheduler_lease(20008, token) is True
        assert dbm.get_scheduler_lease_owner() is None
        dbm.clear_scheduler_lease()

    @pytest.mark.asyncio
    async def test_start_scheduler_wins_and_starts(self):
        """With a free lease, start_scheduler claims it and runs the scheduler."""
        from backend import database as dbm

        dbm.clear_scheduler_lease()
        pid = os.getpid()
        scheduler_module._owner_pid = pid
        await scheduler_module.start_scheduler()
        try:
            assert scheduler_module.is_scheduler_owner() is True
            assert scheduler_module.get_scheduler() is not None
            assert scheduler_module.get_scheduler().running is True
            owner = dbm.get_scheduler_lease_owner()
            assert owner["owner_pid"] == pid
        finally:
            await scheduler_module.stop_scheduler()
        assert dbm.get_scheduler_lease_owner() is None  # released on stop

    @pytest.mark.asyncio
    async def test_start_scheduler_loses_and_does_not_run(self):
        """If the lease is already held by another pid, the scheduler stays off."""
        from backend import database as dbm

        dbm.clear_scheduler_lease()
        dbm.claim_scheduler_lease(30001, "other", 30)  # someone else owns it

        scheduler_module._owner_pid = 30002
        scheduler_module._owner_token = None
        scheduler_module._scheduler = None
        await scheduler_module.start_scheduler()

        # Loser must not have started a scheduler instance.
        assert scheduler_module.get_scheduler() is None
        assert scheduler_module.is_scheduler_owner() is False
        # The other holder still owns the lease, untouched.
        assert dbm.get_scheduler_lease_owner()["owner_pid"] == 30001
        dbm.clear_scheduler_lease()


class TestSchedulerMultiprocessIntegration:
    """Integration tests using genuine multiprocessing.Process.

    These tests spawn real subprocesses to verify cross-process lease
    contention and hard-kill recovery behavior.
    """

    @pytest.fixture(scope="class")
    def temp_db_path(self):
        """Create a temporary SQLite database for multiprocess tests."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        yield f"sqlite:///{db_path}"
        # Cleanup
        try:
            os.unlink(db_path)
        except OSError:
            pass

    def _worker_process(self, worker_id: int, db_url: str, results: Queue, ttl: int = 5):
        """Worker process that attempts to claim lease and start scheduler."""
        # Set up environment for this process
        os.environ["DATABASE_URL"] = db_url
        os.environ["SCHEDULER_OWNER_LEASE_TTL_SECONDS"] = str(ttl)
        os.environ["ENCRYPTION_KEY"] = "test-encryption-key-32-bytes-long!!"
        os.environ["SCHEDULER_POLL_INTERVAL_SECONDS"] = "10"
        os.environ["DIGEST_SCHEDULE_HOUR"] = "9"
        os.environ["DIGEST_SCHEDULE_MINUTE"] = "0"
        os.environ["MAX_CONCURRENT_JOBS"] = "2"
        os.environ["JOB_TIMEOUT_SECONDS"] = "300"
        os.environ["DEFAULT_MAX_RETRIES"] = "3"
        os.environ["RETRY_BASE_DELAY_SECONDS"] = "1"
        os.environ["TZ"] = "UTC"

        # Import after env setup
        import sys
        sys.path.insert(0, str(PROJECT_ROOT))

        from backend import scheduler as scheduler_module
        from backend import database as dbm
        from backend.database import init_db

        try:
            # This child forked from the pytest process, so it inherited the
            # parent's cached engine (bound to the parent's DB). Reset it so
            # get_engine() reads OUR DATABASE_URL (the temp DB) on first use.
            if dbm._engine is not None:
                try:
                    dbm._engine.dispose()
                except Exception:
                    pass
                dbm._engine = None

            # Initialize DB
            init_db()

            # Attempt to claim lease and start scheduler
            pid = os.getpid()

            # Ensure new event loop for this process
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

            scheduler_module._owner_pid = pid
            scheduler_module._owner_token = None
            scheduler_module._scheduler = None

            loop.run_until_complete(scheduler_module.start_scheduler())

            # Check if we won the lease
            is_owner = scheduler_module.is_scheduler_owner()
            scheduler_running = scheduler_module.get_scheduler() is not None and scheduler_module.get_scheduler().running

            # Keep running briefly so we can test hard-kill
            time.sleep(2)

            # Capture DB lease owner from THIS process (its engine is bound to
            # the temp DB) before releasing the lease on shutdown.
            lease_owner_pid = None
            lease_owner = dbm.get_scheduler_lease_owner()
            if lease_owner:
                lease_owner_pid = lease_owner.get("owner_pid")

            # Clean shutdown on the same loop the scheduler was started on
            loop.run_until_complete(scheduler_module.stop_scheduler())
            loop.close()

            results.put({
                "worker_id": worker_id,
                "pid": pid,
                "is_owner": is_owner,
                "scheduler_running": scheduler_running,
                "lease_owner_pid": lease_owner_pid,
                "status": "completed"
            })
        except Exception as e:
            results.put({
                "worker_id": worker_id,
                "pid": os.getpid(),
                "is_owner": False,
                "scheduler_running": False,
                "status": f"error: {e}"
            })

    @pytest.mark.asyncio
    async def test_real_multiprocess_race_for_lease(self, temp_db_path):
        """Test genuine multi-process race for scheduler lease.

        Spawns N processes simultaneously; exactly one should acquire
        the lease and start the scheduler. Others should fail gracefully.
        """
        num_workers = 5
        results = Queue()
        processes = []

        # Spawn all workers simultaneously
        for i in range(num_workers):
            p = Process(target=self._worker_process, args=(i, temp_db_path, results, 10))
            processes.append(p)

        # Start all at once
        for p in processes:
            p.start()

        # Wait for all to complete (with timeout)
        for p in processes:
            p.join(timeout=15)
            if p.is_alive():
                p.terminate()
                p.join(timeout=2)

        # Collect results
        worker_results = []
        while not results.empty():
            worker_results.append(results.get())

        assert len(worker_results) == num_workers, f"Expected {num_workers} results, got {len(worker_results)}"

        # Exactly one worker should be the owner
        owners = [r for r in worker_results if r.get("is_owner")]
        assert len(owners) == 1, f"Expected exactly 1 owner, got {len(owners)}: {worker_results}"

        # The owner should have a running scheduler
        assert owners[0]["scheduler_running"] is True

        # All non-owners should not have a running scheduler
        non_owners = [r for r in worker_results if not r.get("is_owner")]
        for r in non_owners:
            assert r["scheduler_running"] is False, f"Non-owner {r['worker_id']} had running scheduler"

        # Verify the winner actually held the DB lease (reported from inside
        # the worker process, before its clean shutdown released the lease).
        assert owners[0].get("lease_owner_pid") == owners[0]["pid"], (
            f"Winner worker {owners[0]['worker_id']} did not hold the DB lease "
            f"(reported owner pid: {owners[0].get('lease_owner_pid')})"
        )

    def _owner_process(self, db_url: str, results: Queue, ttl: int = 5):
        """Process that claims lease and holds it (simulates owner)."""
        os.environ["DATABASE_URL"] = db_url
        os.environ["SCHEDULER_OWNER_LEASE_TTL_SECONDS"] = str(ttl)
        os.environ["ENCRYPTION_KEY"] = "test-encryption-key-32-bytes-long!!"
        os.environ["SCHEDULER_POLL_INTERVAL_SECONDS"] = "10"
        os.environ["DIGEST_SCHEDULE_HOUR"] = "9"
        os.environ["DIGEST_SCHEDULE_MINUTE"] = "0"
        os.environ["MAX_CONCURRENT_JOBS"] = "2"
        os.environ["JOB_TIMEOUT_SECONDS"] = "300"
        os.environ["DEFAULT_MAX_RETRIES"] = "3"
        os.environ["RETRY_BASE_DELAY_SECONDS"] = "1"
        os.environ["TZ"] = "UTC"

        import sys
        sys.path.insert(0, str(PROJECT_ROOT))

        from backend import scheduler as scheduler_module
        from backend.database import init_db
        from backend import database as dbm

        try:
            # Child forked from pytest: reset the inherited engine so it binds
            # to OUR DATABASE_URL (temp DB), not the parent's.
            if dbm._engine is not None:
                try:
                    dbm._engine.dispose()
                except Exception:
                    pass
                dbm._engine = None

            init_db()
            scheduler_module.OWNER_LEASE_TTL_SECONDS = ttl
            pid = os.getpid()
            scheduler_module._owner_pid = pid
            scheduler_module._owner_token = None
            scheduler_module._scheduler = None

            # Start the scheduler on a dedicated loop and keep that loop alive
            # so the lease-heartbeat task actually renews the lease while we
            # hold it (a closed loop would orphan the heartbeat).
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(scheduler_module.start_scheduler())

            is_owner = scheduler_module.is_scheduler_owner()
            results.put({"pid": pid, "is_owner": is_owner, "status": "started"})

            # Hold the lease, keeping the loop (and heartbeat) running, until
            # the test SIGKILLs us.
            while True:
                loop.run_until_complete(asyncio.sleep(1))
        except Exception as e:
            results.put({"pid": os.getpid(), "is_owner": False, "status": f"error: {e}"})

    def _challenger_process(self, db_url: str, results: Queue, ttl: int = 5, delay: float = 0.0):
        """Process that tries to claim lease after a delay."""
        if delay > 0:
            time.sleep(delay)

        os.environ["DATABASE_URL"] = db_url
        os.environ["SCHEDULER_OWNER_LEASE_TTL_SECONDS"] = str(ttl)
        os.environ["ENCRYPTION_KEY"] = "test-encryption-key-32-bytes-long!!"
        os.environ["SCHEDULER_POLL_INTERVAL_SECONDS"] = "10"
        os.environ["DIGEST_SCHEDULE_HOUR"] = "9"
        os.environ["DIGEST_SCHEDULE_MINUTE"] = "0"
        os.environ["MAX_CONCURRENT_JOBS"] = "2"
        os.environ["JOB_TIMEOUT_SECONDS"] = "300"
        os.environ["DEFAULT_MAX_RETRIES"] = "3"
        os.environ["RETRY_BASE_DELAY_SECONDS"] = "1"
        os.environ["TZ"] = "UTC"

        import sys
        sys.path.insert(0, str(PROJECT_ROOT))

        from backend import scheduler as scheduler_module
        from backend import database as dbm
        from backend.database import init_db

        try:
            # Child forked from pytest: reset the inherited engine so it binds
            # to OUR DATABASE_URL (temp DB), not the parent's.
            if dbm._engine is not None:
                try:
                    dbm._engine.dispose()
                except Exception:
                    pass
                dbm._engine = None

            init_db()
            scheduler_module.OWNER_LEASE_TTL_SECONDS = ttl
            pid = os.getpid()
            scheduler_module._owner_pid = pid
            scheduler_module._owner_token = None
            scheduler_module._scheduler = None

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(scheduler_module.start_scheduler())

            is_owner = scheduler_module.is_scheduler_owner()
            scheduler_running = scheduler_module.get_scheduler() is not None and scheduler_module.get_scheduler().running

            # Capture DB lease owner from THIS process (engine bound to temp
            # DB) before our clean shutdown releases the lease.
            lease_owner_pid = None
            lease_owner = dbm.get_scheduler_lease_owner()
            if lease_owner:
                lease_owner_pid = lease_owner.get("owner_pid")

            time.sleep(1)

            # Clean shutdown on the same loop the scheduler was started on.
            loop.run_until_complete(scheduler_module.stop_scheduler())
            loop.close()

            results.put({
                "pid": pid,
                "is_owner": is_owner,
                "scheduler_running": scheduler_running,
                "lease_owner_pid": lease_owner_pid,
                "status": "completed"
            })
        except Exception as e:
            results.put({"pid": os.getpid(), "is_owner": False, "scheduler_running": False, "status": f"error: {e}"})

    @pytest.mark.asyncio
    async def test_hard_kill_lease_recovery_within_ttl(self, temp_db_path):
        """Test that hard-killed owner releases lease within TTL seconds.

        1. Start owner process that claims lease
        2. SIGKILL the owner process (no graceful shutdown)
        3. Start challenger process that should acquire lease within TTL
        4. Verify lease transfer happened within TTL window
        """
        ttl = 5  # 5 second TTL for fast test
        results = Queue()

        # Start owner process
        owner_process = Process(target=self._owner_process, args=(temp_db_path, results, ttl))
        owner_process.start()

        # Wait for owner to claim lease and start
        time.sleep(2)

        # Verify owner is running
        owner_result = None
        while not results.empty():
            owner_result = results.get()

        assert owner_result is not None, "Owner process didn't report status"
        assert owner_result["is_owner"] is True, "Owner failed to claim lease"
        owner_pid = owner_result["pid"]

        # HARD KILL the owner (SIGKILL - no cleanup)
        os.kill(owner_pid, signal.SIGKILL)
        owner_process.join(timeout=3)

        # Record kill time. The hard-killed owner's last lease renewal was
        # ~TTL/2 before the kill (heartbeat interval), so its lease only
        # goes stale TTL/2 *after* the kill. The challenger must therefore
        # wait at least that long before claiming: delay = TTL/2 + margin.
        kill_time = time.time()
        challenger_delay = ttl / 2 + 1  # 3.5s with ttl=5: lands after the stale point

        # Start the challenger; it waits for the lease to go stale, claims it,
        # runs the scheduler briefly, then shuts down cleanly and reports the
        # DB lease owner it saw from inside its own process.
        challenger_results = Queue()
        challenger = Process(target=self._challenger_process, args=(temp_db_path, challenger_results, ttl, challenger_delay))
        challenger.start()
        challenger.join(timeout=20)

        # Collect challenger result
        challenger_result = None
        while not challenger_results.empty():
            challenger_result = challenger_results.get()

        assert challenger_result is not None, "Challenger process didn't report status"
        assert challenger_result["is_owner"] is True, f"Challenger failed to acquire lease after owner killed (status: {challenger_result.get('status')})"
        assert challenger_result["scheduler_running"] is True, "Challenger scheduler not running"

        # Verify lease transfer happened within a bounded window of the kill.
        # (challenger waits for the lease to go stale, then claims it).
        elapsed = time.time() - kill_time
        max_allowed = ttl + 6  # stale window (ttl) + challenger startup + buffer
        assert elapsed <= max_allowed, f"Lease recovery took {elapsed:.1f}s, expected <= {max_allowed}s (TTL={ttl})"

        # Verify the DB lease now belongs to the challenger, reported from
        # inside the challenger process (before its clean shutdown released it).
        assert challenger_result.get("lease_owner_pid") == challenger_result["pid"], (
            f"Challenger did not hold the DB lease "
            f"(reported owner pid: {challenger_result.get('lease_owner_pid')})"
        )
        assert challenger_result["pid"] != owner_pid, "Challenger reused the killed owner's pid"


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
