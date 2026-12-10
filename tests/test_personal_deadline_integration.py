"""Isolated integration tests for deadline persistence in the personal email pipeline.

Mocks fetch_emails and authenticate, runs the real classify + save code paths
against an in-memory SQLite database. No Gmail API calls, no production data.
"""

import json
import os
from datetime import datetime

import pytest

# Set test environment before any imports
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["TESTING"] = "true"

from unittest.mock import MagicMock

from backend.database import Base, create_engine, sessionmaker, Email
from shared.models import EmailStatus
from scripts.personal_email_processor import PersonalEmailProcessor


@pytest.fixture
def personal_db():
    """Isolated in-memory database for the personal pipeline."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return Session()


def _make_processor(db_session):
    """Build a processor with fetch/authenticate fully mocked."""
    proc = PersonalEmailProcessor(db_session=db_session)
    proc.authenticate = MagicMock()
    proc.fetch_emails = MagicMock(return_value=[
        {
            "gmail_message_id": "personal_test_deadline_001",
            "subject": "Selection Process Update - TechCorp",
            "sender": "hr@techcorp.example",
            "received_at": datetime.utcnow().isoformat(),
            "body_preview": "Interview scheduled on 15 January 2027 10:00am. Reply by 14 January 2027.",
        },
        {
            "gmail_message_id": "personal_test_nodeadline_002",
            "subject": "Application Received - DataWorks",
            "sender": "careers@dataworks.example",
            "received_at": datetime.utcnow().isoformat(),
            "body_preview": "We have received your application. We will be in touch.",
        },
    ])
    return proc


class TestPersonalPipelineDeadline:
    """Deadline persistence through the personal processor save path."""

    def test_deadline_persisted_on_matched_email(self, personal_db):
        proc = _make_processor(personal_db)
        proc.process_and_save(max_results=10)

        stored = personal_db.query(Email).filter_by(
            gmail_message_id="personal_test_deadline_001"
        ).first()

        assert stored is not None, "email should have been saved"
        assert stored.email_source == "personal"
        assert stored.deadline_date is not None
        assert stored.deadline_date.year == 2027
        assert stored.deadline_date.month == 1
        assert stored.deadline_date.day == 15

    def test_deadline_null_when_no_date_in_email(self, personal_db):
        proc = _make_processor(personal_db)
        proc.process_and_save(max_results=10)

        stored = personal_db.query(Email).filter_by(
            gmail_message_id="personal_test_nodeadline_002"
        ).first()

        assert stored is not None, "email should have been saved"
        assert stored.deadline_date is None, "no date text -> deadline_date stays NULL"

    def test_extracted_data_serialized(self, personal_db):
        proc = _make_processor(personal_db)
        proc.process_and_save(max_results=10)

        stored = personal_db.query(Email).filter_by(
            gmail_message_id="personal_test_deadline_001"
        ).first()

        assert stored.extracted_data is not None
        ed = json.loads(stored.extracted_data)
        assert "deadline" in ed

    def test_dedup_on_rerun(self, personal_db):
        proc = _make_processor(personal_db)
        first = proc.process_and_save(max_results=10)
        second = proc.process_and_save(max_results=10)

        assert first["saved"] == 2
        assert second["saved"] == 0, "re-run should dedup by gmail_message_id"
        total = personal_db.query(Email).count()
        assert total == 2
