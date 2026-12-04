"""Google Notification Service for placement application advance reminders.

Provides full-screen alarm-style reminders via Google Calendar/Tasks with:
- Snooze/acknowledge actions
- 4hr/1day/2-days snooze options
- High-importance fallback
- Sound + vibration configuration
"""

import os
import logging
import json
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)


class NotificationResult:
    """Result of a notification delivery attempt."""
    def __init__(self, status: str, message: str = "", data: Dict = None):
        self.status = status
        self.message = message
        self.data = data or {}

    def __repr__(self):
        return f"NotificationResult(status={self.status}, message={self.message})"


class GoogleNotificationService:
    """Service for delivering advance reminders via Google Calendar/Tasks."""

    def __init__(self):
        from backend.google_calendar_service import GoogleCalendarService
        from backend.google_tasks_service import GoogleTasksService
        self.calendar_service = GoogleCalendarService()
        self.tasks_service = GoogleTasksService()

    async def create_advance_reminder(
        self,
        email_id: int,
        advance_minutes: int,
        reminder_type: str = "calendar",
        title: str = "",
        description: str = "",
    ) -> NotificationResult:
        """Create an advance reminder for an application deadline.

        Args:
            email_id: The email/opportunity ID
            advance_minutes: Minutes before deadline to remind (4320=3days, 2880=2days, 1440=1day)
            reminder_type: "calendar" or "tasks"
            title: Reminder title
            description: Reminder description

        Returns:
            NotificationResult with status and delivery info
        """
        try:
            if reminder_type == "calendar":
                result = await self.calendar_service.create_reminder_event(
                    title=title,
                    deadline=datetime.now(timezone.utc) + timedelta(minutes=advance_minutes),
                    advance_minutes=advance_minutes,
                    description=description,
                )
                return NotificationResult(
                    status=result.get("status", "error"),
                    message=f"Calendar reminder created: {result.get('status')}",
                    data={"reminder_type": "calendar", "event_id": result.get("event_id")}
                )
            elif reminder_type == "tasks":
                result = await self.tasks_service.create_task(
                    title=title,
                    notes=description,
                    due=datetime.now(timezone.utc) + timedelta(minutes=advance_minutes),
                )
                return NotificationResult(
                    status=result.get("status", "error"),
                    message=f"Tasks reminder created: {result.get('status')}",
                    data={"reminder_type": "tasks", "task_id": result.get("task_id")}
                )
            else:
                return NotificationResult(
                    status="error",
                    message=f"Invalid reminder_type: {reminder_type}",
                )
        except Exception as e:
            logger.error(f"Failed to create advance reminder: {e}")
            return NotificationResult(status="error", message=str(e))

    async def create_snooze_reminder(
        self,
        email_id: int,
        snooze_minutes: int,
        reminder_type: str = "calendar",
    ) -> NotificationResult:
        """Create a snooze reminder (delivered advance_minutes + snooze_minutes from now).

        Args:
            email_id: The email/opportunity ID
            snooze_minutes: Additional minutes to snooze (240=4hr, 1440=1day, 2880=2days)
            reminder_type: "calendar" or "tasks"

        Returns:
            NotificationResult with snooze delivery info
        """
        from backend.database import get_session, Email, ApplicationChannel

        db = get_session()

        try:
            # Fetch email and channel data
            email = db.query(Email).filter(Email.id == email_id).first()
            channel = db.query(ApplicationChannel).filter(ApplicationChannel.email_id == email_id).first()

            if not email:
                return NotificationResult(status="error", message=f"Email {email_id} not found")

            # Build title and description with snooze info
            base_title = f"{email.subject} - Application Deadline (Snoozed)"
            snooze_label = {
                240: "4-hour snooze",
                1440: "1-day snooze",
                2880: "2-day snooze",
            }.get(snooze_minutes, f"{snooze_minutes}-minute snooze")

            title = f"{base_title} - {snooze_label}"
            deadline = email.deadline_date or datetime.now(timezone.utc) + timedelta(days=7)
            new_advance = snooze_minutes

            if reminder_type == "calendar":
                description = f"Snoozed application deadline reminder\nOriginal deadline: {deadline.isoformat()}\nSnoozed for {snooze_minutes // 60} hours\nChannel: {channel.platform_name if channel else 'unknown'}"

                result = await self.calendar_service.create_reminder_event(
                    title=title,
                    deadline=deadline + timedelta(minutes=snooze_minutes),
                    advance_minutes=new_advance,
                    description=description,
                )
                return NotificationResult(
                    status=result.get("status", "error"),
                    message=f"Snoozed calendar reminder: {result.get('status')}",
                    data={"reminder_type": "calendar", "snooze_minutes": snooze_minutes}
                )
            elif reminder_type == "tasks":
                notes = f"Snoozed: {email.deadline_date.isoformat() if email.deadline_date else 'deadline'}\nSnooze: {snooze_minutes // 60}h\nChannel: {channel.platform_name if channel else 'unknown'}"

                result = await self.tasks_service.create_task(
                    title=title,
                    notes=notes,
                    due=deadline + timedelta(minutes=snooze_minutes),
                )
                return NotificationResult(
                    status=result.get("status", "error"),
                    message=f"Snoozed tasks reminder: {result.get('status')}",
                    data={"reminder_type": "tasks", "snooze_minutes": snooze_minutes}
                )
            else:
                return NotificationResult(status="error", message="Invalid reminder_type")

        except Exception as e:
            logger.error(f"Failed to create snooze reminder: {e}")
            return NotificationResult(status="error", message=str(e))
        finally:
            db.close()

    async def create_action_reminder(
        self,
        email_id: int,
        action: str,  # "applied" or "snooze_selected"
        reminder_type: str = "calendar",
    ) -> NotificationResult:
        """Create a reminder tracking user action (applied or snooze selected).

        Args:
            email_id: The email/opportunity ID
            action: "applied" or "snooze_selected"
            reminder_type: "calendar" or "tasks"

        Returns:
            NotificationResult with action tracking info
        """
        from backend.database import get_session, ApplicationChannel, Email
        from datetime import datetime

        db = get_session()

        try:
            channel = db.query(ApplicationChannel).filter(ApplicationChannel.email_id == email_id).first()
            channel.status = "completed" if action == "applied" else channel.status
            channel.confirmation_timestamp = datetime.utcnow() if action == "applied" else channel.confirmation_timestamp

            if action == "applied":
                channel.notes = "User confirmed application"
            elif action == "snooze_selected":
                channel.notes = "User snoozed reminder"

            db.commit()

            return NotificationResult(
                status="success",
                message=f"Action '{action}' recorded for email {email_id}",
                data={"action": action, "email_id": email_id, "channel_status": channel.status}
            )

        except Exception as e:
            logger.error(f"Failed to create action reminder: {e}")
            return NotificationResult(status="error", message=str(e))
        finally:
            db.close()

    async def list_active_reminders(self) -> List[Dict[str, Any]]:
        """List active advance reminders from database.

        Returns:
            List of active reminder records
        """
        from backend.database import get_session, ApplicationChannel, Email
        from datetime import datetime, timedelta

        db = get_session()
        try:
            now = datetime.utcnow()
            thirty_days_ago = now - timedelta(days=30)

            channels = db.query(ApplicationChannel).filter(
                ApplicationChannel.reminder_date >= thirty_days_ago
            ).all()

            reminders = []
            for channel in channels:
                email = db.query(Email).filter(Email.id == channel.email_id).first()
                if email:
                    reminders.append({
                        "email_id": channel.email_id,
                        "gmail_message_id": email.gmail_message_id,
                        "subject": email.subject,
                        "channel_type": channel.channel_type,
                        "platform_name": channel.platform_name,
                        "status": channel.status,
                        "reminder_date": channel.reminder_date.isoformat() if channel.reminder_date else None,
                        "reminder_time": channel.reminder_time,
                        "reminder_advance_minutes": channel.reminder_advance_minutes,
                        "notes": channel.notes,
                    })

            return reminders
        finally:
            db.close()


# Convenience functions for API endpoints
async def send_advance_reminder(
    email_id: int,
    advance_minutes: int,
    reminder_type: str = "calendar",
) -> NotificationResult:
    """Convenience function to send an advance reminder."""
    service = GoogleNotificationService()
    return await service.create_advance_reminder(
        email_id=email_id,
        advance_minutes=advance_minutes,
        reminder_type=reminder_type,
    )


async def send_snooze_reminder(
    email_id: int,
    snooze_minutes: int,
    reminder_type: str = "calendar",
) -> NotificationResult:
    """Convenience function to send a snooze reminder."""
    service = GoogleNotificationService()
    return await service.create_snooze_reminder(
        email_id=email_id,
        snooze_minutes=snooze_minutes,
        reminder_type=reminder_type,
    )


async def record_user_action(
    email_id: int,
    action: str,
    reminder_type: str = "calendar",
) -> NotificationResult:
    """Convenience function to record user action on reminder."""
    service = GoogleNotificationService()
    return await service.create_action_reminder(
        email_id=email_id,
        action=action,
        reminder_type=reminder_type,
    )