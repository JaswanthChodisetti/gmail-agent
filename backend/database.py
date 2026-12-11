"""Database module for Gmail Agent using SQLAlchemy."""

from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    Boolean,
    Text,
    Float,
    ForeignKey,
    Index,
    UniqueConstraint,
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, sessionmaker
from sqlalchemy import create_engine, Enum as SqlEnum
import threading
import os
from typing import Optional

Base = declarative_base()


# Recruitment stage tracking (Phase 5 & 7)
RECRUITMENT_STAGES = [
    "ANNOUNCED",
    "REGISTRATION_OPEN",
    "PPT_SCHEDULED",
    "ASSESSMENT_SCHEDULED",
    "SHORTLIST_RELEASED",
    "INTERVIEW_SCHEDULED",
    "RESULT_ANNOUNCED",
    "OFFER_RECEIVED",
    "JOINING_PENDING",
]


# Email model - merged from Email and PlacementEmail per finding d29
class Email(Base):
    """Merged Email model with classification, extracted data, priority, and status."""

    __tablename__ = "emails"

    id = Column(Integer, primary_key=True, index=True)
    gmail_message_id = Column(
        String, unique=True, index=True, nullable=False
    )  # Unique constraint per d21/d30
    subject = Column(String, nullable=False)
    body_preview = Column(Text)
    sender = Column(String, nullable=False)
    received_at = Column(DateTime, nullable=False)
    classification = Column(String, nullable=True)  # JSON string - EmailCategory
    extracted_data = Column(Text, nullable=True)  # JSON string - structured fields
    priority = Column(String, nullable=True)  # CRITICAL/HIGH/MEDIUM/LOW/INFO
    status = Column(String, default="NEW")  # NEW, PROCESSING, CLASSIFIED, etc.
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=True)
    deadline_date = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationship to Company
    company = relationship("Company", back_populates="emails")

    # Relationship to Deadline records
    deadlines = relationship("Deadline", back_populates="email", cascade="all, delete-orphan")

    # Relationship to ApplicationChannel records
    application_channels = relationship(
        "ApplicationChannel", back_populates="email", cascade="all, delete-orphan"
    )

    # Relationship to FailedEmail records (dead letter queue)
    failed_entry = relationship("FailedEmail", back_populates="email", cascade="all, delete-orphan")

    # Phase 7: Recruitment stage tracking
    recruitment_stage = Column(String, nullable=True)  # ANNOUNCED, REGISTRATION_OPEN, etc.

    # Phase 8: Personal Gmail Integration - source tracking
    email_source = Column(String, nullable=False, default="college")  # "college" or "personal"

    __table_args__ = (
        UniqueConstraint("gmail_message_id", name="uix_gmail_message_id"),
        Index("ix_emails_priority", "priority"),
        Index("ix_emails_deadline_date", "deadline_date"),
        Index("ix_emails_processed_at", "updated_at"),
        Index("ix_emails_company_id", "company_id"),
        Index("ix_emails_status", "status"),
        Index("ix_emails_recruitment_stage", "recruitment_stage"),
        Index("ix_emails_source", "email_source"),
        # Composite indexes per d30
        Index("ix_emails_status_priority", "status", "priority"),
        Index("ix_emails_source_status", "email_source", "status"),
    )


# Deadline model
class Deadline(Base):
    """Deadline tracking for placement events."""

    __tablename__ = "deadlines"

    id = Column(Integer, primary_key=True, index=True)
    email_id = Column(Integer, ForeignKey("emails.id"), nullable=True)
    title = Column(String, nullable=False)
    deadline = Column(DateTime, nullable=False)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    met = Column(Boolean, default=False)

    email = relationship("Email", back_populates="deadlines")


# Company model
class Company(Base):
    """Company information."""

    __tablename__ = "companies"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)
    description = Column(Text, nullable=True)
    website = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    emails = relationship("Email", back_populates="company")


# Audit log model - per finding d24
class AuditLog(Base):
    """Audit log for settings changes and manual email reprocess."""

    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=datetime.utcnow)
    user_id = Column(String, nullable=True)  # System or user identifier
    action = Column(String, nullable=False)  # e.g., "settings_put", "email_reprocess"
    old_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)
    resource_id = Column(Integer, nullable=True)  # Affected email/resource ID
    resource_type = Column(String(50), nullable=True)  # e.g., "email", "settings"


# Failed emails / dead letter queue - per findings d20/d22
class FailedEmail(Base):
    """Dead letter queue for failed email processing."""

    __tablename__ = "failed_emails"

    id = Column(Integer, primary_key=True, index=True)
    email_id = Column(Integer, ForeignKey("emails.id"), nullable=True)
    error = Column(Text, nullable=False)
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=True)
    moved_at = Column(DateTime, nullable=True)
    # Phase E DLQ fields per d20/d22
    last_retry_at = Column(DateTime, nullable=True)
    recovery_action = Column(String, nullable=True)
    # Status field for tracking failed email state
    status = Column(String, default="pending", nullable=False)  # pending, processing, failed, recovered

    email = relationship("Email", back_populates="failed_entry")

    __table_args__ = (
        Index("ix_failed_emails_status", "status"),
        Index("ix_failed_emails_created_at", "created_at"),
    )


# Application channel tracking per opportunity - per finding d31
class ApplicationChannel(Base):
    """Tracks application channel status for each opportunity.

    Stores mandatory/optional channel status, user confirmation,
    and reminder scheduling for each application platform.
    """

    __tablename__ = "application_channels"

    id = Column(Integer, primary_key=True, index=True)
    email_id = Column(Integer, ForeignKey("emails.id"), nullable=False, index=True)
    channel_type = Column(String, nullable=False)  # "neopat", "company_portal", "email", etc.
    platform_name = Column(String, nullable=True)  # Human-readable platform name
    application_url = Column(String, nullable=True)  # URL for application
    is_mandatory = Column(Boolean, default=True, nullable=False)
    status = Column(String, default="pending")  # pending / applied / completed
    confirmation_timestamp = Column(DateTime, nullable=True)
    reminder_date = Column(DateTime, nullable=True)  # When reminder was set
    reminder_time = Column(String, nullable=True)  # e.g., "09:00", "14:30"
    reminder_advance_minutes = Column(Integer, nullable=True) # e.g., 4320 (3 days)
    notes = Column(Text, nullable=True)  # e.g., "user reason: not listed"
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    email = relationship("Email", back_populates="application_channels")


# Notification model for background notification dispatch - fixes latent import bug in scheduler.py
class Notification(Base):
    """Notification records dispatched by the scheduler to external channels."""

    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)
    email_id = Column(Integer, ForeignKey("emails.id"), nullable=True, index=True)
    recipient_type = Column(String, nullable=False)  # "student_email", "browser", "google"
    recipient_value = Column(String, nullable=False)  # actual address/id
    channel = Column(String, nullable=False)  # "gmail", "calendar", "tasks", "push"
    subject = Column(String, nullable=True)
    body_preview = Column(Text, nullable=True)
    status = Column(String, default="pending", nullable=False)  # pending / sent / failed
    priority = Column(String, nullable=True)  # CRITICAL/HIGH/MEDIUM/LOW
    error = Column(Text, nullable=True)       # Last send error
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    scheduled_at = Column(DateTime, nullable=True)
    sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    email = relationship("Email", backref="notifications")

    __table_args__ = (
        Index("ix_notifications_status", "status"),
        Index("ix_notifications_scheduled_at", "scheduled_at"),
        Index("ix_notifications_channel", "channel"),
        UniqueConstraint("email_id", "recipient_type", "recipient_value", name="uix_notif_target"),
    )


# ============================
# Student Profile Model (Phase 3)
# ============================

class StudentProfile(Base):
    """Student profile for tracking eligibility and preferences."""

    __tablename__ = "student_profiles"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    roll_number = Column(String, unique=True, index=True, nullable=True)
    branch = Column(String, nullable=True)  # e.g., CSE, ECE, MECH
    graduation_year = Column(Integer, nullable=True)  # Expected graduation year
    batch = Column(String, nullable=True)  # e.g., "2027", "BATCH-2027"
    skills = Column(Text, nullable=True)  # JSON text of skill list
    gpa = Column(Float, nullable=True)
    backlogs = Column(Integer, default=0)
    preferred_roles = Column(Text, nullable=True)  # JSON text of role preferences
    preferred_locations = Column(Text, nullable=True)  # JSON text of location preferences
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationship to emails where this student applied
    applications = relationship(
        "StudentApplication", back_populates="student", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_student_profiles_graduation_year", "graduation_year"),
        Index("ix_student_profiles_branch", "branch"),
        Index("ix_student_profiles_is_active", "is_active"),
    )


class StudentApplication(Base):
    """Links student profiles to processed emails/opportunities."""

    __tablename__ = "student_applications"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("student_profiles.id"), nullable=False, index=True)
    email_id = Column(Integer, ForeignKey("emails.id"), nullable=False, index=True)
    # Phase 7: Application status using recruitment stages
    application_status = Column(String, default="ANNOUNCED")  # ANNOUNCED, REGISTRATION_OPEN, PPT_SCHEDULED, etc.
    applied_at = Column(DateTime, nullable=True)
    shortlisted_at = Column(DateTime, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    student = relationship("StudentProfile", back_populates="applications")
    email = relationship("Email", backref="student_applications")

    __table_args__ = (
        UniqueConstraint("student_id", "email_id", name="uix_student_email"),
        Index("ix_student_applications_status", "application_status"),
        Index("ix_student_applications_created_at", "created_at"),
    )


# Phase 4: Opportunity model (links emails to specific opportunities)
class Opportunity(Base):
    """Opportunity tracked through the recruitment lifecycle."""

    __tablename__ = "opportunities"

    id = Column(Integer, primary_key=True, index=True)
    email_id = Column(Integer, ForeignKey("emails.id"), nullable=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=True)
    # Phase 7: Current stage in recruitment lifecycle
    stage = Column(String, default="ANNOUNCED")
    # Opportunity metadata
    role_title = Column(String, nullable=True)
    location = Column(String, nullable=True)
    ctc = Column(String, nullable=True)  # Currency/amount
    deadline = Column(DateTime, nullable=True)
    registration_start = Column(DateTime, nullable=True)
    assessment_link = Column(String, nullable=True)
    # Phase 6: Shortlist tracking
    shortlist_count = Column(Integer, default=0)
    # Tracking
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    email = relationship("Email", backref="opportunities")
    company = relationship("Company")

    __table_args__ = (
        Index("ix_opportunities_stage", "stage"),
        Index("ix_opportunities_company", "company_id"),
        Index("ix_opportunities_deadline", "deadline"),
    )


# Settings model - per finding d31 (encrypted sensitive values)
def _get_encryption_key():
    """Get encryption key from environment."""
    return os.getenv("ENCRYPTION_KEY")


def _make_fernet():
    """Create a Fernet cipher for encryption/decryption.

    Required for settings encryption tests per d31.
    """
    key = os.getenv("ENCRYPTION_KEY")
    if not key:
        raise ValueError("ENCRYPTION_KEY not set")
    from cryptography.fernet import Fernet
    return Fernet(key.encode())


class SettingsModel(Base):
    """Application settings stored in database with encryption for sensitive values."""

    __tablename__ = "settings"

    id = Column(Integer, primary_key=True)
    key = Column(String, unique=True, nullable=False)
    value_encrypted = Column(Text, nullable=True)  # Encrypted value
    value_type = Column(String, nullable=True)  # e.g., "oauth_token", "api_key"
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    @property
    def value(self):
        """Decrypt and return the value (transparent decryption on access)."""
        if self.value_encrypted:
            key = _get_encryption_key()
            if key:
                from cryptography.fernet import Fernet
                f = Fernet(key.encode())
                return f.decrypt(self.value_encrypted.encode()).decode()
        return None

    @value.setter
    def value(self, new_value):
        """Encrypt value on set and store."""
        from cryptography.fernet import Fernet
        key = _get_encryption_key()
        if not key:
            raise ValueError("ENCRYPTION_KEY not set")
        f = Fernet(key.encode())
        self.value_encrypted = f.encrypt(new_value.encode()).decode()
        self.value_type = "oauth_token"  # or "api_key"


# ============================
# Scheduled Job Model (Phase C)
# ============================

class ScheduledJob(Base):
    """Persistent job tracking for the background scheduler.

    Supports:
      - SQLite-compatible concurrency protection via status locking
      - Misfire detection and recovery on startup
      - Overlap prevention (no duplicate running jobs)
      - Exponential backoff retry policy
    """

    __tablename__ = "scheduled_jobs"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(String, unique=True, nullable=False, index=True)  # APScheduler job ID
    task_name = Column(String, nullable=False)  # e.g., "poll_gmail", "daily_digest"
    status = Column(String, default="pending", nullable=False)  # pending / running / success / failed
    next_run_at = Column(DateTime, nullable=True, index=True)  # When job is scheduled for
    last_run_at = Column(DateTime, nullable=True)
    last_status = Column(String, nullable=True)  # success / failed
    last_error = Column(Text, nullable=True)
    run_count = Column(Integer, default=0)
    failure_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        Index("ix_scheduled_jobs_status", "status"),
        Index("ix_scheduled_jobs_next_run", "next_run_at"),
        UniqueConstraint("job_id", name="uix_job_id"),
    )


class SchedulerOwner(Base):
    """Single-row lease that enforces one scheduler owner across processes.

    The table holds exactly one row (id=1). The owning process records
    ``owner_pid`` and periodically refreshes ``heartbeat_at``. A lease is
    re-claimable only when it is unclaimed, held by the same pid, or stale
    (heartbeat older than the TTL), so a hard-killed owner cannot block the
    scheduler forever.
    """

    __tablename__ = "scheduler_ownership"

    id = Column(Integer, primary_key=True, default=1)
    owner_pid = Column(Integer, nullable=True)
    owner_host = Column(String, nullable=True)
    owner_token = Column(String, nullable=True)
    acquired_at = Column(DateTime, nullable=True)
    heartbeat_at = Column(DateTime, nullable=True)


# Engine and session configuration
_engine = None
_engine_lock = threading.Lock()


def get_engine():
    """Get or create the database engine with connection pooling."""
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                import os
                database_url = os.getenv(
                    "DATABASE_URL", "sqlite:///./gmail_agent.db"
                )
                _engine = create_engine(
                    database_url,
                    pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
                    max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "10")),
                    echo=False,
                    pool_pre_ping=True,
                    connect_args={
                        "check_same_thread": False
                        if "sqlite" in database_url
                        else {},
                    },
                )
    return _engine


def get_session():
    """Get a new database session."""
    from sqlalchemy.orm import Session
    engine = get_engine()
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return session_factory()


def init_db():
    """Initialize database tables."""
    engine = get_engine()
    # Use checkfirst to avoid "already exists" errors on re-initialization
    try:
        Base.metadata.create_all(bind=engine, checkfirst=True)
    except Exception:
        pass  # Tables may already exist from previous runs


# ─── Scheduler ownership lease (single-row, cross-process) ──────────────────
#
# Exactly one row (id=1) in ``scheduler_ownership`` is the lease. The claim is
# an atomic UPDATE guarded by a WHERE clause that only matches when the lease
# is unclaimed, already held by this pid, or stale (heartbeat older than the
# TTL). Because SQLite serializes writers, two racing workers both reach the
# UPDATE and only one's WHERE clause matches after the first commits, so
# exactly one process becomes owner. No Redis, no new service.

def _ensure_ownership_row(db) -> None:
    """Guarantee the single lease row (id=1) exists before claiming.

    A concurrent second process may lose the insert race; that is harmless
    because the row is now present for the atomic claim UPDATE.
    """
    from sqlalchemy import insert

    try:
        db.execute(
            insert(SchedulerOwner).values(id=1)
        )
        db.commit()
    except Exception:
        # Row already exists (race lost) or transient error: rollback so the
        # caller's subsequent UPDATE starts from a clean session.
        db.rollback()


def claim_scheduler_lease(
    owner_pid: int, host: str, ttl_seconds: int, db=None
) -> Optional[str]:
    """Attempt to claim the scheduler-ownership lease.

    Returns an opaque owner token on success, or None when another live
    process already holds a fresh lease. The caller should use ``db`` (a
    session owned by the test) for isolation; otherwise a fresh session is
    opened and closed here.
    """
    import uuid
    from datetime import timedelta
    from sqlalchemy import update

    close = False
    if db is None:
        db = get_session()
        close = True
    try:
        # Ensure the lease table exists (fresh DB: claim may run before
        # create_scheduler's init_db). Idempotent no-op on an initialized DB.
        init_db()
        _ensure_ownership_row(db)

        now = datetime.utcnow()
        stale_before = now - timedelta(seconds=ttl_seconds)
        token = uuid.uuid4().hex

        from sqlalchemy import or_
        result = db.execute(
            update(SchedulerOwner)
            .where(
                or_(
                    SchedulerOwner.owner_pid == owner_pid,
                    SchedulerOwner.owner_pid.is_(None),
                    SchedulerOwner.heartbeat_at < stale_before,
                )
            )
            .values(
                owner_pid=owner_pid,
                owner_host=host,
                owner_token=token,
                acquired_at=now,
                heartbeat_at=now,
            )
        )
        db.commit()
        return token if result.rowcount else None
    except Exception:
        db.rollback()
        raise
    finally:
        if close:
            db.close()


def _lease_token_condition(owner_pid: int, token: str):
    from sqlalchemy import and_

    return and_(
        SchedulerOwner.owner_pid == owner_pid,
        SchedulerOwner.owner_token == token,
    )


def renew_scheduler_lease(owner_pid: int, token: str, db=None) -> bool:
    """Refresh the heartbeat for a lease this process holds.

    Returns True if the lease is still held by this (pid, token) and was
    renewed; False otherwise (e.g., the lease was stolen after our owner died
    and a stale window elapsed).
    """
    from sqlalchemy import update

    close = False
    if db is None:
        db = get_session()
        close = True
    try:
        result = db.execute(
            update(SchedulerOwner)
            .where(_lease_token_condition(owner_pid, token))
            .values(heartbeat_at=datetime.utcnow())
        )
        db.commit()
        return bool(result.rowcount)
    except Exception:
        db.rollback()
        raise
    finally:
        if close:
            db.close()


def release_scheduler_lease(owner_pid: int, token: str, db=None) -> bool:
    """Release the lease if this process still owns it.

    Only clears fields we own; never releases a lease that has already been
    stolen by another process.
    """
    from sqlalchemy import update

    close = False
    if db is None:
        db = get_session()
        close = True
    try:
        result = db.execute(
            update(SchedulerOwner)
            .where(_lease_token_condition(owner_pid, token))
            .values(
                owner_pid=None,
                owner_host=None,
                owner_token=None,
                heartbeat_at=None,
            )
        )
        db.commit()
        return bool(result.rowcount)
    except Exception:
        db.rollback()
        raise
    finally:
        if close:
            db.close()


def clear_scheduler_lease(db=None) -> None:
    """Delete the lease row entirely (used by tests to reset isolation)."""
    close = False
    if db is None:
        db = get_session()
        close = True
    try:
        db.query(SchedulerOwner).delete()
        db.commit()
    except Exception:
        db.rollback()
    finally:
        if close:
            db.close()


def get_scheduler_lease_owner() -> Optional[dict]:
    """Return the current lease owner as a dict, or None if unclaimed.

    A lease row with ``owner_pid`` NULL is treated as unclaimed, so this
    returns None both when no row exists and when the holder has released.
    """
    db = get_session()
    try:
        row = db.query(SchedulerOwner).filter(SchedulerOwner.id == 1).first()
        if row is None or row.owner_pid is None:
            return None
        return {
            "owner_pid": row.owner_pid,
            "owner_host": row.owner_host,
            "acquired_at": row.acquired_at,
            "heartbeat_at": row.heartbeat_at,
        }
    except Exception:
        # Table may not exist on a freshly-created database; treat as
        # unclaimed rather than erroring out a /health read.
        return None
    finally:
        db.close()