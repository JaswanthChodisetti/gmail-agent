"""APScheduler configuration for Gmail Agent background tasks."""

import aioschedule
import asyncio
from sqlalchemy.orm import Session

from .database import get_session, Email, FailedEmail


async def poll_gmail_service():
    """Poll Gmail for new emails - scheduled task."""
    async with asyncio.to_thread():
        # In production, this would use the Gmail service to fetch new emails
        # For now, just a placeholder
        pass


async def send_daily_digest():
    """Send daily placement digest - scheduled task."""
    async with asyncio.to_thread():
        # In production, this would generate and send the daily digest
        # For now, just a placeholder
        pass


async def process_email_notifications():
    """Process email notifications - scheduled task."""
    async with asyncio.to_thread():
        # In production, this would process and send notifications
        # For now, just a placeholder
        pass


async def start_scheduler():
    """Start the APScheduler background scheduler."""

    # Schedule Gmail polling every SCHEDULER_POLL_INTERVAL_SECONDS
    interval = int(__import__("os").getenv(
        "SCHEDULER_POLL_INTERVAL_SECONDS", "60"
    ))

    aioschedule.every(interval).seconds.do(
        lambda: asyncio.create_task(poll_gmail_service())
    )

    # Schedule daily digest at configured time
    digest_hour = int(__import__("os").getenv("DIGEST_SCHEDULE_HOUR", "9"))
    digest_minute = int(__import__("os").getenv("DIGEST_SCHEDULE_MINUTE", "0"))

    aioschedule.every().day.at(f"{digest_hour:02d}:{digest_minute:02d}").do(
        lambda: asyncio.create_task(send_daily_digest())
    )

    # Schedule email notification processing
    aioschedule.every().minutes.do(
        lambda: asyncio.create_task(process_email_notifications())
    )

    async def run_pending():
        """Run pending scheduled tasks."""
        while True:
            await aioschedule.run_pending()
            await asyncio.sleep(1)

    # Start scheduler in background
    asyncio.create_task(run_pending())


def start_scheduler_sync():
    """Synchronous wrapper to start scheduler from sync code."""
    import asyncio

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(start_scheduler())
    loop.run_forever()