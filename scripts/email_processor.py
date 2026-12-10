#!/usr/bin/env python3
"""Email processing pipeline for Gmail Agent.

Fetches emails from Gmail, deduplicates, extracts content, classifies with AI,
and saves to database. Runs as a background service or on-demand.
"""

import asyncio
import json
import logging
import os
import re
from datetime import datetime
from typing import List, Dict, Any, Optional

import httpx
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials

from shared.models import EmailStatus, EmailCategory, Priority
from backend.database import get_session, Email, FailedEmail
from backend.gmail_service import GmailService
from backend.google_tasks_service import GoogleTasksService
from backend.google_calendar_service import GoogleCalendarService
from scripts.keyword_classifier import classify as keyword_classify


def _parse_deadline_text(text: Optional[str]) -> Optional[datetime]:
    """Parse deadline string into datetime, or None if ambiguous/time-only.

    Supports formats:
    - "4 December 2026", "04 December 2026"
    - "4th December 2026" (ordinal suffixes stripped)
    - "4 December 2026 11:59pm", "04 December 2026 8:30am", "15 January 2027 at 11:59 PM"
    - "04/12/2026" (interpreted as DD/MM/YYYY for Indian CDC system)

    Returns None for time-only values (e.g., "3:45pm") or unsupported formats.
    Never invents a date from time-only strings.
    """
    if not text:
        return None

    # Reject time-only strings: no 4-digit year means we cannot infer a date
    if not re.search(r"\d{4}", text):
        return None

    # Normalize: remove ordinal suffixes (th, st, nd, rd) and clean punctuation
    norm = re.sub(r"(\d+)(th|st|nd|rd)", r"\1", text, flags=re.IGNORECASE)
    norm = norm.strip(",").strip()
    # Remove common prepositions before time (e.g., "at 11:59 PM" -> "11:59 PM")
    norm = re.sub(r"\bat\s+", "", norm, flags=re.IGNORECASE)

    # Define format variants to try
    formats = [
        "%d %B %Y %I:%M%p",      # 4 December 2026 11:59pm
        "%d %B %Y %I:%M %p",     # 4 December 2026 11:59 pm
        "%d %B %Y",              # 4 December 2026
        "%B %d %Y %H:%M",         # December 4, 2026 11:59
        "%B %d %Y",               # December 4, 2026
        "%d/%m/%Y",              # 04/12/2026 (DD/MM/YYYY for Indian CDC system)
    ]

    for fmt in formats:
        try:
            return datetime.strptime(norm, fmt)
        except ValueError:
            continue

    return None


# Configure logging with JSON format
from shared.logging_config import setup_logging, get_logger
setup_logging()
logger = get_logger("email_processor")


class EmailProcessor:
    """Processes emails: fetch, deduplicate, classify, and store."""

    def __init__(self):
        self.gmail_service = GmailService()
        self.calendar_service = GoogleCalendarService()
        self.tasks_service = GoogleTasksService()
        self.gemini_client = httpx.AsyncClient(
            base_url="https://generativelanguage.googleapis.com",
            timeout=30,
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=100)
        )
        self.api_key = os.getenv("GEMINI_API_KEY")
        # Model is configurable via GEMINI_MODEL so free-tier quota/availability
        # changes don't require code edits. Default is the newest flash model.
        self.model = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

    async def fetch_emails_async(self, max_results: int = 50) -> List[Dict[str, Any]]:
        """Fetch emails asynchronously using thread pool.

        Args:
            max_results: Maximum number of emails to fetch
        Returns:
            List of email dictionaries
        """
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
        """Deduplicate emails by gmail_message_id.

        Args:
            emails: List of raw email dictionaries
            db_session: SQLAlchemy session
        Returns:
            List of unique emails
        """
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
        """Classify email using Gemini AI.

        Args:
            email_data: Email data dictionary
        Returns:
            Updated email data with classification
        """
        try:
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

Email subject: {email_data.get('subject', 'No subject')}
Email body preview: {email_data.get('body_preview', 'No body')[:500]}
Email sender: {email_data.get('sender', 'Unknown')}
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
            # so a busy Gemini endpoint doesn't silently degrade a whole batch to "Other".
            # Per-minute rate-limit 429s (free tier ~15 RPM) honor the RetryInfo
            # retryDelay and get retried; a genuine daily-quota 429 is not
            # transient — stop and surface it clearly.
            transient = {429, 500, 502, 503, 504}
            max_retries = 6
            for attempt in range(2, max_retries + 1):
                if response is None or response.status_code not in transient:
                    break
                if response.status_code == 429:
                    body_lower = response.text.lower()
                    if "per day" in body_lower or "requestsperday" in body_lower:
                        logger.error("Gemini daily quota exhausted — "
                                     "retry tomorrow or set GEMINI_MODEL to a model with free quota.")
                        break
                    # Per-minute limit: honor RetryInfo.retryDelay (was 47s in observed failures)
                    delay = 45.0
                    try:
                        for detail in response.json().get("error", {}).get("details", []):
                            if "retryDelay" in detail:
                                delay = float(str(detail["retryDelay"]).rstrip("s"))
                    except Exception:
                        pass
                    logger.warning(f"Gemini 429 per-minute rate limit (attempt {attempt - 1}), "
                                   f"retrying in {delay}s")
                    await asyncio.sleep(delay)
                else:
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

    async def process_email(self, email_data: Dict[str, Any], db_session) -> Optional[Email]:
        """Process a single email: classify and save to database.

        Classification is keyword-first: the deterministic rule engine handles
        every placement email it recognizes (no API call, no quota). Only when
        the rules miss AND CLASSIFIER_BACKEND=gemini is set does it escalate to
        Gemini. Default CLASSIFIER_BACKEND=keyword never calls an LLM.
        """
        try:
            subject = email_data.get("subject", "")
            body = email_data.get("body_preview", "")
            result = keyword_classify(subject, body)

            # Escalate a rule miss to Gemini only when explicitly enabled.
            if result["needs_llm"] and os.getenv("CLASSIFIER_BACKEND", "keyword") == "gemini":
                result = await self.classify_with_gemini(email_data)
            else:
                logger.info(f"Keyword-classified email: {result['classification']} "
                            f"(needs_llm={result['needs_llm']})")

            classification_result = result

            # Extract deadline_date from extracted_data.deadline string
            deadline_text = classification_result.get("extracted_data", {}).get("deadline")
            deadline_date = _parse_deadline_text(deadline_text)

            # Prepare email record
            email_record = Email(
                gmail_message_id=email_data["gmail_message_id"],
                subject=email_data.get("subject", ""),
                sender=email_data.get("sender", ""),
                received_at=datetime.fromisoformat(email_data.get("received_at", datetime.utcnow().isoformat())),
                body_preview=email_data.get("body_preview", ""),
                classification=classification_result.get("classification", EmailCategory.OTHER.value),
                extracted_data=json.dumps(classification_result.get("extracted_data", {})),
                priority=classification_result.get("priority", Priority.MEDIUM.value),
                status=EmailStatus.CLASSIFIED.value,
                deadline_date=deadline_date,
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
        """Process a batch of emails.

        Args:
            emails: List of email dictionaries
        Returns:
            Processing results summary
        """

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

            # Pacing is only needed when the Gemini fallback can fire
            # (~15 RPM free-tier limit on flash-lite). Pure keyword runs
            # make zero API calls, so no pacing.
            use_gemini = os.getenv("CLASSIFIER_BACKEND", "keyword") == "gemini"

            for index, email in enumerate(unique_emails):
                try:
                    processed = await self.process_email(email, db_session)
                    if processed:
                        results["processed"] += 1
                        results["classifications"][processed.classification] += 1
                        results["priorities"][processed.priority] += 1
                    else:
                        results["failed"] += 1
                except Exception as e:
                    logger.error(f"Failed to process email {email.get('gmail_message_id')}: {e}")
                    results["failed"] += 1
                if use_gemini and index < len(unique_emails) - 1:
                    await asyncio.sleep(5)

            db_session.commit()
        except Exception as e:
            logger.error(f"Processing batch failed: {e}")
            results["failed"] = results["unique"]
        finally:
            db_session.close()

        return results

    async def send_digest_notification(self, processed_count: int):
        """Send digest notification via Google Tasks.
        """
        try:
            from datetime import datetime, timedelta, timezone
            title = f"📧 {processed_count} new placement emails to review"
            notes = f"Processed {processed_count} new placement emails. Check Gmail Agent dashboard for details."
            due = datetime.now(timezone.utc) + timedelta(days=2)
            result = await self.tasks_service.create_task(
                title=title,
                notes=notes,
                due=due,
            )
            logger.info(f"Digest notification sent via Google Tasks: {result}")
        except Exception as e:
            logger.error(f"Failed to send digest notification: {e}")


async def main():
    """Main entry point for email processor."""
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

        # Send notification
        await processor.send_digest_notification(results["processed"])

    except Exception as e:
        logger.error(f"Email processor failed: {e}")


if __name__ == "__main__":
    # Run async main
    asyncio.run(main())