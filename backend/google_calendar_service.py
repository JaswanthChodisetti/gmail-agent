"""Google Calendar service for placement reminder events."""

import os
import logging
import httpx
from datetime import datetime, timedelta, timezone

from shared.models import ErrorCode, ERROR_CODES

logger = logging.getLogger(__name__)


class GoogleCalendarService:
    """Google Calendar API integration for timed reminders."""

    def __init__(self):
        self.client_id = os.getenv("GOOGLE_CLIENT_ID", "") or os.getenv("GMAIL_OAUTH_CLIENT_ID", "")
        self.client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "") or os.getenv("GMAIL_OAUTH_CLIENT_SECRET", "")
        self.calendar_id = os.getenv("GOOGLE_CALENDAR_ID", "primary")

        self.http_client = httpx.AsyncClient(
            timeout=30.0,
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
        )

    async def _get_access_token(self) -> str:
        """Get valid access token from database."""
        try:
            from backend.database import get_session, SettingsModel
            from cryptography.fernet import Fernet

            enc_key = os.getenv("ENCRYPTION_KEY")
            if not enc_key:
                return ""

            f = Fernet(enc_key.encode())

            db = get_session()
            try:
                access_setting = db.query(SettingsModel).filter(SettingsModel.key == "google_access_token").first()
                if access_setting and access_setting.value_encrypted:
                    return f.decrypt(access_setting.value_encrypted.encode()).decode()
            finally:
                db.close()
        except Exception as e:
            logger.error(f"Failed to get access token from database: {e}")
        return ""

    async def _get_credentials(self) -> dict:
        """Get valid credentials for Calendar API."""
        access_token = await self._get_access_token()
        if not access_token:
            return {"error": "no_access_token"}

        return {
            "access_token": access_token,
            "refresh_token": "",  # Not needed for access token flow
        }

    async def create_reminder_event(
        self,
        title: str,
        deadline: datetime,
        advance_minutes: int,
        description: str = "",
    ) -> dict:
        """Create a Google Calendar event for advance reminder.

        Args:
            title: Event title (e.g., "ABC Technologies — Application Deadline")
            deadline: The actual deadline datetime
            advance_minutes: How many minutes before deadline to fire reminder
            description: Additional description text
        """
        try:
            # Calculate reminder time
            reminder_time = deadline - timedelta(minutes=advance_minutes)

            # Ensure timezone-aware
            if reminder_time.tzinfo is None:
                reminder_time = reminder_time.replace(
                    tzinfo=timezone.utc
                )
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)

            # Event body
            event = {
                "summary": title,
                "description": description,
                "start": {
                    "dateTime": deadline.isoformat(),
                    "timeZone": "Asia/Kolkata",
                },
                "end": {
                    "dateTime": (deadline + timedelta(hours=1)).isoformat(),
                    "timeZone": "Asia/Kolkata",
                },
                "reminders": {
                    "useDefault": False,
                    "overrides": [
                        # popup: in-app alert on a device actively showing this calendar
                        {"method": "popup", "minutes": advance_minutes},
                        # email: guaranteed delivery to the account's inbox even when
                        # no device is open — the reliable Google-side channel
                        {"method": "email", "minutes": advance_minutes},
                        # dialog: native OS notification as a redundant surface
                        {"method": "dialog", "minutes": advance_minutes},
                    ],
                },
                "extendedProperties": {
                    "private": {
                        "type": "placement_reminder",
                        "deadline_id": str(deadline.timestamp()),
                        "advance_minutes": str(advance_minutes),
                    }
                },
            }

            # Make API call
            url = f"https://www.googleapis.com/calendar/v3/calendars/{self.calendar_id}/events"
            access_token = await self._get_access_token()

            response = await self.http_client.post(
                url,
                json=event,
                params={"access_token": access_token},
            )

            if response.status_code == 200:
                result = response.json()
                logger.info(
                    f"Created Calendar event: {title} - reminder in {advance_minutes}min"
                )
                return {
                    "status": "created",
                    "event_id": result.get("id"),
                    "reminder_time": reminder_time.isoformat(),
                }
            elif response.status_code == 401:
                logger.error("[GCAL_Auth_001] Invalid Calendar credentials")
                return {"status": "auth_error", "error": "invalid_credentials"}
            else:
                logger.error(
                    f"[GCAL_001] Calendar API error: {response.status_code} - {response.text}"
                )
                return {
                    "status": "error",
                    "error": f"API error: {response.status_code}",
                }

        except httpx.TimeoutException:
            logger.error("[GCAL_001] Calendar API timeout")
            return {"status": "timeout"}
        except Exception as e:
            logger.error(f"[GCAL_001] Calendar creation failed: {e}")
            return {"status": "error", "error": str(e)}

    async def list_upcoming_events(self, max_results: int = 10) -> list:
        """List upcoming Calendar events."""
        try:
            url = f"https://www.googleapis.com/calendar/v3/calendars/{self.calendar_id}/events"
            access_token = await self._get_access_token()

            response = await self.http_client.get(
                url,
                params={
                    "access_token": access_token,
                    "maxResults": max_results,
                    "orderBy": "startTime",
                    "singleEvents": "true",
                },
            )

            if response.status_code == 200:
                result = response.json()
                events = result.get("items", [])
                return events
            else:
                logger.error(
                    f"[GCAL_002] List events error: {response.status_code}"
                )
                return []
        except Exception as e:
            logger.error(f"[GCAL_002] List events failed: {e}")
            return []

    async def delete_event(self, event_id: str) -> dict:
        """Delete a Calendar event."""
        try:
            url = f"https://www.googleapis.com/calendar/v3/calendars/{self.calendar_id}/events/{event_id}"
            access_token = await self._get_access_token()

            response = await self.http_client.delete(
                url,
                params={"access_token": access_token},
            )

            if response.status_code == 200:
                logger.info(f"Deleted Calendar event: {event_id}")
                return {"status": "deleted"}
            else:
                logger.error(
                    f"[GCAL_003] Delete event error: {response.status_code}"
                )
                return {"status": "error", "error": f"API error: {response.status_code}"}
        except Exception as e:
            logger.error(f"[GCAL_003] Delete event failed: {e}")
            return {"status": "error", "error": str(e)}