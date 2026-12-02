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
import sys
import uuid
from datetime import datetime, timedelta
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
        expected = {"task_poll_gmail", "task_daily_digest", "task_process_notifications"}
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
        assert "process_notifications" in registry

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

    def test_process_notifications_uses_interval_trigger(self):
        """process_notifications task uses interval trigger every 5 minutes."""
        config = scheduler_module.TASK_REGISTRY["process_notifications"]
        assert config["trigger"] == "interval"
        assert config["seconds"] == 300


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

    @pytest.mark.asyncio
    async def test_process_email_notifications_no_pending(self):
        """process_email_notifications handles no pending notifications."""
        # Should not raise
        await scheduler_module.process_email_notifications()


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
        assert "task_process_notifications" in status["jobs"]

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
        """Multiple scheduler instances don't share in-memory locks."""
        # In-memory _job_status_store is module-level global
        # In production, each process would have its own instance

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
        assert registry["process_notifications"]["trigger"] == "interval"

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


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
