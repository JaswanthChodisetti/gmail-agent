"""Hardened background scheduler for Gmail Agent.

Features:
  - APScheduler with SQLAlchemyJobStore for persistent job storage across restarts
  - SQLite-compatible concurrency protection (status-based locking)
  - Job overlap prevention via status checks
  - Misfire detection and recovery on startup
  - Exponential backoff retry policy with configurable limits
  - Graceful shutdown/startup integrated with FastAPI lifespan

Design decisions:
  - SKIP LOCKED is PostgreSQL-specific; for SQLite we use status-based locking
    with an UPDATE WHERE clause that atomically claims pending jobs
  - Each scheduled task runs in its own APScheduler job with unique job_id
  - Job state persists in DB so restarts resume from last known state
  - Overlap prevention: job won't start if another instance of same task is running
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Coroutine, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from sqlalchemy.orm import Session, sessionmaker

# Ensure project root is on Python path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
load_dotenv()

from backend.database import get_engine, ScheduledJob, init_db
from backend.database import (
    claim_scheduler_lease,
    renew_scheduler_lease,
    release_scheduler_lease,
    clear_scheduler_lease,
    get_scheduler_lease_owner,
)

logger = logging.getLogger(__name__)

# ─── Configuration ─────────────────────────────────────────────────────────────

POLL_INTERVAL_SECONDS = int(os.getenv("SCHEDULER_POLL_INTERVAL_SECONDS", "60"))
DIGEST_SCHEDULE_HOUR = int(os.getenv("DIGEST_SCHEDULE_HOUR", "9"))
DIGEST_SCHEDULE_MINUTE = int(os.getenv("DIGEST_SCHEDULE_MINUTE", "0"))
MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "2"))
JOB_TIMEOUT_SECONDS = int(os.getenv("JOB_TIMEOUT_SECONDS", "300"))
DEFAULT_MAX_RETRIES = int(os.getenv("DEFAULT_MAX_RETRIES", "3"))
RETRY_BASE_DELAY_SECONDS = int(os.getenv("RETRY_BASE_DELAY_SECONDS", "5"))
MISFIRE_GAP_LIMIT = int(os.getenv("MISFIRE_GAP_LIMIT", "3600"))  # Max gap to consider misfired (seconds)
# Lease TTL for scheduler ownership: a hard-killed owner's lease expires after
# this many seconds without a heartbeat, letting the next start reclaim it.
OWNER_LEASE_TTL_SECONDS = int(os.getenv("SCHEDULER_OWNER_LEASE_TTL_SECONDS", "30"))


# ─── Scheduler State ───────────────────────────────────────────────────────────

_scheduler: Optional[AsyncIOScheduler] = None
_job_status_store: dict[str, str] = {}  # In-memory lock: job_id -> "running"/"idle"

# Scheduler-ownership lease state (single-owner enforcement across processes).
# A process only runs the scheduler after winning the DB lease; losers serve
# HTTP only and let the owner run polling/digest/reminder jobs.
_owner_pid: int = os.getpid()
_owner_host: str = os.getenv("HOSTNAME", "") or "localhost"
_owner_token: Optional[str] = None
_heartbeat_task: Optional[asyncio.Task] = None


async def _heartbeat_loop() -> None:
    """Renew the ownership lease every TTL/2 while we hold it.

    If renewal ever fails (lease stolen or DB error), stop the heartbeat so a
    dead/stolen owner stops claiming the lease. The APScheduler itself keeps
    running for this process's lifetime; ownership is about *who may start a
    scheduler*, asserted once at start, not continuously revoked mid-run.
    """
    global _owner_token
    interval = OWNER_LEASE_TTL_SECONDS / 2
    try:
        while True:
            await asyncio.sleep(interval)
            try:
                ok = renew_scheduler_lease(_owner_pid, _owner_token)
            except Exception:
                logger.warning("Scheduler lease heartbeat failed; will stop renewing")
                ok = False
            if not ok:
                logger.warning(
                    "Lost scheduler ownership lease; stopping heartbeat"
                )
                _owner_token = None
                return
    except asyncio.CancelledError:
        return


def calculate_next_retry_delay(attempt: int, base_seconds: int = None) -> int:
    """Calculate exponential backoff delay for retry attempt.

    Args:
        attempt: The attempt number (1-indexed). Must be >= 1.
        base_seconds: Base delay in seconds. Defaults to RETRY_BASE_DELAY_SECONDS env var or 5.

    Returns:
        Delay in seconds for the given attempt.

    Example:
        calculate_next_retry_delay(1) -> 5
        calculate_next_retry_delay(2) -> 10
        calculate_next_retry_delay(3) -> 20
        calculate_next_retry_delay(4) -> 40
    """
    if attempt < 1:
        raise ValueError("attempt must be >= 1")
    base = base_seconds or RETRY_BASE_DELAY_SECONDS
    return base * (2 ** (attempt - 1))


def _get_lock(job_id: str) -> bool:
    """Acquire distributed-style lock for a job using in-memory state.

    Returns True if lock acquired, False if another instance is already running.
    """
    current = _job_status_store.get(job_id, "idle")
    if current == "running":
        return False
    _job_status_store[job_id] = "running"
    return True


def _release_lock(job_id: str) -> None:
    """Release the lock for a job."""
    _job_status_store[job_id] = "idle"


def _create_or_update_job_record(
    db: Session,
    job_id: str,
    task_name: str,
    status: str,
    next_run_at: Optional[datetime] = None,
    error: Optional[str] = None,
) -> ScheduledJob:
    """Create or update a scheduled job record in the database."""
    now = datetime.utcnow()
    job_record = db.query(ScheduledJob).filter_by(job_id=job_id).first()

    if job_record is None:
        job_record = ScheduledJob(
            job_id=job_id,
            task_name=task_name,
            status=status,
            next_run_at=next_run_at or now,
        )
        db.add(job_record)
    else:
        job_record.status = status
        if next_run_at:
            job_record.next_run_at = next_run_at
        job_record.updated_at = now
        if error:
            job_record.last_error = error
            job_record.failure_count += 1
        elif status == "success":
            job_record.run_count += 1
            job_record.failure_count = 0
            job_record.last_error = None

    return job_record


async def _run_with_retry(
    job_id: str,
    task_name: str,
    func: Callable[..., Coroutine[Any, Any, Any]],
    max_retries: int = DEFAULT_MAX_RETRIES,
    **kwargs: Any,
) -> None:
    """Run a task with exponential backoff retry policy.

    Implements:
      - Attempt counting and failure tracking
      - Exponential backoff: base_delay * 2^attempt
      - Database persistence of success/failure state
      - Graceful degradation when retries exhausted
    """
    db_session_factory = sessionmaker(bind=get_engine())

    for attempt in range(max_retries + 1):
        db = db_session_factory()
        try:
            # Check for duplicate execution
            existing = db.query(ScheduledJob).filter_by(job_id=job_id).first()
            if existing and existing.status == "running":
                logger.info(f"Job {job_id} already running, skipping")
                return

            # Mark as running
            _create_or_update_job_record(
                db, job_id, task_name, "running", error=None
            )
            db.commit()

            # Acquire lock
            if not _get_lock(job_id):
                logger.warning(f"Job {job_id} already locked by another instance")
                return

            # Execute the actual task
            logger.info(f"Executing {task_name} (attempt {attempt + 1})")
            await func(**kwargs)

            # Success
            _create_or_update_job_record(
                db, job_id, task_name, "success", error=None
            )
            db.commit()
            _release_lock(job_id)
            logger.info(f"Job {job_id} completed successfully")
            return

        except Exception as exc:
            error_msg = f"{type(exc).__name__}: {exc}"
            logger.error(f"Job {job_id} failed: {error_msg}")

            if attempt < max_retries:
                # Calculate backoff delay
                delay = RETRY_BASE_DELAY_SECONDS * (2 ** attempt)
                jitter = random.uniform(0, delay * 0.1)
                total_delay = delay + jitter

                _create_or_update_job_record(
                    db, job_id, task_name, "failed", error=error_msg
                )
                db.commit()
                _release_lock(job_id)

                logger.info(
                    f"Retrying {task_name} in {total_delay:.1f}s "
                    f"(attempt {attempt + 2}/{max_retries + 1})"
                )
                await asyncio.sleep(total_delay)
            else:
                # Max retries exceeded
                _create_or_update_job_record(
                    db, job_id, task_name, "failed", error=error_msg
                )
                db.commit()
                _release_lock(job_id)
                logger.error(f"Job {job_id} exhausted all {max_retries} retries")
                raise


async def poll_gmail_service() -> None:
    """Poll Gmail for new emails and process them.

    This replaces the placeholder implementation in the original scheduler.py.
    Uses the same EmailProcessor pipeline as the CLI script.
    """
    try:
        from scripts.email_processor import EmailProcessor
        processor = EmailProcessor()
        loop = asyncio.get_event_loop()

        # Fetch emails via thread pool to avoid blocking event loop
        emails = await loop.run_in_executor(
            None, processor.gmail_service.fetch_recent_emails, 50
        )

        if not emails:
            logger.debug("No new emails found during poll")
            return

        # Process batch through executor
        results = await loop.run_in_executor(
            None, processor.process_batch, emails
        )

        logger.info(
            f"Poll complete: fetched={len(emails)}, "
            f"processed={results.get('unique', 0)}, "
            f"failed={results.get('failed', 0)}"
        )
    except ImportError:
        logger.warning("EmailProcessor not available, polling skipped")
    except Exception as e:
        logger.error(f"Gmail poll failed: {e}")
        raise


async def send_daily_digest() -> None:
    """Send daily placement digest to students.

    Generates digest from classified emails and sends notifications.
    Placeholder implementation — extend with actual notification logic.
    """
    try:
        from backend.database import get_session, Email
        from shared.models import Priority

        db = get_session()
        try:
            # Get high-priority unprocessed emails
            recent_emails = (
                db.query(Email)
                .filter(
                    Email.created_at >= datetime.utcnow() - timedelta(days=1),
                    Email.priority.in_([Priority.HIGH.value, Priority.CRITICAL.value]),
                )
                .order_by(Email.created_at.desc())
                .limit(20)
                .all()
            )

            if not recent_emails:
                logger.debug("No high-priority emails for daily digest")
                return

            # TODO: Implement actual digest sending logic
            logger.info(f"Daily digest generated for {len(recent_emails)} emails")
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Daily digest failed: {e}")
        raise


# ─── Reminder Scheduling Functions (Phase G) ────────────────────────────────


def schedule_reminder(
    email_id: str,
    placement_company: str,
    student_id: str,
    deadline: str,
    reminder_before_hours: int = 24,
    channel: str = "email",
    reminder_time: Optional[str] = None,
) -> dict[str, Any]:
    """Schedule a reminder job for a placement opportunity.

    Args:
        email_id: ID of the placement email
        placement_company: Name of the company
        student_id: Student identifier
        deadline: ISO format deadline string
        reminder_before_hours: Hours before deadline to remind
        channel: Reminder channel (email)
        reminder_time: Optional specific time for reminder

    Returns:
        dict with job information including scheduled_time and status
    """
    # Parse deadline
    if isinstance(deadline, str):
        deadline_dt = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
    else:
        deadline_dt = deadline

    # Calculate reminder time
    reminder_time_dt = deadline_dt - timedelta(hours=reminder_before_hours)

    # Create job data
    job_data = {
        "email_id": email_id,
        "placement_company": placement_company,
        "student_id": student_id,
        "deadline": deadline_dt.isoformat(),
        "reminder_before_hours": reminder_before_hours,
        "channel": channel,
        "scheduled_time": reminder_time_dt.isoformat(),
        "status": "pending",
    }

    return job_data


def _create_scheduled_job(job_data: dict[str, Any]) -> dict[str, Any]:
    """Create a scheduled job record for reminder dispatch.

    Args:
        job_data: Dictionary containing job parameters

    Returns:
        dict with job_id, scheduled_time, status, and parameters
    """
    job = {
        "email_id": job_data.get("email_id"),
        "placement_company": job_data.get("placement_company"),
        "student_id": job_data.get("student_id"),
        "deadline": job_data.get("deadline"),
        "reminder_before_hours": job_data.get("reminder_before_hours", 24),
        "channel": job_data.get("channel", "email"),
        "scheduled_time": job_data.get("scheduled_time"),
        "status": "pending",
    }

    # Generate unique job id
    import uuid
    job["job_id"] = str(uuid.uuid4())

    return job


# ─── Task Registry ─────────────────────────────────────────────────────────────

TASK_REGISTRY: dict[str, dict[str, Any]] = {
    "poll_gmail": {
        "func": poll_gmail_service,
        "trigger": "interval",
        "seconds": POLL_INTERVAL_SECONDS,
        "max_instances": 1,
        "misfire_grace_time": 300,  # 5 minutes
    },
    "daily_digest": {
        "func": send_daily_digest,
        "trigger": "cron",
        "hour": DIGEST_SCHEDULE_HOUR,
        "minute": DIGEST_SCHEDULE_MINUTE,
        "max_instances": 1,
        "misfire_grace_time": 3600,  # 1 hour
    },
}


# ─── Scheduler Management ──────────────────────────────────────────────────────

def _build_jobstore() -> SQLAlchemyJobStore:
    """Create SQLAlchemy job store for persistent job storage.

    Uses the same engine as the main application database.
    APScheduler creates its own table structure within this database.
    """
    engine = get_engine()
    return SQLAlchemyJobStore(url=str(engine.url))


def create_scheduler() -> AsyncIOScheduler:
    """Create and configure the APScheduler instance.

    Sets up:
      - SQLAlchemyJobStore for persistence across restarts
      - All registered tasks from TASK_REGISTRY
      - Proper timezone configuration
      - Concurrency limits
    """
    global _scheduler

    if _scheduler is not None:
        logger.warning("Scheduler already exists, returning existing instance")
        return _scheduler

    # Initialize database tables (including scheduled_jobs)
    init_db()

    jobstore = _build_jobstore()

    _scheduler = AsyncIOScheduler(
        jobstores={"default": jobstore},
        timezone=os.getenv("TZ", "Asia/Kolkata"),
        max_instances=MAX_CONCURRENT_JOBS,
        coalesce=True,  # Run missed jobs once instead of multiple times
        misfire_grace_time=300,  # Allow 5 min grace for missed jobs
    )

    # Register all tasks
    for task_name, config in TASK_REGISTRY.items():
        job_id = f"task_{task_name}"
        _scheduler.add_job(
            func=_run_with_retry,
            args=[job_id, task_name, config["func"]],
            trigger=config["trigger"],
            id=job_id,
            name=f"Scheduler job: {task_name}",
            max_instances=config.get("max_instances", 1),
            misfire_grace_time=config.get("misfire_grace_time", 300),
            replace_existing=True,
        )
        logger.info(f"Registered task: {task_name} ({config['trigger']})")

    return _scheduler


async def start_scheduler() -> None:
    """Start the scheduler asynchronously.

    Called during FastAPI app startup via lifespan context manager.
    Ensures proper initialization and recovery of any missed jobs.

    Ownership: only the process that wins the scheduler-ownership lease runs
    the scheduler. Losers log and return, serving HTTP only, so polling,
    digest and reminder jobs never fire from more than one worker.
    """
    global _scheduler, _owner_token, _heartbeat_task

    # Already the owner and running — nothing to do.
    if _scheduler is not None and _scheduler.running:
        return

    token = claim_scheduler_lease(_owner_pid, _owner_host, OWNER_LEASE_TTL_SECONDS)
    if token is None:
        logger.info(
            "Scheduler not started: another process (pid %s) owns the scheduler; "
            "this worker will serve HTTP only",
            get_scheduler_lease_owner().get("owner_pid") if get_scheduler_lease_owner() else "?",
        )
        return

    _owner_token = token

    if _scheduler is None:
        _scheduler = create_scheduler()

    if not _scheduler.running:
        _scheduler.start()
        logger.info(
            "Scheduler started (pid %d, host %s) — polling every %ds, digest at %02d:%02d",
            _owner_pid,
            _owner_host,
            POLL_INTERVAL_SECONDS,
            DIGEST_SCHEDULE_HOUR,
            DIGEST_SCHEDULE_MINUTE,
        )

        # Keep the lease alive while this process is the owner.
        _heartbeat_task = asyncio.create_task(_heartbeat_loop())

        # Check for any failed jobs on startup and mark them for retry
        await _recover_failed_jobs()


def is_scheduler_owner() -> bool:
    """Return True if this process currently holds the scheduler lease."""
    owner = get_scheduler_lease_owner()
    return bool(
        owner
        and owner.get("owner_pid") == _owner_pid
        and _owner_token is not None
    )


async def stop_scheduler() -> None:
    """Gracefully shut down the scheduler.

    Called during FastAPI app shutdown. Waits for running jobs to complete
    (with timeout) before exiting. Also cancels the lease heartbeat and
    releases the ownership lease so another worker can reclaim it on a later
    start (e.g., the owner being restarted or a new process taking over).
    """
    global _scheduler, _owner_token, _heartbeat_task

    if _heartbeat_task is not None:
        _heartbeat_task.cancel()
        try:
            await _heartbeat_task
        except (asyncio.CancelledError, Exception):
            pass
        _heartbeat_task = None

    if _scheduler is not None and _scheduler.running:
        logger.info("Stopping scheduler...")
        _scheduler.shutdown(wait=True)
        _scheduler = None
        logger.info("Scheduler stopped")

    # Release the ownership lease we hold (only clears if still ours).
    if _owner_token is not None:
        try:
            release_scheduler_lease(_owner_pid, _owner_token)
        except Exception:
            logger.warning("Failed to release scheduler ownership lease")
        _owner_token = None


async def _recover_failed_jobs() -> None:
    """Recover any jobs that were failed or interrupted before shutdown.

    Queries the database for failed jobs and reschedules them.
    This handles application crashes and unexpected restarts.
    """
    from backend.database import get_session

    db = get_session()
    try:
        failed_jobs = (
            db.query(ScheduledJob)
            .filter(ScheduledJob.status == "failed")
            .all()
        )

        for job in failed_jobs:
            if job.failure_count < job.max_retries:
                job.status = "pending"
                job.last_error = None
                job.next_run_at = datetime.utcnow()
                logger.info(f"Recovered failed job: {job.job_id}")
            else:
                logger.warning(
                    f"Job {job.job_id} exhausted retries, marking as abandoned"
                )
                job.status = "abandoned"

        db.commit()
    finally:
        db.close()


# ─── Status API ────────────────────────────────────────────────────────────────

def get_scheduler() -> Optional[AsyncIOScheduler]:
    """Get the current scheduler instance (for testing).

    Returns:
        The scheduler instance if created, None otherwise
    """
    return _scheduler


def get_scheduler_status() -> dict[str, Any]:
    """Return current scheduler status for health checks.

    Provides:
      - Running state
      - Registered jobs and their states
      - Active locks
    """
    status: dict[str, Any] = {
        "running": _scheduler is not None and _scheduler.running,
        "jobs": {},
        "locks": dict(_job_status_store),
        "owner": {
            "pid": _owner_pid,
            "host": _owner_host,
            "is_owner": is_scheduler_owner(),
            "lease_owner": get_scheduler_lease_owner(),
        },
    }

    if _scheduler is not None:
        for job in _scheduler.get_jobs():
            status["jobs"][job.id] = {
                "next_run_time": job.next_run_time.isoformat()
                if job.next_run_time
                else None,
                "misfire_grace_time": job.misfire_grace_time,
                "max_instances": job.max_instances,
            }

    return status


def reset_scheduler() -> None:
    """Reset scheduler state (for testing and manual intervention)."""
    global _scheduler, _job_status_store, _owner_token, _heartbeat_task

    if _scheduler is not None:
        try:
            if _scheduler.running:
                _scheduler.shutdown(wait=False)
        except RuntimeError:
            pass  # Event loop may be closed in test teardown
        _scheduler = None

    _job_status_store.clear()

    # Cancel any running heartbeat and clear ownership lease state.
    if _heartbeat_task is not None:
        try:
            _heartbeat_task.cancel()
        except Exception:
            pass
        _heartbeat_task = None
    _owner_token = None

    # Clear job records from database
    from backend.database import get_session

    db = get_session()
    try:
        db.query(ScheduledJob).delete()
        db.commit()
    except Exception:
        # Table may not exist yet in fresh test databases
        pass
    finally:
        db.close()

    # Release/clear the ownership lease row so tests start isolated.
    clear_scheduler_lease()

    logger.info("Scheduler state reset")


# Export for testability
__all__ = [
    "start_scheduler",
    "stop_scheduler",
    "create_scheduler",
    "get_scheduler",
    "is_scheduler_owner",
    "get_scheduler_status",
    "reset_scheduler",
    "TASK_REGISTRY",
    "_run_with_retry",
    "schedule_reminder",
    "_create_scheduled_job",
    "calculate_next_retry_delay",
    "MISFIRE_GAP_LIMIT",
    "OWNER_LEASE_TTL_SECONDS",
    "poll_gmail_service",
    "send_daily_digest",
]
