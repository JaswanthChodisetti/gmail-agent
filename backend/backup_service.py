"""Backup and restore service for database hardening (Phase E - d26).

Features:
  - Automated database backups with WAL checkpoint for SQLite
  - Backup integrity verification
  - Manual backup/restore via REST endpoints
  - Correlation ID integration with Phase F logging
  - No credential leakage in logs
"""

from __future__ import annotations

import gzip
import logging
import os
import shutil
import sqlite3
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Optional

from shared.correlation_id import generate_correlation_id, correlation_id_context

logger = logging.getLogger(__name__)


BACKUP_DIR = Path(os.getenv("BACKUP_DIR", "./backups"))
MAX_BACKUPS = int(os.getenv("MAX_BACKUPS", "10"))


def _get_db_path() -> str:
    """Get the database path from DATABASE_URL."""
    db_url = os.getenv("DATABASE_URL", "sqlite:///./gmail_agent.db")
    if db_url.startswith("sqlite:///"):
        return db_url[10:]  # Remove 'sqlite:///' prefix
    elif db_url.startswith("sqlite://"):
        return db_url[9:]  # Remove 'sqlite://' prefix
    return db_url


def _format_filename(prefix: str = "backup") -> str:
    """Format backup filename with timestamp."""
    now = datetime.utcnow()
    timestamp = now.strftime("%Y%m%d_%H%M%S")
    cid = generate_correlation_id()[:8]
    return f"{prefix}_{timestamp}_{cid}.db.gz"


def create_backup(backup_dir: Optional[Path] = None, prefix: str = "backup") -> dict:
    """Create a database backup with WAL checkpoint.

    Args:
        backup_dir: Directory to store backups (defaults to BACKUP_DIR env var)
        prefix: Filename prefix

    Returns:
        dict with backup info including path, size, and integrity status
    """
    backup_dir = backup_dir or BACKUP_DIR
    backup_dir.mkdir(parents=True, exist_ok=True)

    db_path = _get_db_path()
    if not db_path or not Path(db_path).exists():
        raise ValueError(f"Database file not found: {db_path}")

    filename = _format_filename(prefix)
    backup_path = backup_dir / filename

    logger.info(f"Starting backup to {backup_path} (db: {db_path})")

    try:
        # For SQLite, we need to checkpoint WAL first
        if "sqlite" in db_path:
            conn = sqlite3.connect(db_path)
            try:
                # Checkpoint WAL to ensure all pages are written
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.commit()
            finally:
                conn.close()

        # Create gzipped backup
        with open(db_path, 'rb') as f_in:
            with gzip.open(backup_path, 'wb', compresslevel=6) as f_out:
                shutil.copyfileobj(f_in, f_out)

        # Verify integrity
        integrity = verify_backup_integrity(backup_path)

        # Clean up old backups
        _cleanup_old_backups(backup_dir, prefix)

        size_bytes = backup_path.stat().st_size
        logger.info(f"Backup created: {backup_path} ({size_bytes} bytes, integrity={integrity})")

        return {
            "success": True,
            "path": str(backup_path),
            "filename": filename,
            "size_bytes": size_bytes,
            "integrity_check": integrity,
            "created_at": datetime.utcnow().isoformat(),
        }

    except Exception as e:
        # Clean up failed backup
        if backup_path.exists():
            backup_path.unlink()
        logger.error(f"Backup failed: {e}")
        raise


def verify_backup_integrity(backup_path: str | Path) -> bool:
    """Verify backup file integrity.

    For SQLite: checks if it's a valid gzipped file and can be decompressed.
    For other databases: basic file integrity checks.

    Args:
        backup_path: Path to backup file

    Returns:
        True if integrity check passes
    """
    backup_path = Path(backup_path)

    if not backup_path.exists():
        return False

    try:
        # Try to open as gzip
        with gzip.open(backup_path, 'rb') as f:
            # Read a small chunk to verify it's valid gzip
            f.read(1024)

        # For SQLite backups, also verify it's a valid database
        if "sqlite" in str(_get_db_path()):
            import tempfile
            with tempfile.NamedTemporaryFile(suffix='.db') as tmp:
                with gzip.open(backup_path, 'rb') as f_in:
                    shutil.copyfileobj(f_in, tmp)
                # Try to open as SQLite
                conn = sqlite3.connect(tmp.name)
                try:
                    conn.execute("SELECT 1")
                    conn.close()
                    return True
                except Exception:
                    conn.close()
                    return False

        return True
    except Exception as e:
        logger.error(f"Integrity check failed for {backup_path}: {e}")
        return False


def list_backups(backup_dir: Optional[Path] = None, prefix: str = "backup") -> list:
    """List available backups with metadata.

    Args:
        backup_dir: Directory to search (defaults to BACKUP_DIR)
        prefix: Filename prefix to filter

    Returns:
        List of backup info dicts sorted by creation time (newest first)
    """
    backup_dir = backup_dir or BACKUP_DIR

    if not backup_dir.exists():
        return []

    backups = []
    for f in backup_dir.glob(f"{prefix}_*.db.gz"):
        stat = f.stat()
        backups.append({
            "filename": f.name,
            "path": str(f),
            "size_bytes": stat.st_size,
            "created_at": datetime.utcfromtimestamp(stat.st_ctime).isoformat(),
            "integrity": verify_backup_integrity(f),
        })

    # Sort by creation time, newest first
    backups.sort(key=lambda x: x["created_at"], reverse=True)
    return backups


def restore_backup(
    backup_path: str | Path,
    target_db: Optional[str] = None,
    verify: bool = True,
) -> dict:
    """Restore database from backup.

    Args:
        backup_path: Path to backup file
        target_db: Target database path (defaults to current DB_URL)
        verify: Whether to verify backup before restoring

    Returns:
        dict with restore result
    """
    backup_path = Path(backup_path)
    target_db = target_db or _get_db_path()

    if not backup_path.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_path}")

    if verify:
        if not verify_backup_integrity(backup_path):
            raise ValueError(f"Backup integrity check failed: {backup_path}")

    # Stop scheduler if running to prevent conflicts
    try:
        from backend.scheduler import stop_scheduler
        import asyncio
        asyncio.get_event_loop().run_until_complete(stop_scheduler())
    except Exception:
        pass  # Scheduler may not be running

    try:
        # Create backup of current database before restore
        if Path(target_db).exists():
            existing_backup = backup_path.parent / f"pre_restore_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.db.gz"
            with open(target_db, 'rb') as f_in:
                with gzip.open(existing_backup, 'wb') as f_out:
                    shutil.copyfileobj(f_in, f_out)
            logger.info(f"Pre-restore backup saved: {existing_backup}")

        # Restore from backup
        with gzip.open(backup_path, 'rb') as f_in:
            with open(target_db, 'wb') as f_out:
                shutil.copyfileobj(f_in, f_out)

        # Verify restored database
        if "sqlite" in target_db:
            conn = sqlite3.connect(target_db)
            try:
                result = conn.execute("SELECT count(*) FROM emails").fetchone()
                email_count = result[0] if result else 0
                conn.close()
            except Exception as e:
                conn.close()
                raise RuntimeError(f"Restored database integrity check failed: {e}")

        logger.info(f"Database restored from {backup_path} to {target_db}")

        return {
            "success": True,
            "source": str(backup_path),
            "target": target_db,
            "restored_at": datetime.utcnow().isoformat(),
        }

    except Exception as e:
        logger.error(f"Restore failed: {e}")
        raise


def _cleanup_old_backups(backup_dir: Path, prefix: str = "backup") -> None:
    """Remove old backups keeping only MAX_BACKUPS most recent."""
    backups = list_backups(backup_dir, prefix)
    if len(backups) <= MAX_BACKUPS:
        return

    # Remove oldest backups
    for backup in backups[MAX_BACKUPS:]:
        try:
            Path(backup["path"]).unlink()
            logger.info(f"Removed old backup: {backup['filename']}")
        except Exception as e:
            logger.warning(f"Failed to remove old backup {backup['filename']}: {e}")


def get_backup_stats() -> dict:
    """Get backup statistics."""
    backups = list_backups()
    total_size = sum(b["size_bytes"] for b in backups)
    valid_backups = [b for b in backups if b.get("integrity")]

    return {
        "total_backups": len(backups),
        "valid_backups": len(valid_backups),
        "total_size_bytes": total_size,
        "total_size_mb": round(total_size / (1024 * 1024), 2),
        "max_backups_allowed": MAX_BACKUPS,
        "backup_directory": str(BACKUP_DIR),
    }


# Export for API endpoints
__all__ = [
    "create_backup",
    "verify_backup_integrity",
    "list_backups",
    "restore_backup",
    "get_backup_stats",
]
