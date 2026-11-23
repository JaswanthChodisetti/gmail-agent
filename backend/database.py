"""Database module for Gmail Agent using SQLAlchemy."""

from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    Boolean,
    Text,
    ForeignKey,
    Index,
    UniqueConstraint,
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, sessionmaker
from sqlalchemy import create_engine
import threading

Base = declarative_base()


# Email model - merged from Email and PlacementEmail per finding d29
class Email(BaseModel as Base):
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
    company_id = Column(Integer, nullable=True, index=True)
    deadline_date = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(
        DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow
    )

    __table_args__ = (
        UniqueConstraint("gmail_message_id", name="uix_gmail_message_id"),
        Index("ix_emails_priority", "priority"),
        Index("ix_emails_deadline_date", "deadline_date"),
        Index("ix_emails_processed_at", "updated_at"),
        Index("ix_emails_company_id", "company_id"),
        Index("ix_emails_status", "status"),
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
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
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
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    emails = relationship("Email", back_populates="company")


# Audit log model - per finding d24
class AuditLog(Base):
    """Audit log for settings changes and manual email reprocess."""

    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)
    user_id = Column(String, nullable=True)  # System or user identifier
    action = Column(String, nullable=False)  # e.g., "settings_put", "email_reprocess"
    old_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)
    resource_id = Column(Integer, nullable=True)  # Affected email/resource ID
    resource_type = Column(String, length=50, nullable=True)  # e.g., "email", "settings"


# Failed emails / dead letter queue - per findings d20/d22
class FailedEmail(Base):
    """Dead letter queue for failed email processing."""

    __tablename__ = "failed_emails"

    id = Column(Integer, primary_key=True, index=True)
    email_id = Column(Integer, ForeignKey("emails.id"), nullable=True)
    error = Column(Text, nullable=False)
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    moved_at = Column(DateTime, nullable=True)

    email = relationship("Email", back_populates="failed_entry")


# Settings model - per finding d31 (encrypted sensitive values)
class SettingsModel(Base):
    """Application settings stored in database with encryption for sensitive values."""

    __tablename__ = "settings"

    id = Column(Integer, primary_key=True)
    key = Column(String, unique=True, nullable=False)
    value_encrypted = Column(Text, nullable=True)  # Encrypted value
    value_type = Column(String, nullable=True)  # e.g., "oauth_token", "api_key"
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(
        DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow
    )

    @property
    def value(self):
        """Decrypt and return the value (transparent decryption on access)."""
        if self.value_encrypted and self.encryption_key:
            from cryptography.fernet import Fernet
            f = Fernet(self.encryption_key.encode())
            return f.decrypt(self.value_encrypted.encode()).decode()
        return None

    @value.setter
    def value(self, new_value):
        """Encrypt value on set and store."""
        from cryptography.fernet import Fernet
        f = Fernet(self.encryption_key.encode())
        self.value_encrypted = f.encrypt(new_value.encode()).decode()
        self.value_type = "oauth_token"  # or "api_key"


# Engine and session configuration
_engine = None
_engine_lock = threading.Lock()
_local = threading.local()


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
    Base.metadata.create_all(bind=engine)