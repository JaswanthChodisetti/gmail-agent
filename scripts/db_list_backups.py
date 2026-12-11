#!/usr/bin/env python3
"""List database backups for Makefile."""
import os
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.backup_service import list_backups, get_backup_stats

def main():
    """List all available backups with details."""
    from dotenv import load_dotenv
    load_dotenv()

    stats = get_backup_stats()
    backups = list_backups()

    print(f"Backup directory: {stats['backup_directory']}")
    print(f"Total backups: {stats['total_backups']}")
    print(f"Valid backups: {stats['valid_backups']}")
    print(f"Total size: {stats['total_size_mb']} MB")
    print(f"Max allowed: {stats['max_backups_allowed']}")
    print()

    if not backups:
        print("No backups found")
    else:
        print("Available backups:")
        for b in backups:
            status = "✅" if b['integrity'] else "❌"
            print(f"  {status} {b['filename']} - {b['size_bytes']} bytes - {b['created_at']}")

if __name__ == "__main__":
    main()