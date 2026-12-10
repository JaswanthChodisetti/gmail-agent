"""Isolated tests for the deadline-driven reminder decision logic.

Verifies the POST /api/set-reminder flow end-to-end WITHOUT contacting Google:
the calendar/tasks service singletons are mocked, so only the branching logic
that consumes `email.deadline_date` is exercised:

  - a populated deadline_date passes the NULL gate and reaches the service call
  - a NULL deadline_date short-circuits with the "No deadline date set" error
  - the chosen advance_minutes is persisted on the ApplicationChannel record
  - reminder_type routes to the calendar vs. tasks branch

Uses a unique per-run temp-file SQLite DB (same isolation pattern as
test_phase_i_acceptance.py) so the endpoint's session dependency works.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

TEST_DB_NAME = f"test_reminder_logic_{uuid.uuid4().hex}.db"
PROJECT_ROOT = Path(__file__).parent.parent

os.environ.setdefault("DATABASE_URL", f"sqlite:///./{TEST_DB_NAME}")
os.environ.setdefault("ENCRYPTION_KEY", "test-encryption-key-32-bytes-long!!")
# Config-default recipient so set-reminder arms the app-side Notification row.
os.environ["REMINDER_DEFAULT_RECIPIENT"] = "+15551234567"

from backend.main import app  # noqa: E402
from backend.database import Base, get_session, init_db  # noqa: E402
from backend import api  # noqa: E402
from backend.database import Email, ApplicationChannel, Notification  # noqa: E402
from shared.models import Priority, EmailStatus, EmailCategory  # noqa: E402

HEADER_API_KEY = {"X-API-Key": "demo-key"}


@pytest.fixture(autouse=True)
def _isolated_db():
    """Point the engine at a unique temp file, rebuild schema, clean between tests."""
    from backend import database as _db_mod
    _db_mod._engine = None
    os.environ["DATABASE_URL"] = f"sqlite:///./{TEST_DB_NAME}"
    init_db()
    yield
    _db_mod._engine = None
    db_path = Path(PROJECT_ROOT) / TEST_DB_NAME
    if db_path.exists():
        try:
            db_path.unlink()
        except OSError:
            pass


@pytest.fixture
def db_session():
    sess = get_session()
    yield sess
    sess.close()


@pytest.fixture
def client(db_session):
    return TestClient(app)


def _make_email(db, deadline, gid=None):
    em = Email(
        gmail_message_id=gid or f"reminder-test-{uuid.uuid4().hex[:8]}",
        subject="TechCorp Application Deadline",
        sender="hr@techcorp.example",
        received_at=datetime.utcnow(),
        classification=EmailCategory.PLACEMENT_DRIVE.value,
        extracted_data='{"company_name": "TechCorp"}',
        priority=Priority.HIGH.value,
        status=EmailStatus.CLASSIFIED.value,
        deadline_date=deadline,
    )
    db.add(em)
    db.commit()
    db.refresh(em)
    return em


class TestDeadlineDrivenReminder:
    """Decision logic of POST /api/set-reminder, services mocked."""

    def test_populated_deadline_reaches_calendar_service(self, client, db_session):
        future = datetime.utcnow() + timedelta(days=2)
        em = _make_email(db_session, future)

        created = {}
        async def fake_calendar(title, deadline, advance_minutes, description=""):
            created.update(title=title, deadline=deadline, advance_minutes=advance_minutes)
            return {"status": "created", "event_id": "evt-123", "reminder_time": "x"}

        with _patch(api, "calendar_service.create_reminder_event", fake_calendar):
            resp = client.post("/api/set-reminder", headers=HEADER_API_KEY, json={
                "email_id": em.id,
                "advance_minutes": 1440,
                "reminder_type": "calendar",
            })

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "created"
        assert body["event_id"] == "evt-123"
        assert body["email_id"] == em.id
        # service was actually invoked with the stored deadline
        assert created["deadline"] == future
        assert created["advance_minutes"] == 1440

    def test_null_deadline_short_circuits(self, client, db_session):
        em = _make_email(db_session, None)

        called = {"n": 0}
        async def fake_calendar(title, deadline, advance_minutes, description=""):
            called["n"] += 1
            return {"status": "created", "event_id": "x"}

        with _patch(api, "calendar_service.create_reminder_event", fake_calendar):
            resp = client.post("/api/set-reminder", headers=HEADER_API_KEY, json={
                "email_id": em.id,
                "advance_minutes": 1440,
                "reminder_type": "calendar",
            })

        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "error"
        assert "No deadline date set" in resp.json()["error"]
        assert called["n"] == 0, "service must NOT be called when deadline is NULL"

    def test_tasks_routing_and_channel_persistence(self, client, db_session):
        future = datetime.utcnow() + timedelta(days=3)
        em = _make_email(db_session, future)

        called = {}
        async def fake_tasks(title, notes="", due=None):
            called.update(title=title, due=due)
            return {"status": "created", "task_id": "task-99"}

        with _patch(api, "tasks_service.create_task", fake_tasks):
            resp = client.post("/api/set-reminder", headers=HEADER_API_KEY, json={
                "email_id": em.id,
                "advance_minutes": 4320,
                "reminder_type": "tasks",
            })

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["reminder_type"] == "tasks"
        assert body["task_id"] == "task-99"
        assert called["due"] == future

        # channel record persists the advance offset
        db_session.expire_all()
        ch = db_session.query(ApplicationChannel).filter_by(email_id=em.id).first()
        assert ch is not None
        assert ch.reminder_advance_minutes == 4320
        assert ch.channel_type == "email"

    def test_invalid_reminder_type_rejected(self, client, db_session):
        em = _make_email(db_session, datetime.utcnow() + timedelta(days=1))
        resp = client.post("/api/set-reminder", headers=HEADER_API_KEY, json={
            "email_id": em.id,
            "advance_minutes": 60,
            "reminder_type": "sms",
        })
        assert resp.status_code == 400

    def test_guaranteed_notification_row_created(self, client, db_session):
        """set-reminder must arm the app-side channel: a pending Notification
        row whose scheduled_at == deadline - advance_minutes."""
        future = datetime.utcnow() + timedelta(days=2)
        em = _make_email(db_session, future)
        expected_scheduled = future - timedelta(minutes=1440)

        async def fake_calendar(title, deadline, advance_minutes, description=""):
            return {"status": "created", "event_id": "evt-456", "reminder_time": "x"}

        with _patch(api, "calendar_service.create_reminder_event", fake_calendar):
            resp = client.post("/api/set-reminder", headers=HEADER_API_KEY, json={
                "email_id": em.id,
                "advance_minutes": 1440,
                "reminder_type": "calendar",
            })

        assert resp.status_code == 200, resp.text
        # endpoint reports the armed notification id
        assert resp.json()["notification_id"] is not None
        db_session.expire_all()
        n = db_session.query(Notification).filter_by(email_id=em.id).first()
        assert n is not None
        assert n.channel == "whatsapp"
        assert n.status == "pending"
        assert n.recipient_value == "+15551234567"
        assert n.scheduled_at == expected_scheduled

    def test_dispatch_job_sends_and_marks_sent(self, db_session):
        """The fixed process_email_notifications job picks up the pending row
        whose scheduled_at has passed and calls TwilioService.send_message."""
        import backend.whatsapp_service as _wa
        from backend import scheduler

        # backdate scheduled_at so it's due now
        em = _make_email(db_session, None)
        due = datetime.utcnow() - timedelta(minutes=1)
        n = Notification(
            email_id=em.id,
            recipient_type="whatsapp",
            recipient_value="+15551234567",
            channel="whatsapp",
            subject="Deadline reminder",
            body_preview="Apply by tomorrow",
            status="pending",
            scheduled_at=due,
        )
        db_session.add(n)
        db_session.commit()
        db_session.expire_all()

        sent = {}

        async def fake_send(to_number, message, content_sid=None):
            sent["to"] = to_number
            sent["message"] = message
            return {"status": "sent", "sid": "sm-1"}

        # The job does `from backend.whatsapp_service import TwilioService` at
        # call time, so patch the class on its defining module, not on scheduler.
        from unittest.mock import patch as _mpatch
        with _mpatch.object(_wa, "TwilioService", _fake_twilio_cls(sent, fake_send)):
            _run_async(scheduler.process_email_notifications())

        db_session.expire_all()
        n = db_session.query(Notification).get(n.id)
        assert n.status == "sent"
        assert n.sent_at is not None
        assert sent["to"] == "+15551234567"
        assert "Deadline reminder" in sent["message"]


def _run_async(coro):
    """Run an awaitable in a fresh event loop (the job is async)."""
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _fake_twilio_cls(sent, fake_send):
    """Return a replacement class object whose instance .send_message is fake."""
    class _FakeTwilio:
        def __init__(self, *a, **k):
            pass

        async def send_message(self, to_number, message, content_sid=None):
            return await fake_send(to_number, message, content_sid)

    return _FakeTwilio


def _patch(module, dotted, replacement):
    """Patch `dotted` (e.g. 'calendar_service.create_reminder_event') on `module`.

    The endpoint calls the services as module-level singletons, so patching the
    single methods the endpoint invokes is enough; no Google call happens.
    """
    from unittest.mock import patch as _mpatch
    owner_attr, _, method = dotted.rpartition(".")
    owner = getattr(module, owner_attr)
    return _mpatch.object(owner, method, replacement)
