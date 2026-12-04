"""Personal Gmail service for OAuth 2.0 authentication and email fetching.

This service maintains independent authentication from the college Gmail account
while connecting emails to the same placement-management database.

Key features:
- Separate OAuth flow for personal Gmail accounts
- Domain filtering to exclude college emails (vIT student emails)
- Independent token storage (DB-backed via SettingsModel; also saved to file)
- Integration with existing email processing pipeline
"""

import os
import base64
import json
import logging
from datetime import datetime
from typing import List, Dict, Any, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

# Load environment variables from .env file
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from googleapiclient.discovery import build
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from shared.models import Priority, EmailStatus, EmailCategory

# Token storage paths for personal Gmail - configurable via environment
PERSONAL_TOKEN_PATH = os.getenv("PERSONAL_GMAIL_TOKEN_PATH", "./personal_token.json")
PERSONAL_CREDENTIALS_PATH = os.getenv(
    "PERSONAL_GMAIL_CREDENTIALS_PATH", "./personal_credentials.json"
)
PERSONAL_ENCRYPTION_KEY_PATH = os.getenv("PERSONAL_ENCRYPTION_KEY_PATH", "./.enc_key")

# Domain patterns for filtering
COLLEGE_DOMAINS = [
    "vitapstudent.ac.in",
    "vit.ac.in",
]

# Keywords that identify college placement-related emails
COLLEGE_KEYWORDS = ["vplm", "cdc", "placement", "vitsco", "vplm-", "vit placement"]

# OAuth scopes for personal Gmail
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/tasks",
]


def _get_encryption_key():
    """Get the Fernet encryption key."""
    enc_key_path = PERSONAL_ENCRYPTION_KEY_PATH
    if os.path.exists(enc_key_path):
        with open(enc_key_path, 'rb') as f:
            key = f.read()
            if len(key) == 44:
                return key
    # Generate a new key if missing/invalid
    from cryptography.fernet import Fernet
    key = Fernet.generate_key()
    with open(enc_key_path, 'wb') as f:
        f.write(key)
    os.chmod(enc_key_path, 0o600)
    return key


def _load_token_from_file(token_path: str) -> Optional[Credentials]:
    """Load encrypted token from file."""
    from cryptography.fernet import Fernet
    if not os.path.exists(token_path):
        return None
    try:
        key = _get_encryption_key()
        f = Fernet(key)
        with open(token_path, 'r') as fp:
            encrypted = fp.read().strip()
        decrypted = f.decrypt(encrypted.encode()).decode()
        creds_dict = json.loads(decrypted)
        return Credentials(**creds_dict)
    except Exception as e:
        logger.error(f"Failed to load token from {token_path}: {e}")
        return None


def _save_token_to_file(creds: Credentials, token_path: str):
    """Save credentials encrypted to file."""
    from cryptography.fernet import Fernet
    key = _get_encryption_key()
    f = Fernet(key)
    creds_dict = {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": creds.scopes,
    }
    encrypted = f.encrypt(json.dumps(creds_dict).encode()).decode()
    with open(token_path, 'w') as fp:
        fp.write(encrypted)
    logger.info(f"Stored personal Gmail token at: {token_path}")


class PersonalGmailService:
    """Gmail API service for personal account email fetching and processing."""

    def __init__(self):
        self.service = None
        self.creds = None
        self._token_path = PERSONAL_TOKEN_PATH
        self._credentials_path = PERSONAL_CREDENTIALS_PATH

    def _get_encryption_fernet(self):
        """Get a Fernet instance using the project's ENCRYPTION_KEY."""
        from cryptography.fernet import Fernet
        enc_key = os.getenv("ENCRYPTION_KEY")
        if not enc_key:
            # Fall back to .enc_key file
            return Fernet(_get_encryption_key())
        return Fernet(enc_key.encode())

    def _load_token_from_db(self):
        """Try to load personal Gmail tokens from the database (SettingsModel)."""
        try:
            from backend.database import get_session, SettingsModel
            db = get_session()
            try:
                f = self._get_encryption_fernet()
                access = db.query(SettingsModel).filter(
                    SettingsModel.key == "personal_gmail_access_token"
                ).first()
                refresh = db.query(SettingsModel).filter(
                    SettingsModel.key == "personal_gmail_refresh_token"
                ).first()
                if not access or not access.value_encrypted:
                    return None
                client_id = os.getenv("PERSONAL_GMAIL_CLIENT_ID")
                client_secret = os.getenv("PERSONAL_GMAIL_CLIENT_SECRET")
                if not client_id or not client_secret:
                    return None
                access_token = f.decrypt(access.value_encrypted.encode()).decode()
                refresh_token = None
                if refresh and refresh.value_encrypted:
                    refresh_token = f.decrypt(refresh.value_encrypted.encode()).decode()
                creds_dict = {
                    "token": access_token,
                    "refresh_token": refresh_token,
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "scopes": SCOPES,
                }
                return Credentials(**creds_dict)
            finally:
                db.close()
        except Exception:
            return None

    def _save_token_to_db(self, creds: Credentials):
        """Save personal Gmail tokens into the database (SettingsModel)."""
        try:
            from backend.database import get_session, SettingsModel
            db = get_session()
            try:
                f = self._get_encryption_fernet()
                access_val = f.encrypt(creds.token.encode()).decode()
                access_setting = db.query(SettingsModel).filter(
                    SettingsModel.key == "personal_gmail_access_token"
                ).first()
                if access_setting:
                    access_setting.value_encrypted = access_val
                else:
                    db.add(SettingsModel(
                        key="personal_gmail_access_token",
                        value_encrypted=access_val,
                        value_type="oauth_token",
                    ))
                if creds.refresh_token:
                    refresh_val = f.encrypt(creds.refresh_token.encode()).decode()
                    refresh_setting = db.query(SettingsModel).filter(
                        SettingsModel.key == "personal_gmail_refresh_token"
                    ).first()
                    if refresh_setting:
                        refresh_setting.value_encrypted = refresh_val
                    else:
                        db.add(SettingsModel(
                            key="personal_gmail_refresh_token",
                            value_encrypted=refresh_val,
                            value_type="oauth_token",
                        ))
                db.commit()
            finally:
                db.close()
        except Exception as e:
            logger.warning(f"Failed to save personal token to DB: {e}")

    def authenticate(self, interactive: bool = True) -> Any:
        """Authenticate with Gmail using OAuth 2.0 flow for personal account.

        Checks three token sources in order:
        1. Encrypted local file (personal_token.json)
        2. Database SettingsModel (personal_gmail_access_token / refresh_token)
        3. Interactive OOB browser flow (if neither source is available AND interactive=True)

        On success, tokens are saved to BOTH the file AND the database so
        subsequent runs can use either path.

        Args:
            interactive: If True (default), prompts for OAuth code via stdin.
                         If False, raises ValueError when no tokens exist.
        """
        # Try to load existing encrypted token from file
        self.creds = _load_token_from_file(self._token_path)

        # If file failed, try database-stored tokens
        if not self.creds or not self.creds.valid:
            self.creds = self._load_token_from_db()

        # If there are no (valid) credentials, let the user log in.
        if not self.creds or not self.creds.valid:
            # Refresh if expired
            if self.creds and self.creds.expired and self.creds.refresh_token:
                self.creds.refresh(Request())
                _save_token_to_file(self.creds, self._token_path)
                self._save_token_to_db(self.creds)
            # Otherwise, run OOB OAuth flow (only if interactive)
            else:
                if not interactive:
                    raise ValueError(
                        "Personal Gmail not authenticated. "
                        "Complete OAuth first via:\n"
                        "  curl -H \"X-API-Key: demo-key\" http://localhost:8000/api/auth/personal-gmail/start\n"
                        "  (Open URL, copy code, then call /callback)\n"
                        "Or run: python3 test_personal_oauth.py"
                    )
                if not os.path.exists(self._credentials_path):
                    raise FileNotFoundError(
                        f"Personal Gmail credentials not found at {self._credentials_path}. "
                        "Please download OAuth 2.0 client credentials from Google Cloud Console "
                        "for personal Gmail OAuth and save as personal_credentials.json"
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
                    f"client_id={quote(client_id)}"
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

                # Exchange code for tokens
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
                _save_token_to_file(self.creds, self._token_path)
                self._save_token_to_db(self.creds)
                logger.info("Personal Gmail authentication successful!")

        # Build the Gmail service
        self.service = build("gmail", "v1", credentials=self.creds)
        return self.service

    def is_authenticated(self) -> bool:
        """Check if personal Gmail service is authenticated."""
        return self.service is not None and self.creds is not None and self.creds.valid

    def _is_college_email(self, sender: str, subject: str = "") -> bool:
        """Check if email is from college (to be filtered out for personal processing).

        Args:
            sender: Email sender address
            subject: Email subject line

        Returns:
            True if email is from college, False if personal
        """
        # Check if sender contains college domain
        sender_lower = sender.lower()
        for domain in COLLEGE_DOMAINS:
            if domain in sender_lower:
                return True

        # Check if subject contains college keywords
        subject_lower = subject.lower()
        for keyword in COLLEGE_KEYWORDS:
            if keyword in subject_lower:
                return True

        return False

    def fetch_recent_emails(self, max_results: int = 50, filter_college: bool = True) -> List[Dict[str, Any]]:
        """Fetch recent emails from personal Gmail.

        Args:
            max_results: Maximum number of emails to fetch
            filter_college: Whether to filter out college emails (default True)

        Returns:
            List of email dictionaries
        """
        if not self.is_authenticated():
            self.authenticate()

        try:
            # Build query - look for application-related terms
            query = (
                "application OR offer OR interview OR resume OR selection OR "
                "hiring OR job OR opportunity OR position OR recruitment OR "
                "internship OR placement OR "
                "job offer OR offer letter OR interview scheduled OR assessment"
            )

            result = (
                self.service.users()
                .messages()
                .list(
                    userId="me",
                    maxResults=max_results,
                    q=query,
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
                sender = headers.get("From", "")
                subject = headers.get("Subject", "")

                # Filter out college emails if requested
                if filter_college and self._is_college_email(sender, subject):
                    continue

                email_info = {
                    "id": msg["id"],
                    "gmail_message_id": f"personal_{msg['id']}",  # Prefix to distinguish from college emails
                    "subject": subject,
                    "sender": sender,
                    "received_at": datetime.now().isoformat(),
                    "body_preview": self._extract_body_preview(msg_data),
                    "classification": None,
                    "extracted_data": None,
                    "priority": Priority.MEDIUM.value,
                    "status": EmailStatus.NEW.value,
                    "email_source": "personal",
                }
                emails.append(email_info)

            return emails

        except Exception as e:
            from shared.models import ErrorCode
            logger.error(f"[{ErrorCode.GMAIL_FETCH_002.code}] Personal Gmail fetch error: {e}")
            raise

    def _extract_body_preview(self, msg_data: dict) -> str:
        """Extract a preview of the email body."""
        payload = msg_data.get("payload", {})

        # Try to find text/plain part
        parts = payload.get("parts", [])
        if parts:
            for part in parts:
                if part.get("mimeType") == "text/plain":
                    data = part.get("body", {}).get("data", "")
                    if data:
                        try:
                            decoded = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                            return decoded[:200]  # First 200 chars
                        except Exception:
                            pass

        # Fallback to body if no parts
        if payload.get("body", {}).get("data"):
            data = payload["body"].get("data", "")
            if data:
                try:
                    decoded = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
                    return decoded[:200]
                except Exception:
                    pass

        return ""

    def classify_email(self, email_data: dict) -> dict:
        """Classify a personal email using keyword rules.

        Personal emails may be from various companies not seen in college emails,
        so the classification focuses on identifying application-related emails.
        """
        from scripts.keyword_classifier import classify as keyword_classify

        subject = email_data.get("subject", "")
        body = email_data.get("body_preview", "")

        result = keyword_classify(subject, body)

        return result

    def get_profile(self) -> dict:
        """Get the personal Gmail profile (email, message count, etc.)."""
        if not self.is_authenticated():
            self.authenticate()

        try:
            profile = self.service.users().getProfile(userId="me").execute()
            return {
                "email": profile.get("emailAddress", ""),
                "messages_total": profile.get("messagesTotal", 0),
                "history_id": profile.get("historyId", ""),
            }
        except Exception as e:
            logger.error(f"Error fetching profile: {e}")
            return {}


# Global instance for easy access
personal_gmail_service = PersonalGmailService()