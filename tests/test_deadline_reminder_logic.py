"""Isolated tests for the deadline-driven reminder decision logic.

Verifies the POST /api/set-reminder flow end-to-end WITHOUT contacting Google:
the calendar/tasks service singletons are mocked, so only the branching logic
that consumes `email.deadline_date` is exercised:

  - a populated deadline_date passes the NULL gate and reaches the service call
  - a NULL deadline_date short-circuits with the "No deadline date set" error
  - the chosen advance_minutes is persisted on the ApplicationChannel record
  - reminder_type routes to the calendar vs. tasks branch
  - the calendar path attaches Google-side reminder overrides (popup + email
    + dialog, useDefault=False) so a deadline reminder reliably reaches the
    account's inbox even when no device is open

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

TEST_DB_NAME = f"test_reminder_logic_{uuid.uuid4().hex}.db"
PROJECT_ROOT = Path(__file__).parent.parent

os.environ.setdefault("DATABASE_URL", f"sqlite:///./{TEST_DB_NAME}")
os.environ.setdefault("ENCRYPTION_KEY", "test-encryption-key-32-bytes-long!!")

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


class _FakeResponse:
    """Stand-in for httpx.Response returned by the patched http_client."""
    status_code = 200
    _body = {}

    def json(self):
        return self._body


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

    def test_calendar_event_carries_reliable_reminder_overrides(self, client, db_session):
        """The calendar path must reliably notify Google-side: the event
        payload disables default reminders and overrides with popup + email +
        dialog at the advance offset, so the reminder fires even when no
        device is open. Also verifies no app-side Notification row is created
        (reminders are now dispatched Google-side only)."""
        future = datetime.utcnow() + timedelta(days=2)
        em = _make_email(db_session, future)
        advance = 1440

        captured = {}
        http_client = api.calendar_service.http_client

        async def fake_post(url, json=None, params=None, **kw):
            captured["url"] = url
            captured["json"] = json
            fake = _FakeResponse()
            fake._body = {"id": "evt-captured"}
            return fake

        from unittest.mock import patch as _mpatch
        with _mpatch.object(http_client, "post", fake_post):
            resp = client.post("/api/set-reminder", headers=HEADER_API_KEY, json={
                "email_id": em.id,
                "advance_minutes": advance,
                "reminder_type": "calendar",
            })

        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "created"
        assert resp.json()["event_id"] == "evt-captured"

        event = captured["json"]
        assert "events" in captured["url"]
        reminders = event["reminders"]
        assert reminders["useDefault"] is False
        methods = {r["method"]: r["minutes"] for r in reminders["overrides"]}
        assert methods == {"popup": advance, "email": advance, "dialog": advance}
        # extended properties tag the event as a placement reminder
        assert (
            event["extendedProperties"]["private"]["type"] == "placement_reminder"
            and event["extendedProperties"]["private"]["advance_minutes"] == str(advance)
        )

        # no app-side Notification row is created by set-reminder anymore
        assert "notification_id" not in resp.json()
        assert db_session.query(Notification).filter_by(email_id=em.id).first() is None


def _patch(module, dotted, replacement):
    """Patch `dotted` (e.g. 'calendar_service.create_reminder_event') on `module`.

    The endpoint calls the services as module-level singletons, so patching the
    single methods the endpoint invokes is enough; no Google call happens.
    """
    from unittest.mock import patch as _mpatch
    owner_attr, _, method = dotted.rpartition(".")
    owner = getattr(module, owner_attr)
    return _mpatch.object(owner, method, replacement)
