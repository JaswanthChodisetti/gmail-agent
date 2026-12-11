#!/usr/bin/env python3
"""Database restore script for Makefile."""
import os
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.backup_service import list_backups, restore_backup

def main():
    """Find and restore from latest backup."""
    from dotenv import load_dotenv
    load_dotenv()

    print("Finding latest backup...")
    backups = list_backups()

    if not backups:
        print("❌ No backups found")
        sys.exit(1)

    latest = backups[0]
    print(f"Latest backup: {latest['filename']}")
    print(f"Created: {latest['created_at']}")
    print(f"Size: {latest['size_bytes']} bytes")
    print(f"Integrity: {latest['integrity']}")
    print()

    # Confirm with user
    try:
        response = input('Restore from this backup? This will overwrite the current database. (y/N): ')
        if response.lower() != 'y':
            print('Restore cancelled.')
            sys.exit(0)
    except EOFError:
        print('Restore cancelled (no input).')
        sys.exit(0)

    result = restore_backup(latest['path'])
    print(f"✅ Restored successfully at {result['restored_at']}")
    print(f"   Source: {result['source']}")
    print(f"   Target: {result['target']}")

if __name__ == "__main__":
    main()