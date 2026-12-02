"""Gmail service for OAuth 2.0 authentication and email fetching."""

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta

from googleapiclient.discovery import build
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

logger = logging.getLogger(__name__)

from shared.models import (
    Priority,
    EmailStatus,
    EmailCategory,
    ErrorCode,
    ERROR_CODES,
)

# Token encryption utilities - import from scripts
from scripts.gmail_oauth import load_token_encrypted, store_token_encrypted


# If modifying these scopes, delete the file token.json
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
APPLICATION_NAME = "Gmail Agent - Placement Mail Intelligence"

# Token storage path
TOKEN_PATH = os.getenv("GMAIL_TOKEN_PATH", "./token.json")
CREDENTIALS_PATH = os.getenv(
    "GMAIL_CREDENTIALS_PATH", "./credentials.json"
)


class GmailService:
    """Gmail API service with OAuth 2.0 authentication and email operations."""

    def __init__(self):
        self.service = None
        self.creds = None

    def authenticate(self):
        """Authenticate with Gmail using OAuth 2.0 flow."""
        from googleapiclient.discovery import build

        # Try to load existing encrypted token
        token_path = os.getenv("GMAIL_TOKEN_PATH", "./token.json")
        key_path = os.getenv("ENCRYPTION_KEY_PATH", "./.enc_key")

        self.creds = load_token_encrypted(token_path, key_path)

        # If there are no (valid) credentials, let the user log in.
        if not self.creds or not self.creds.valid:
            # Refresh if expired
            if self.creds and self.creds.expired and self.creds.refresh_token:
                from google.auth.transport.requests import Request
                self.creds.refresh(Request())
            # Otherwise, run OAuth flow
            else:
                if not os.path.exists(CREDENTIALS_PATH):
                    raise FileNotFoundError(
                        f"Gmail credentials not found at {CREDENTIALS_PATH}. "
                        "Please download OAuth 2.0 client credentials from Google Cloud Console."
                    )
                flow = InstalledAppFlow.from_client_secrets_file(
                    CREDENTIALS_PATH, SCOPES
                )
                self.creds = flow.run_local_server(port=0)

                # Store credentials encrypted for the next run
                store_token_encrypted(self.creds, key_path, token_path)

        # Build the Gmail service
        self.service = build("gmail", "v1", credentials=self.creds)
        return self.service

    def is_authenticated(self) -> bool:
        """Check if Gmail service is authenticated."""
        return self.service is not None and self.creds is not None and self.creds.valid

    def fetch_recent_emails(self, max_results: int = 50) -> list:
        """Fetch recent emails from Gmail."""
        if not self.is_authenticated():
            self.authenticate()

        try:
            result = (
                self.service.users()
                .messages()
                .list(
                    userId="me",
                    maxResults=max_results,
                    q=(
                        "placement OR drive OR interview OR eligibility OR "
                        "assessment OR internship OR hiring OR recruiter OR "
                        "offer letter OR appointment OR campus OR selection"
                    ),
                )
                .execute()
            )
            messages = result.get("messages", [])

            emails = []
            for msg in messages:
                msg_data = self.service.users().messages().get(
                    userId="me", id=msg["id"]
                ).execute()

                # Extract email headers and body
                headers = {h["name"]: h["value"] for h in msg_data.get("payload", {}).get("headers", [])}

                email_info = {
                    "id": msg["id"],
                    "gmail_message_id": msg["id"],
                    "subject": headers.get("Subject", ""),
                    "sender": headers.get("From", ""),
                    "received_at": datetime.now().isoformat(),
                    "body_preview": self._extract_body_preview(msg_data),
                    "classification": None,
                    "extracted_data": None,
                    "priority": Priority.MEDIUM.value,
                    "status": EmailStatus.NEW.value,
                }
                emails.append(email_info)

            return emails

        except Exception as e:
            # Log error with error code
            logger.error(f"[{ErrorCode.GMAIL_FETCH_001.code}] Gmail fetch error: {e}")
            raise

    def _extract_body_preview(self, msg_data: dict) -> str:
        """Extract a preview of the email body."""
        payload = msg_data.get("payload", {})

        # Try to find text/plain part
        parts = payload.get("parts", [])
        if parts:
            for part in parts:
                if part.get("mimeType") == "text/plain":
                    import base64
                    data = part.get("body", {}).get("data", "")
                    if data:
                        import base64
                        decoded = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                        return decoded[:200]  # First 200 chars

        # Fallback to body if no parts
        if payload.get("body", {}).get("data"):
            import base64
            data = payload["body"].get("data", "")
            if data:
                import base64
                decoded = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                return decoded[:200]

        return ""

    def classify_email(self, email_data: dict) -> dict:
        """Classify an email using AI - structured output."""
        # This will be implemented with the AI service
        # For now, return basic classification
        return {
            "classification": EmailCategory.OTHER.value,
            "priority": Priority.MEDIUM.value,
            "extracted_data": {},
        }

    def extract_email_info(self, email_data: dict) -> dict:
        """Extract structured information from email."""
        # This will be implemented with the AI service
        # For now, return empty extraction
        return {}

    def update_email_status(
        self, email_id: int, status: str, classification: str = None, extracted_data: dict = None
    ):
        """Update email status and classification in database."""
        # Implementation will use SQLAlchemy session
        pass