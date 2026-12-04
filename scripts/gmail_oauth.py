#!/usr/bin/env python3
"""Gmail OAuth 2.0 setup script.

Provides an interactive OAuth flow for initial setup and token management.
Handles credential storage with encryption, and verifies the token with a test Gmail fetch.

Usage:
    python scripts/gmail_oauth.py        # Interactive OAuth flow
    python scripts/gmail_oauth.py --test # Test existing token validity
"""

import argparse
import base64
import json
import os
import re
import sys
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

# Allow Google to grant a slightly different scope set than requested
# (e.g. when some scopes were already granted) instead of raising.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

# Add parent directory to path for shared imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.models import ErrorCode, ERROR_CODES


# If modifying these scopes, delete the file token.json
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/tasks.readonly"
]
TOKEN_PATH = os.getenv("GMAIL_TOKEN_PATH", "./token.json")
CREDENTIALS_PATH = os.getenv("GMAIL_CREDENTIALS_PATH", "./credentials.json")
ENCRYPTION_KEY_PATH = os.getenv("ENCRYPTION_KEY_PATH", "./.enc_key")


def get_or_create_encryption_key():
    """Get or create a base64-encoded Fernet key for token storage."""
    from cryptography.fernet import Fernet
    if os.path.exists(ENCRYPTION_KEY_PATH):
        with open(ENCRYPTION_KEY_PATH, "rb") as f:
            raw_key = f.read()
            # If valid Fernet key length (44 bytes base64), return as-is
            if len(raw_key) == 44:
                return raw_key

    # Generate a proper Fernet key
    key = Fernet.generate_key()
    with open(ENCRYPTION_KEY_PATH, "wb") as f:
        f.write(key)
    os.chmod(ENCRYPTION_KEY_PATH, 0o600)  # Restrict permissions
    return key


def creds_to_dict(creds):
    """Convert Credentials object to dict for serialization."""
    return {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": creds.scopes,
        "expiry": creds.expiry.isoformat() if creds.expiry else None,
    }


def encrypt_token(token_dict, key):
    """Encrypt token dictionary using Fernet."""
    from cryptography.fernet import Fernet
    f = Fernet(key)
    token_json = json.dumps(token_dict).encode()
    encrypted = f.encrypt(token_json)
    return encrypted.decode()


def decrypt_token(encrypted_token, key):
    """Decrypt token dictionary using Fernet."""
    from cryptography.fernet import Fernet
    f = Fernet(key)
    decrypted = f.decrypt(encrypted_token.encode())
    return json.loads(decrypted.decode())


def store_token_encrypted(creds, key_path, token_path):
    """Store credentials encrypted on disk."""
    key = get_or_create_encryption_key()
    encrypted_token = encrypt_token(creds_to_dict(creds), key)

    # Store encrypted token
    with open(token_path, "w") as f:
        f.write(encrypted_token)

    # Store key
    with open(key_path, "wb") as f:
        f.write(key if isinstance(key, bytes) else key.encode())
    os.chmod(key_path, 0o600)

    print(f"✅ Token stored encrypted at: {token_path}")
    print(f"🔑 Encryption key stored at: {key_path}")


def load_token_encrypted(token_path, key_path):
    """Load encrypted credentials from disk."""
    if not os.path.exists(token_path):
        return None

    if not os.path.exists(key_path):
        print(f"❌ Encryption key not found at: {key_path}")
        print("   Run setup to generate credentials.")
        return None

    with open(key_path, "rb") as f:
        key = f.read()

    try:
        with open(token_path, "r") as f:
            encrypted_token = f.read()

        creds_dict = decrypt_token(encrypted_token, key if isinstance(key, bytes) else key.encode())
        # Parse expiry date back to datetime if present
        if creds_dict.get("expiry"):
            from datetime import datetime
            creds_dict["expiry"] = datetime.fromisoformat(creds_dict["expiry"])
        creds = Credentials(**creds_dict)
        return creds
    except Exception as e:
        print(f"❌ Failed to decrypt token: {e}")
        print("   Delete token file and re-run setup.")
        return None


def _start_callback_server(redirect_uri: str):
    """Start a tiny HTTP callback server to capture the OAuth authorization code.

    Returns (server, code_holder) or (None, None) if it can't bind.
    code_holder is a list used as mutable state so the handler can store the code.
    """
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    parsed = urlparse(redirect_uri)
    host = parsed.hostname or "localhost"
    port = parsed.port or 8080
    code_holder = [None]
    error_holder = [None]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            full_url = f"http://{host}:{port}{self.path}"
            qs = parse_qs(urlparse(full_url).query)
            if "code" in qs:
                code_holder[0] = qs["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body><h2>Authorized!</h2>"
                                 b"<p>You can close this window and return to the terminal.</p>"
                                 b"<script>window.close()</script></body></html>")
            elif "error" in qs:
                error_holder[0] = qs.get("error_description", [qs["error"][0]])[0]
                self.send_response(400)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(f"<html><body><h2>❌ Authorization failed</h2>"
                                 f"<p>{error_holder[0]}</p></body></html>".encode())
            else:
                self.send_response(404)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"Unexpected callback path")

        def log_message(self, format, *args):
            pass  # silence access logs

    try:
        server = HTTPServer((host, port), Handler)
    except OSError:
        return None, None

    Thread(target=server.serve_forever, daemon=True).start()
    return server, code_holder


def run_oauth_flow():
    """Run the interactive OAuth 2.0 flow (headless mode)."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    import webbrowser

    if not os.path.exists(CREDENTIALS_PATH):
        print(f"❌ Gmail credentials not found at: {CREDENTIALS_PATH}")
        print()
        print("To set up OAuth: ")
        print("1. Go to Google Cloud Console (console.cloud.google.com)")
        print("2. Create an OAuth 2.0 Client ID (Desktop application)")
        print("3. Download the JSON and save as:", CREDENTIALS_PATH)
        print()
        print("Or use --test flag with existing credentials if you already have them.")
        sys.exit(1)

    redirect_uri = os.getenv("GMAIL_REDIRECT_URI", "http://localhost:8000/api/auth/google/callback")

    flow = InstalledAppFlow.from_client_secrets_file(
        CREDENTIALS_PATH, SCOPES, redirect_uri=redirect_uri,
        autogenerate_code_verifier=False
    )

    # Generate the auth URL with PKCE (library auto-generates code_verifier)
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent"
    )

    print(f"\n🔗 Please visit this URL to authorize the application:")
    print(f"\n{auth_url}\n")

    # Try to open browser automatically
    try:
        webbrowser.open(auth_url)
        print("Browser opened automatically. If not, copy the URL above.")
    except Exception:
        print("Could not open browser automatically. Please open the URL manually.")

    # Try to capture the code via a local callback server
    parsed_redirect = urlparse(redirect_uri)
    if parsed_redirect.scheme == "http":
        server, code_holder = _start_callback_server(redirect_uri)
        if server:
            print(f"\n⏳ Waiting for authorization callback at {redirect_uri} ...")
            print("   (Paste the full redirect URL here if the callback doesn't arrive.)")
            import time as _time
            deadline = _time.time() + 180
            while _time.time() < deadline and code_holder[0] is None:
                _time.sleep(1)
            server.shutdown()
            if code_holder[0]:
                auth_code = code_holder[0]
                print(f"\n✅ Authorization code captured via callback.")
            else:
                print("\n⚠️  No callback received. Falling back to manual entry.")
                auth_code = input("Authorization code (or full redirect URL): ").strip()
        else:
            print(f"\n⚠️  Could not bind callback port {parsed_redirect.port or 8080}.")
            auth_code = input("Authorization code (or full redirect URL): ").strip()
    else:
        print("\nAfter authorizing, paste the authorization code here:")
        auth_code = input("Authorization code: ").strip()

    # Accept a full redirect URL and extract the code from it
    if auth_code and ("?code=" in auth_code or "code=" in auth_code):
        qs = parse_qs(urlparse(auth_code).query)
        if "code" in qs:
            auth_code = qs["code"][0]
            print("✅ Extracted authorization code from redirect URL.")

    if not auth_code:
        print("❌ No authorization code provided")
        sys.exit(1)

    # Exchange the code for credentials.
    # When code_challenge_method is set, authorization_url() stores the matching
    # verifier on the flow; fetch_token() will use it automatically.
    flow.fetch_token(code=auth_code)
    creds = flow.credentials

    return creds


def verify_gmail_access(creds):
    """Verify the token works with a test Gmail fetch."""
    try:
        service = build("gmail", "v1", credentials=creds)

        # Try to fetch the user's profile
        profile = service.users().getProfile(userId="me").execute()

        print(f"✅ Gmail access verified!")
        print(f"   - User ID: {profile.get('emailAddress', 'unknown')}")
        print(f"   - Messages total: {profile.get('messagesTotal', 'unknown')}")
        print(f"   - History ID: {profile.get('historyId', 'unknown')}")
        return True

    except Exception as e:
        print(f"⚠️  Gmail access verification warning: {e}")
        print("   Token may have limited scope or be invalid.")
        return False


def main():
    parser = argparse.ArgumentParser(description="Gmail OAuth 2.0 setup script")
    parser.add_argument("--test", action="store_true",
                        help="Test existing token validity without new OAuth flow")
    parser.add_argument("--auto", action="store_true",
                        help="Run OAuth flow non-interactively (uses default port)")
    args = parser.parse_args()

    print("=" * 60)
    print("🔐 Gmail OAuth 2.0 Setup for Gmail Agent")
    print("=" * 60)

    if args.test:
        print("\n🔍 Testing existing token...")
        creds = load_token_encrypted(TOKEN_PATH, ENCRYPTION_KEY_PATH)
        if creds:
            if creds.expired and creds.refresh_token:
                from google.auth.transport.requests import Request
                creds.refresh(Request())
                print("✅ Token refreshed successfully")
            store_token_encrypted(creds, ENCRYPTION_KEY_PATH, TOKEN_PATH)

            if verify_gmail_access(creds):
                print("\n✅ OAuth setup complete! Token is valid and verified.")
            else:
                print("\n⚠️  Token exists but Gmail access verification failed.")
                print("   You may need to re-run OAuth flow.")
        else:
            print("❌ No valid token found. Run without --test to set up.")
        return

    # Normal OAuth flow
    print("\n🔓 Starting OAuth 2.0 flow...")
    print("   This will open a browser window for Google authentication.")
    print("   If no browser opens, visit the URL printed below and authorize.")
    print()

    creds = run_oauth_flow()

    # Save credentials encrypted
    store_token_encrypted(creds, ENCRYPTION_KEY_PATH, TOKEN_PATH)

    # Verify the token works
    print("\n🔍 Verifying Gmail access...")
    if verify_gmail_access(creds):
        print("\n✅ OAuth setup complete!")
        print("   - Token stored encrypted at: {}".format(TOKEN_PATH))
        print("   - Encryption key stored at:  {}".format(ENCRYPTION_KEY_PATH))
        print("   - Gmail access verified successfully.")
        print()
        print("You can now run: python scripts/gmail_oauth.py --test")
    else:
        print("\n⚠️  OAuth completed but Gmail verification had issues.")
        print("   The token may still work, but with limited functionality.")


if __name__ == "__main__":
    main()