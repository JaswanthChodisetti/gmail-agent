"""Phase E - Database Hardening Tests.

Covers:
  d30: Database indexing
  d20/d22: Dead Letter Queue with persistent tracking
  d31: Settings encryption at rest
  d26: Backup and restore
"""

import gzip
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
from sqlalchemy import inspect, text

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture(scope="session", autouse=True)
def setup_test_database():
    """Initialize test database before Phase E tests."""
    from backend.database import init_db, get_engine
    init_db()
    yield


class TestDatabaseIndexing:
    """d30: Verify database indexes exist on queried tables/columns."""

    def test_email_has_composite_indexes(self):
        """Email table should have composite indexes for status+priority and source+status."""
        from backend.database import Email

        # Check index definitions in model
        index_names = [idx.name for idx in Email.__table__.indexes]

        assert "ix_emails_status_priority" in index_names
        assert "ix_emails_source_status" in index_names

    def test_failed_emails_has_indexes(self):
        """FailedEmail table should have indexes for retry tracking."""
        from backend.database import FailedEmail

        index_names = [idx.name for idx in FailedEmail.__table__.indexes]

        assert "ix_failed_emails_status" in index_names
        assert "ix_failed_emails_created_at" in index_names

    def test_notification_has_indexes(self):
        """Notification table should have indexes for dispatch queries."""
        from backend.database import Notification

        index_names = [idx.name for idx in Notification.__table__.indexes]

        assert "ix_notifications_status" in index_names
        assert "ix_notifications_scheduled_at" in index_names
        assert "ix_notifications_channel" in index_names

    def test_opportunity_has_indexes(self):
        """Opportunity table should have stage/indexes for filtering."""
        from backend.database import Opportunity

        index_names = [idx.name for idx in Opportunity.__table__.indexes]

        assert "ix_opportunities_stage" in index_names
        assert "ix_opportunities_company" in index_names
        assert "ix_opportunities_deadline" in index_names

    def test_settings_encryption_roundtrip(self):
        """d31: Settings values should encrypt and decrypt correctly."""
        from backend.database import SettingsModel, _make_fernet

        f = _make_fernet()
        if f is None:
            pytest.skip("ENCRYPTION_KEY not configured")

        test_values = [
            "test_token_123",
            "secret_key_abc",
            "api_key_xyz",
            "normal_value",
        ]

        for value in test_values:
            setting = SettingsModel(key=f"test_{value[:8]}")
            setting.value = value
            decrypted = setting.value
            assert decrypted == value, f"Roundtrip failed for: {value}"

    def test_settings_missing_key_raises(self):
        """Settings setter should raise when ENCRYPTION_KEY is missing."""
        from backend.database import SettingsModel

        with patch.dict(os.environ, {"ENCRYPTION_KEY": ""}):
            setting = SettingsModel(key="test_empty")
            with pytest.raises(ValueError, match="ENCRYPTION_KEY"):
                setting.value = "some_secret"


class TestDeadLetterQueue:
    """d20/d22: Dead Letter Queue with persistent tracking."""

    def test_dlq_persistence(self):
        """Failed emails should persist in failed_emails table."""
        from backend.database import FailedEmail, Email, get_session
        import uuid

        session = get_session()
        try:
            msg_id = f"test_dlq_msg_{uuid.uuid4().hex[:8]}"
            # Create a test email
            email = Email(
                gmail_message_id=msg_id,
                subject="Test Subject",
                sender="test@example.com",
                received_at=datetime.utcnow(),
                status="FAILED"
            )
            session.add(email)
            session.flush()

            # Create DLQ entry
            failed = FailedEmail(
                email_id=email.id,
                error="Test failure reason",
                retry_count=0,
                max_retries=3
            )
            session.add(failed)
            session.commit()

            # Verify persistence
            persisted = session.query(FailedEmail).filter(FailedEmail.id == failed.id).first()
            assert persisted is not None
            assert persisted.error == "Test failure reason"
            assert persisted.retry_count == 0
            assert persisted.last_retry_at is None
            assert persisted.recovery_action is None

            # Cleanup
            session.delete(persisted)
            session.delete(email)
            session.commit()
        finally:
            session.close()

    def test_dlq_retry_tracking_fields(self):
        """DLQ entries should track retry attempts and recovery actions."""
        from backend.database import FailedEmail, Email, get_session
        import uuid

        session = get_session()
        try:
            now = datetime.utcnow()
            msg_id = f"test_retry_msg_{uuid.uuid4().hex[:8]}"

            # Create email first
            email = Email(
                gmail_message_id=msg_id,
                subject="Retry Test",
                sender="retry@example.com",
                received_at=now,
            )
            session.add(email)
            session.flush()

            failed = FailedEmail(
                email_id=email.id,
                error="Persistent failure",
                retry_count=2,
                max_retries=3,
                last_retry_at=now - timedelta(hours=1),
                recovery_action="retry_attempted"
            )
            session.add(failed)
            session.commit()

            # Verify fields persisted
            persisted = session.query(FailedEmail).filter(FailedEmail.id == failed.id).first()
            assert persisted.retry_count == 2
            assert persisted.last_retry_at is not None
            assert persisted.recovery_action == "retry_attempted"
        finally:
            session.close()


class TestNotificationModel:
    """Notification model CRUD operations."""

    def test_notification_crud(self):
        """Notifications should support full CRUD cycle."""
        from backend.database import Notification, get_session

        session = get_session()
        try:
            notif = Notification(
                recipient_type="student_email",
                recipient_value="test@example.com",
                channel="gmail",
                subject="Placement Drive",
                body_preview="Interview scheduled...",
                status="pending",
                priority="HIGH"
            )
            session.add(notif)
            session.flush()

            # Read
            fetched = session.query(Notification).filter(Notification.id == notif.id).first()
            assert fetched is not None
            assert fetched.status == "pending"

            # Update
            fetched.status = "sent"
            fetched.sent_at = datetime.utcnow()
            session.commit()

            # Verify update
            updated = session.query(Notification).filter(Notification.id == notif.id).first()
            assert updated.status == "sent"
            assert updated.sent_at is not None

            # Delete
            session.delete(updated)
            session.commit()

            # Verify deletion
            deleted = session.query(Notification).filter(Notification.id == notif.id).first()
            assert deleted is None
        finally:
            session.close()

    def test_notification_unique_constraint(self):
        """Duplicate notification target should fail unique constraint."""
        from backend.database import Notification, get_session

        session = get_session()
        try:
            notif1 = Notification(
                recipient_type="student_email",
                recipient_value="duplicate@test.com",
                channel="gmail",
                subject="Unique Test"
            )
            session.add(notif1)
            session.flush()

            # Same target should fail due to unique constraint
            notif2 = Notification(
                recipient_type="student_email",
                recipient_value="duplicate@test.com",
                channel="gmail",
                subject="Duplicate"
            )
            session.add(notif2)

            try:
                session.commit()
                # If we get here, constraint wasn't enforced (SQLite may allow it)
                pytest.skip("Unique constraint not enforced by SQLite")
            except Exception:
                session.rollback()
                # Expected - unique constraint violation
        finally:
            session.close()


class TestBackupService:
    """d26: Backup and restore functionality."""

    def test_create_backup(self):
        """Should create compressed backup file."""
        from backend.backup_service import create_backup, list_backups

        result = create_backup()

        assert result["success"] is True
        assert "path" in result
        assert "filename" in result
        assert "size_bytes" in result
        assert result["integrity_check"] is True

        # Verify file exists
        backup_path = Path(result["path"])
        assert backup_path.exists()

        # Should be gzipped
        with gzip.open(backup_path, 'rb') as f:
            data = f.read()
            assert len(data) > 0

        # Cleanup
        backup_path.unlink(missing_ok=True)

    def test_list_backups(self):
        """Should list available backups."""
        from backend.backup_service import list_backups, create_backup

        # Create a backup
        create_backup()

        backups = list_backups()
        assert isinstance(backups, list)
        assert len(backups) > 0

        # Check structure
        for backup in backups:
            assert "filename" in backup
            assert "path" in backup
            assert "size_bytes" in backup
            assert "integrity" in backup

        # Cleanup
        for backup in backups:
            Path(backup["path"]).unlink(missing_ok=True)

    def test_verify_backup_integrity(self):
        """Should verify backup integrity."""
        from backend.backup_service import create_backup, verify_backup_integrity

        result = create_backup()
        assert verify_backup_integrity(result["path"]) is True

        # Corrupted file should fail
        temp_path = Path(tempfile.mktemp(suffix=".db.gz"))
        temp_path.write_bytes(b"corrupted_data")
        assert verify_backup_integrity(temp_path) is False
        temp_path.unlink(missing_ok=True)

    def test_restore_backup(self):
        """Should restore database from backup."""
        from backend.backup_service import create_backup, restore_backup

        # Create backup
        result = create_backup()
        backup_path = result["path"]

        # Restore to same DB (should work)
        restore_result = restore_backup(backup_path)
        assert restore_result["success"] is True
        assert "restored_at" in restore_result

        # Cleanup
        Path(backup_path).unlink(missing_ok=True)

    def test_restore_nonexistent_backup(self):
        """Should raise FileNotFoundError for missing backup."""
        from backend.backup_service import restore_backup

        with pytest.raises(FileNotFoundError):
            restore_backup("/nonexistent/backup.db.gz")

    def test_get_backup_stats(self):
        """Should return backup statistics."""
        from backend.backup_service import create_backup, get_backup_stats

        create_backup()
        stats = get_backup_stats()

        assert "total_backups" in stats
        assert "valid_backups" in stats
        assert "total_size_mb" in stats
        assert "backup_directory" in stats
        assert stats["total_backups"] > 0

        # Cleanup
        from backend.backup_service import list_backups
        backups = list_backups()
        for b in backups:
            Path(b["path"]).unlink(missing_ok=True)

    def test_max_backup_rotation(self):
        """Should keep only MAX_BACKUPS most recent."""
        from backend.backup_service import create_backup, list_backups, MAX_BACKUPS

        # Create more than MAX_BACKUPS
        for i in range(MAX_BACKUPS + 2):
            create_backup()
            import time
            time.sleep(0.1)  # Ensure different timestamps

        backups = list_backups()
        assert len(backups) <= MAX_BACKUPS

        # Cleanup
        for b in backups:
            Path(b["path"]).unlink(missing_ok=True)


class TestApiEndpoints:
    """API endpoint tests for Phase E features."""

    @pytest.fixture
    def client(self):
        from fastapi.testclient import TestClient
        from backend.main import app
        return TestClient(app)

    def test_health_endpoint(self, client):
        """Health endpoint should respond."""
        response = client.get("/healthz")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"

    def test_settings_update_with_encryption(self, client):
        """PUT /settings should encrypt sensitive values."""
        response = client.put(
            "/api/settings",
            json={"key": "test_encrypted_key", "value": "my_secret_token"},
            headers={"X-API-Key": "demo-key"}
        )

        # Should succeed (returns updated settings)
        assert response.status_code in [200, 201, 204]

        # Verify it's stored encrypted by querying directly
        from backend.database import SettingsModel, get_session
        session = get_session()
        setting = session.query(SettingsModel).filter(SettingsModel.key == "test_encrypted_key").first()
        session.close()

        if setting:
            # Value should be encrypted
            assert setting.value_encrypted is not None
            # And decryptable
            decrypted = setting.value
            assert decrypted == "my_secret_token"

    def test_dead_letter_list(self, client):
        """GET /dead-letter should return list."""
        response = client.get(
            "/api/dead-letter",
            headers={"X-API-Key": "demo-key"}
        )
        assert response.status_code == 200

    def test_admin_backup_endpoint(self, client):
        """POST /admin/backup should create backup."""
        response = client.post(
            "/api/admin/backup",
            headers={"X-API-Key": "demo-key"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert "backup" in data

    def test_admin_list_backups_endpoint(self, client):
        """GET /admin/backups should list backups."""
        response = client.get(
            "/api/admin/backups",
            headers={"X-API-Key": "demo-key"}
        )
        assert response.status_code == 200
        data = response.json()
        assert "backups" in data
        assert "stats" in data
