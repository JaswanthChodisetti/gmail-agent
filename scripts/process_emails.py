#!/usr/bin/env python3
"""Standalone email processor script.

Can be run manually or via cron/scheduler. Implements the full pipeline:
1. Fetch emails from Gmail
2. Deduplicate by message ID
3. Classify with Gemini AI
4. Save to database
5. Extract application channels
6. Send notification via Google Calendar/Tasks
"""

import asyncio
import json
import logging
import os
import sys
from datetime import datetime
from typing import List, Dict, Any, Optional

# Ensure project root is on sys.path when run as a script
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Load environment variables
from dotenv import load_dotenv
load_dotenv()

import httpx
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials

from shared.models import EmailStatus, EmailCategory, Priority, ErrorCode, ERROR_CODES
from scripts.gmail_oauth import load_token_encrypted, store_token_encrypted
from backend.database import Email, FailedEmail, get_session, ApplicationChannel as ACModel
from backend.gmail_service import GmailService
from backend.google_calendar_service import GoogleCalendarService
from backend.google_tasks_service import GoogleTasksService

# Configure logging
os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler("logs/email_processor.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class EmailProcessor:
    """Processes emails: fetch, deduplicate, classify, and store."""

    def __init__(self):
        self.gmail_service = GmailService()
        self.calendar_service = GoogleCalendarService()
        self.tasks_service = GoogleTasksService()
        self.gemini_client = httpx.AsyncClient(
            base_url="https://generativelanguage.googleapis.com",
            timeout=60.0,
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=100)
        )
        self.api_key = os.getenv("GEMINI_API_KEY")
        # Model is configurable via GEMINI_MODEL so free-tier quota/availability
        # changes don't require code edits. Default is the newest flash model.
        self.model = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

    async def fetch_emails_async(self, max_results: int = 50) -> List[Dict[str, Any]]:
        """Fetch emails asynchronously using thread pool."""
        loop = asyncio.get_event_loop()
        try:
            emails = await loop.run_in_executor(
                None, self.gmail_service.fetch_recent_emails, max_results
            )
            logger.info(f"Fetched {len(emails)} emails from Gmail")
            return emails
        except Exception as e:
            logger.error(f"Failed to fetch emails: {e}")
            raise

    async def deduplicate_emails(self, emails: List[Dict[str, Any]], db_session) -> List[Dict[str, Any]]:
        """Deduplicate emails by gmail_message_id."""
        existing_ids = set()
        # Get existing message IDs from database
        result = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: db_session.query(Email.gmail_message_id).filter(Email.gmail_message_id.in_([e["gmail_message_id"] for e in emails])).all()
        )
        existing_ids = {row[0] for row in result if row[0]}

        unique_emails = []
        for email in emails:
            if email["gmail_message_id"] not in existing_ids:
                unique_emails.append(email)
                existing_ids.add(email["gmail_message_id"])
        logger.info(f"Deduplicated to {len(unique_emails)} new emails")
        return unique_emails

    async def classify_with_gemini(self, email_data: Dict[str, Any]) -> Dict[str, Any]:
        """Classify email using Gemini AI."""
        try:
            body_preview = email_data.get('body_preview') or 'No body'
            subject = email_data.get('subject') or 'No subject'
            sender = email_data.get('sender') or 'Unknown'

            # Build the category set from the enum so the prompt stays in sync
            # with the app's real EmailCategory values (never a squashed subset).
            categories = [c.value for c in EmailCategory if c != EmailCategory.OTHER]
            priorities = [p.value for p in Priority]
            prompt = f"""Classify this placement/career email.

Return JSON with:
- classification: exactly one of {categories} or "Other"
- priority: exactly one of {priorities}
- extracted_data: object with keys company_name, role, location, deadline, contact_info (use null when not present)
- confidence: float 0-1

Guidance:
- "Result Announcement" / "Resume Shortlist" / "Offer Letter": selection lists, shortlists, PPO or offer results.
- "Assessment Link" / "GD/PI Schedule": online test links, GD/PI round schedules.
- "Interview Schedule": interview date/venue notices.
- "Pre-Placement Talk": company PPT notices.
- "Registration Link" / "Eligibility Criteria" / "Company Profile" / "Deadline Reminder" / "Placement Drive": registration, eligibility, company info, due dates, or drive announcements.
- Use "Other" only for genuinely unrelated mail (promotions, spam, personal, admin).

Email subject: {subject}
Email body preview: {body_preview[:500]}
Email sender: {sender}
"""

            response = await self.gemini_client.post(
                f"/v1beta/models/{self.model}:generateContent",
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0.2,
                        "maxOutputTokens": 500
                    }
                },
                headers={
                    "x-goog-api-key": self.api_key,
                    "Content-Type": "application/json"
                }
            )

            # Retry transient failures (overload/rate-limit/network) with backoff
            transient = {429, 500, 502, 503, 504}
            max_retries = 4
            for attempt in range(2, max_retries + 1):
                if response is None or response.status_code not in transient:
                    break
                wait = min(2 ** (attempt - 1), 30)
                logger.warning(f"Gemini {response.status_code if response else 'network error'} "
                               f"(attempt {attempt - 1}), retrying in {wait}s")
                await asyncio.sleep(wait)
                try:
                    response = await self.gemini_client.post(
                        f"/v1beta/models/{self.model}:generateContent",
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {
                                "responseMimeType": "application/json",
                                "temperature": 0.2,
                                "maxOutputTokens": 500
                            }
                        },
                        headers={
                            "x-goog-api-key": self.api_key,
                            "Content-Type": "application/json"
                        }
                    )
                except httpx.HTTPError as e:
                    logger.warning(f"Gemini request network error (attempt {attempt}): {e}")
                    response = None

            # Normalize Gemini's output to the app's EmailCategory / Priority enums.
            # Accept the exact category name first; fall back to fuzzy matching on
            # synonyms so a label Gemini paraphrases still lands in the right bucket.
            category_aliases = {
                EmailCategory.PLACEMENT_DRIVE.value: ("placement drive", "drive"),
                EmailCategory.INTERVIEW_SCHEDULE.value: ("interview schedule", "interview"),
                EmailCategory.ASSESSMENT_LINK.value: ("assessment", "online test", "assessment link"),
                EmailCategory.OFFER_LETTER.value: ("offer letter", "offer", "ppo"),
                EmailCategory.COMPANY_PROFILE.value: ("company profile", "company"),
                EmailCategory.ELIGIBILITY_CRITERIA.value: ("eligibility",),
                EmailCategory.DEADLINE_REMINDER.value: ("deadline",),
                EmailCategory.REGISTRATION_LINK.value: ("registration", "register"),
                EmailCategory.RESULT_ANNOUNCEMENT.value: ("result", "selection list", "shortlist"),
                EmailCategory.PRE_PLACEMENT_TALK.value: ("pre-placement talk", "ppt", "preplacement"),
                EmailCategory.RESUME_SHORTSLIST.value: ("resume shortlist", "shortlist", "resume"),
                EmailCategory.GD_PI_SCHEDULE.value: ("gd/pi", "gd pi", "gd/p"),
                EmailCategory.OTHER.value: ("other",),
            }
            valid_categories = {c.value for c in EmailCategory}
            valid_priorities = {p.value for p in Priority}

            def normalize_category(raw: str) -> str:
                raw_norm = raw.strip()
                if raw_norm in valid_categories:
                    return raw_norm
                raw_lower = raw_norm.lower()
                for cat in valid_categories:
                    if cat.lower() == raw_lower:
                        return cat
                for cat, aliases in category_aliases.items():
                    if any(a in raw_lower for a in aliases):
                        return cat
                return EmailCategory.OTHER.value

            def normalize_priority(raw: str) -> str:
                raw_norm = raw.strip()
                if raw_norm in valid_priorities:
                    return raw_norm
                return Priority.MEDIUM.value

            if response.status_code == 200:
                result = response.json()
                content = result.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "{}")
                try:
                    classification = json.loads(content)
                    # Normalize classification to EmailCategory value
                    raw_class = classification.get("classification", "Other")
                    classification["classification"] = normalize_category(str(raw_class))
                    # Normalize priority
                    raw_priority = classification.get("priority", "MEDIUM")
                    classification["priority"] = normalize_priority(str(raw_priority))
                    logger.info(f"Classified email: {classification['classification']}")
                    return classification
                except json.JSONDecodeError:
                    logger.warning("Gemini returned non-JSON response")
                    return {
                        "classification": EmailCategory.OTHER.value,
                        "priority": Priority.MEDIUM.value,
                        "extracted_data": {},
                        "confidence": 0.0
                    }
            else:
                logger.error(f"Gemini API error: {response.status_code} - {response.text}")
                return {
                    "classification": EmailCategory.OTHER.value,
                    "priority": Priority.MEDIUM.value,
                    "extracted_data": {},
                    "confidence": 0.0
                }
        except Exception as e:
            logger.error(f"Gemini classification failed: {e}")
            return {
                "classification": EmailCategory.OTHER.value,
                "priority": Priority.MEDIUM.value,
                "extracted_data": {},
                "confidence": 0.0
            }

    async def extract_application_channels(
        self, email_data: Dict[str, Any], db_session) -> List[ACModel]:
        """Extract application channel info from email data."""
        from shared.models import ApplicationChannel as ACModel

        channels = []
        subject = email_data.get("subject", "")
        body = email_data.get("body_preview", "") or ""
        sender = email_data.get("sender", "")
        extracted_data = email_data.get("extracted_data", {})

        combined_text = f"{subject} {body}".lower()

        # Check for Google Form link
        has_google_form = "google.com/forms/" in combined_text or "docs.google.com/forms/" in combined_text
        mentions_google_form = "google form" in combined_text or "apply via google form" in combined_text

        # Channel detection logic
        mentions_neopat = "neopat" in combined_text
        mentions_portal = "portal" in combined_text or "apply in portal" in combined_text or "company portal" in combined_text

        # Check for "apply in portal and neopat too" pattern
        mentions_both = mentions_neopat and mentions_portal

        if has_google_form or mentions_google_form:
            # Google Form application
            channel = ACModel(
                email_id=email_data["gmail_message_id"],
                channel_type="google_form",
                platform_name="Google Form",
                application_url=extracted_data.get("application_url", ""),
                is_mandatory=True,
                status="pending",
            )
            channels.append(channel)

        elif mentions_both:
            # Dual portal: ask two separate questions
            # Channel 1: Neopat
            channel1 = ACModel(
                email_id=email_data["gmail_message_id"],
                channel_type="neopat",
                platform_name="Neopat",
                is_mandatory=True,
                status="pending",
            )
            channels.append(channel1)

            # Channel 2: Company portal
            channel2 = ACModel(
                email_id=email_data["gmail_message_id"],
                channel_type="company_portal",
                platform_name="Company Portal",
                is_mandatory=True,
                status="pending",
            )
            channels.append(channel2)

        elif mentions_neopat:
            # Neopat only
            channel = ACModel(
                email_id=email_data["gmail_message_id"],
                channel_type="neopat",
                platform_name="Neopat",
                is_mandatory=True,
                status="pending",
            )
            channels.append(channel)

        elif mentions_portal:
            # Company portal only
            channel = ACModel(
                email_id=email_data["gmail_message_id"],
                channel_type="company_portal",
                platform_name="Company Portal",
                is_mandatory=True,
                status="pending",
            )
            channels.append(channel)

        else:
            # No specific channel mentioned - check extracted_data for company info
            company_name = extracted_data.get("company_name", "")

            if company_name:
                # External application (email direct, etc.)
                channel = ACModel(
                    email_id=email_data["gmail_message_id"],
                    channel_type="external",
                    platform_name=company_name,
                    is_mandatory=False,
                    status="pending",
                )
                channels.append(channel)
            else:
                # Unclear channel
                channel = ACModel(
                    email_id=email_data["gmail_message_id"],
                    channel_type="unclear",
                    platform_name="Unspecified",
                    is_mandatory=False,
                    status="pending",
                )
                channels.append(channel)

        # Save channels to database
        for channel in channels:
            db_session.add(channel)

        db_session.commit()
        logger.info(f"Extracted {len(channels)} application channels for email {email_data.get('gmail_message_id')}")

        return channels

    async def process_email(self, email_data: Dict[str, Any], db_session) -> Optional[Email]:
        """Process a single email: classify and save to database."""
        try:
            # Classify email
            classification_result = await self.classify_with_gemini(email_data)

            # Prepare email record
            email_record = Email(
                gmail_message_id=email_data["gmail_message_id"],
                subject=email_data.get("subject", ""),
                sender=email_data.get("sender", ""),
                received_at=datetime.fromisoformat(email_data.get("received_at", datetime.utcnow().isoformat())),
                body_preview=email_data.get("body_preview", ""),
                classification=classification_result.get("classification", "OTHER"),
                extracted_data=json.dumps(classification_result.get("extracted_data", {})),
                priority=classification_result.get("priority", "MEDIUM"),
                status=EmailStatus.CLASSIFIED.value,
            )

            # Save to database
            db_session.add(email_record)
            db_session.commit()
            db_session.refresh(email_record)
            logger.info(f"Processed and saved email ID: {email_record.id}")
            return email_record
        except Exception as e:
            logger.error(f"Failed to process email: {e}")
            # Create failed email entry
            failed = FailedEmail(
                email_id=email_data.get("id"),
                error=str(e),
                retry_count=0,
                max_retries=3
            )
            db_session.add(failed)
            db_session.commit()
            return None

    async def process_batch(self, emails: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Process a batch of emails."""
        results = {
            "total": len(emails),
            "processed": 0,
            "failed": 0,
            "classifications": {c.value: 0 for c in EmailCategory},
            "priorities": {p.value: 0 for p in Priority}
        }

        db_session = get_session()
        try:
            # Deduplicate
            unique_emails = await self.deduplicate_emails(emails, db_session)
            results["unique"] = len(unique_emails)

            # Process each email
            for email in unique_emails:
                try:
                    processed = await self.process_email(email, db_session)
                    if processed:
                        results["processed"] += 1
                        results["classifications"][processed.classification] += 1
                        results["priorities"][processed.priority] += 1
                    else:
                        results["failed"] += 1
                except Exception as e:
                    logger.error(f"Batch processing error: {e}")
                    results["failed"] += 1

            db_session.commit()
        finally:
            db_session.close()

        return results

    async def send_digest_notification(self, processed_count: int):
        """Send digest notification via Google Calendar/Tasks."""
        try:
            message = f"📧 Processed {processed_count} new placement emails. Check Gmail Agent dashboard for details."

            # Create a Google Calendar reminder event for the digest
            from datetime import datetime, timedelta, timezone

            # Set deadline to 7 days from now for the digest reminder
            default_deadline = datetime.now(timezone.utc) + timedelta(days=7)

            result = await self.calendar_service.create_reminder_event(
                title=f"Placement Emails Digest - {processed_count} new emails",
                deadline=default_deadline,
                advance_minutes=4320,  # 3 days advance
                description=f"Reminder: {processed_count} new placement emails processed. Review dashboard for application opportunities."
            )

            logger.info(f"Digest notification sent via Calendar: {result}")
        except Exception as e:
            logger.error(f"Failed to send digest notification: {e}")


async def run_processor():
    """Run the email processor pipeline."""
    processor = EmailProcessor()
    try:
        # Fetch emails
        emails = await processor.fetch_emails_async(max_results=50)
        if not emails:
            logger.info("No new emails to process")
            return

        # Process batch
        results = await processor.process_batch(emails)
        logger.info(f"Processing complete: {results}")

        # Send notification (non-blocking for Calendar)
        await processor.send_digest_notification(results["processed"])

    except Exception as e:
        logger.error(f"Email processor failed: {e}")


if __name__ == "__main__":
    # Run async main
    asyncio.run(run_processor())