#!/usr/bin/env python3
"""OAuth flow for personal Gmail account.

This script handles the OAuth 2.0 flow for personal Gmail accounts,
stored separately from college Gmail credentials.

Usage:
    python scripts/personal_gmail_oauth.py --test      # Test existing credentials
    python scripts/personal_gmail_oauth.py --credentials path/to/personal_credentials.json

Environment Variables:
    PERSONAL_GMAIL_CLIENT_ID     - OAuth client ID for personal Gmail
    PERSONAL_GMAIL_CLIENT_SECRET - OAuth client secret for personal Gmail
    PERSONAL_GMAIL_REDIRECT_URI  - Redirect URI for OAuth callback
    ENCRYPTION_KEY               - Fernet encryption key for token storage
"""

import os
import sys
import json
import base64
import argparse
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from cryptography.fernet import Fernet


# Scopes for personal Gmail
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.labels",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/tasks",
]

# Token storage paths
PERSONAL_TOKEN_PATH = os.getenv("PERSONAL_GMAIL_TOKEN_PATH", "./personal_token.json")


def get_encryption_key():
    """Get or create the encryption key."""
    enc_key_path = os.getenv("ENCRYPTION_KEY_PATH", "./.enc_key")

    if os.path.exists(enc_key_path):
        with open(enc_key_path, 'rb') as f:
            return f.read()
    else:
        # Generate a new key
        key = Fernet.generate_key()
        with open(enc_key_path, 'wb') as f:
            f.write(key)
        print(f"🔑 Encryption key stored at: {enc_key_path}")
        return key


def load_token_encrypted(token_path: str = PERSONAL_TOKEN_PATH):
    """Load encrypted token from file."""
    if not os.path.exists(token_path):
        return None

    enc_key = get_encryption_key()
    f = Fernet(enc_key)

    with open(token_path, 'r') as token_file:
        encrypted_token = token_file.read()

    try:
        decrypted = f.decrypt(encrypted_token.encode()).decode()
        from google.oauth2.credentials import Credentials
        creds = Credentials(**json.loads(decrypted))
        return creds
    except Exception as e:
        print(f"⚠️  Failed to decrypt token: {e}")
        return None


def store_token_encrypted(creds, key: bytes, token_path: str = PERSONAL_TOKEN_PATH):
    """Store credentials encrypted to file."""
    f = Fernet(key)

    # Convert credentials to dict
    creds_dict = {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": creds.scopes,
    }

    encrypted_token = f.encrypt(json.dumps(creds_dict).encode()).decode()

    with open(token_path, 'w') as token_file:
        token_file.write(encrypted_token)

    print(f"✅ Token stored encrypted at: {token_path}")


def run_oauth_flow(credentials_path: str):
    """Run the OAuth consent flow."""
    # Check if credentials file exists
    if not os.path.exists(credentials_path):
        print(f"❌ Credentials file not found: {credentials_path}")
        print("\nDownload OAuth 2.0 client credentials from Google Cloud Console:")
        print("  1. Go to https://console.cloud.google.com/apis/credentials")
        print("  2. Create OAuth 2.0 Client ID (Desktop application)")
        print("  3. Download and save as: " + credentials_path)
        sys.exit(1)

    # Load credentials
    flow = InstalledAppFlow.from_client_secrets_file(
        credentials_path,
        SCOPES,
    )

    # Run local server flow
    creds = flow.run_local_server(port=8081)

    # Store encrypted
    key = get_encryption_key()
    store_token_encrypted(creds, key)

    return creds


def verify_gmail_access():
    """Verify the personal Gmail token works."""
    creds = load_token_encrypted()

    if not creds:
        print("❌ No valid token found")
        return False

    if creds.expired and not creds.refresh_token:
        print("⚠️  Token expired and no refresh token available")
        return False

    if creds.expired:
        # Refresh the token
        creds.refresh(Request())
        key = get_encryption_key()
        store_token_encrypted(creds, key)
        print("✅ Token refreshed successfully")

    # Test Gmail API access
    try:
        from googleapiclient.discovery import build
        service = build('gmail', 'v1', credentials=creds)
        profile = service.users().getProfile(userId='me').execute()

        print("✅ Gmail access verified!")
        print(f"   - User ID: {profile.get('emailAddress')}")
        print(f"   - Messages total: {profile.get('messagesTotal', 0)}")
        print(f"   - History ID: {profile.get('historyId')}")
        return True

    except Exception as e:
        print(f"❌ Gmail access verification failed: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(
        description="Personal Gmail OAuth flow"
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Test existing token"
    )
    parser.add_argument(
        "--credentials",
        type=str,
        default="./personal_credentials.json",
        help="Path to OAuth credentials JSON file"
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help="Run full OAuth flow interactively"
    )

    args = parser.parse_args()

    if args.test:
        verify_gmail_access()
    elif args.run:
        run_oauth_flow(args.credentials)
        verify_gmail_access()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()