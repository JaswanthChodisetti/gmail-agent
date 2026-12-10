#!/usr/bin/env python3
"""Personal Gmail email processor.

Processes personal Gmail emails, identifies application-related emails,
and integrates with the same database as college emails.

Usage:
    python scripts/personal_email_processor.py --max-results 50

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
import logging
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional
from urllib.parse import quote

# Configure logging with JSON format
from shared.logging_config import setup_logging, get_logger
setup_logging()
logger = get_logger("personal_email_processor")

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from cryptography.fernet import Fernet


# OAuth Scopes for personal Gmail
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/tasks",
]

# Token storage paths
PERSONAL_TOKEN_PATH = os.getenv("PERSONAL_GMAIL_TOKEN_PATH", "./personal_token.json")


class PersonalEmailProcessor:
    """Process personal Gmail emails and store in database."""

    def __init__(self, db_session=None):
        self.service = None
        self.creds = None

        if db_session:
            self.db = db_session
        else:
            from backend.database import get_session
            self.db = get_session()

    def get_encryption_key(self) -> bytes:
        """Get the encryption key."""
        key = os.getenv("ENCRYPTION_KEY")
        if key:
            return key.encode()

        enc_key_path = os.getenv("ENCRYPTION_KEY_PATH", "./.enc_key")
        if os.path.exists(enc_key_path):
            with open(enc_key_path, 'rb') as f:
                return f.read()

        raise ValueError("Encryption key not found")

    def load_encrypted_token(self) -> Optional[Credentials]:
        """Load encrypted token from personal Gmail token file."""
        token_path = os.getenv("PERSONAL_GMAIL_TOKEN_PATH", "./personal_token.json")

        if not os.path.exists(token_path):
            return None

        f = Fernet(self.get_encryption_key())

        with open(token_path, 'r') as token_file:
            encrypted_token = token_file.read()

        try:
            decrypted = f.decrypt(encrypted_token.encode()).decode()
            creds_dict = json.loads(decrypted)
            return Credentials(**creds_dict)
        except Exception as e:
            logger.error(f"Failed to decrypt token: {e}")
            return None

    def store_token_encrypted(self, creds: Credentials):
        """Store credentials encrypted."""
        token_path = os.getenv("PERSONAL_GMAIL_TOKEN_PATH", "./personal_token.json")
        f = Fernet(self.get_encryption_key())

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

    def authenticate(self):
        """Authenticate with Gmail OAuth flow using manual OOB code exchange."""
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request

        self.creds = self.load_encrypted_token()

        if not self.creds or not self.creds.valid:
            if self.creds and self.creds.expired and self.creds.refresh_token:
                self.creds.refresh(Request())
                self.store_token_encrypted(self.creds)
            else:
                credentials_path = os.getenv("PERSONAL_GMAIL_CREDENTIALS_PATH", "./personal_credentials.json")

                if not os.path.exists(credentials_path):
                    raise ValueError(
                        f"Personal Gmail credentials not found at {credentials_path}. "
                        "Download OAuth client credentials from Google Cloud Console."
                    )

                client_id = os.getenv("PERSONAL_GMAIL_CLIENT_ID")
                client_secret = os.getenv("PERSONAL_GMAIL_CLIENT_SECRET")
                if not client_id or not client_secret:
                    raise ValueError(
                        "PERSONAL_GMAIL_CLIENT_ID and PERSONAL_GMAIL_CLIENT_SECRET "
                        "must be set in .env"
                    )

                scope_str = " ".join(SCOPES)
                auth_url = (
                    f"https://accounts.google.com/o/oauth2/v2/auth?"
                    f"client_id={client_id}"
                    f"&redirect_uri=urn%3Aietf%3Awg%3Aoauth%3A2.0%3Aoob"
                    f"&response_type=code"
                    f"&scope={quote(scope_str)}"
                    f"&access_type=offline"
                    f"&prompt=consent"
                )

                print("\n" + "=" * 60)
                print("PERSONAL GMAIL OAuth Flow")
                print("=" * 60)
                print(f"\n1. Open this URL in your browser:")
                print(f"   {auth_url}\n")
                print("2. Sign in with your personal Gmail account")
                print("3. Grant the requested permissions")
                print("4. Copy the authorization code shown on the page")
                print("5. Paste it below:\n")

                auth_code = input("Authorization code: ").strip()
                if not auth_code:
                    raise ValueError("No authorization code provided")

                # Exchange code for tokens directly via API
                token_url = "https://oauth2.googleapis.com/token"
                import httpx
                resp = httpx.post(token_url, data={
                    "code": auth_code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": "urn:ietf:wg:oauth:2.0:oob",
                    "grant_type": "authorization_code",
                })
                if resp.status_code != 200:
                    raise RuntimeError(
                        f"Token exchange failed ({resp.status_code}): {resp.text}"
                    )

                token_data = resp.json()
                self.creds = Credentials(
                    token=token_data["access_token"],
                    refresh_token=token_data.get("refresh_token"),
                    token_uri=token_url,
                    client_id=client_id,
                    client_secret=client_secret,
                    scopes=SCOPES,
                )
                self.store_token_encrypted(self.creds)
                print("  Authentication successful!")

        self.service = build("gmail", "v1", credentials=self.creds)
        return self.service

    def _is_college_email(self, sender: str, subject: str = "") -> bool:
        """Check if email is from college (to be filtered out)."""
        COLLEGE_DOMAINS = [
            "vitapstudent.ac.in",
            "vit.ac.in",
        ]
        COLLEGE_KEYWORDS = ["vplm", "cdc", "placement", "vitsco", "vplm-", "vit placement"]

        sender_lower = sender.lower()
        for domain in COLLEGE_DOMAINS:
            if domain in sender_lower:
                return True

        subject_lower = subject.lower()
        for keyword in COLLEGE_KEYWORDS:
            if keyword in subject_lower:
                return True

        return False

    def fetch_emails(self, max_results: int = 50, filter_college: bool = True) -> List[Dict]:
        """Fetch emails from personal Gmail."""
        if not self.service:
            self.authenticate()

        # Query for application-related emails
        query = (
            "application OR offer OR interview OR resume OR selection OR "
            "hiring OR job OR opportunity OR position OR recruitment OR "
            "internship OR placement OR "
            "job offer OR offer letter OR interview scheduled OR assessment"
        )

        result = self.service.users().messages().list(
            userId="me",
            maxResults=max_results,
            q=query,
        ).execute()

        messages = result.get("messages", [])
        emails = []

        for msg in messages:
            msg_data = self.service.users().messages().get(
                userId="me", id=msg["id"]
            ).execute()

            headers = {h["name"]: h["value"] for h in msg_data.get("payload", {}).get("headers", [])}
            sender = headers.get("From", "")
            subject = headers.get("Subject", "")

            # Filter out college emails
            if filter_college and self._is_college_email(sender, subject):
                continue

            body_preview = self._extract_body(msg_data)

            email_info = {
                "id": msg["id"],
                "gmail_message_id": f"personal_{msg['id']}",
                "subject": subject,
                "sender": sender,
                "received_at": datetime.now().isoformat(),
                "body_preview": body_preview[:500] if body_preview else "",
            }
            emails.append(email_info)

        return emails

    def _extract_body(self, msg_data: dict) -> str:
        """Extract email body."""
        payload = msg_data.get("payload", {})
        parts = payload.get("parts", [])

        if parts:
            for part in parts:
                if part.get("mimeType") == "text/plain":
                    data = part.get("body", {}).get("data", "")
                    if data:
                        try:
                            decoded = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                            return decoded
                        except:
                            pass

        if payload.get("body", {}).get("data"):
            data = payload["body"].get("data", "")
            if data:
                try:
                    decoded = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                    return decoded
                except:
                    pass

        return ""

    def classify_email(self, email_data: dict) -> dict:
        """Classify email using keyword rules."""
        from scripts.keyword_classifier import classify as keyword_classify

        subject = email_data.get("subject", "")
        body = email_data.get("body_preview", "")

        return keyword_classify(subject, body)

    def process_and_save(self, max_results: int = 50):
        """Fetch, classify, and save emails to database."""
        from backend.database import Email
        from shared.models import EmailStatus

        # Fetch emails
        emails_data = self.fetch_emails(max_results=max_results)

        if not emails_data:
            logger.info("No new personal emails found")
            return {"status": "no_new_emails"}

        processed = 0
        saved = 0
        failed = 0
        classifications = {}

        if self.db is not None:
            db = self.db
            close_db = False
        else:
            from backend.database import get_session
            db = get_session()
            close_db = True

        try:
            for email_data in emails_data:
                try:
                    # Check for duplicates
                    existing = db.query(Email).filter(
                        Email.gmail_message_id == email_data["gmail_message_id"]
                    ).first()

                    if existing:
                        processed += 1
                        continue

                    # Classify email
                    result = self.classify_email(email_data)
                    classification = result.get("classification", "Other")
                    priority = result.get("priority", "MEDIUM")
                    extracted_dat = result.get("extracted_data", {})

                    # Parse deadline_date from extracted deadline text (same rules as college pipeline)
                    from scripts.email_processor import _parse_deadline_text
                    deadline_date = _parse_deadline_text(extracted_dat.get("deadline"))

                    classifications[classification] = classifications.get(classification, 0) + 1

                    # Create email record
                    email = Email(
                        gmail_message_id=email_data["gmail_message_id"],
                        subject=email_data.get("subject", ""),
                        sender=email_data.get("sender", ""),
                        received_at=datetime.utcnow(),
                        body_preview=email_data.get("body_preview", ""),
                        classification=classification,
                        extracted_data=json.dumps(extracted_dat) if extracted_dat else None,
                        priority=priority,
                        status=EmailStatus.CLASSIFIED.value,
                        email_source="personal",
                        deadline_date=deadline_date
                    )

                    db.add(email)
                    db.commit()
                    saved += 1
                    processed += 1

                except Exception as e:
                    failed += 1
                    logger.error(f"Failed to process email {email_data.get('gmail_message_id')}: {e}")

            return {
                "status": "processed",
                "total_fetched": len(emails_data),
                "unique_processed": processed,
                "saved": saved,
                "failed": failed,
                "classifications": classifications,
            }

        finally:
            if close_db:
                db.close()


def main():
    parser = argparse.ArgumentParser(
        description="Personal Gmail Email Processor"
    )
    parser.add_argument(
        "--max-results",
        type=int,
        default=50,
        help="Maximum number of emails to fetch"
    )

    args = parser.parse_args()

    processor = PersonalEmailProcessor()
    result = processor.process_and_save(max_results=args.max_results)

    logger.info(f"Processing complete:")
    logger.info(f"  Total fetched: {result.get('total_fetched', 0)}")
    logger.info(f"  Saved: {result.get('saved', 0)}")
    logger.info(f"  Failed: {result.get('failed', 0)}")
    logger.info(f"  Classifications: {result.get('classifications', {})}")


if __name__ == "__main__":
    main()