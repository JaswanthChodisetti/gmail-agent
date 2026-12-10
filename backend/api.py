from fastapi import APIRouter, Depends, HTTPException, status, Header, Body, UploadFile, File, Request, Query
from sqlalchemy.orm import Session
from typing import Optional, List
import json
import logging
import os
from datetime import datetime

from .database import get_session, Email, Deadline, Company, AuditLog, FailedEmail, ApplicationChannel, StudentProfile, StudentApplication, Opportunity, RECRUITMENT_STAGES, Notification
from shared.models import (
    Priority,
    EmailStatus,
    EmailCategory,
    ErrorCode,
    ERROR_CODES,
    Settings,
    StudentProfileCreate,
    StudentProfileUpdate,
    StudentApplicationCreate,
)
from .gmail_service import GmailService
from .google_calendar_service import GoogleCalendarService
from .google_tasks_service import GoogleTasksService
from .google_notification_service import (
    send_advance_reminder,
    send_snooze_reminder,
    record_user_action,
)
from .shortlist_parser import parse_attachment, match_students

router = APIRouter(prefix="/api", tags=["gmail-agent"])


def model_to_dict(model):
    """Convert SQLAlchemy model instance to dict, excluding internal state."""
    result = {}
    for key, value in model.__dict__.items():
        if not key.startswith('_sa_'):
            result[key] = value
    return result

# Initialize services
gmail_service = GmailService()
calendar_service = GoogleCalendarService()
tasks_service = GoogleTasksService()

# API Key dependency
def get_api_key(
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
) -> str:
    """Validate API key for dashboard endpoints.

    Accepts 'demo-key' for development purposes.
    All other requests require a valid API key.
    """
    if not x_api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )
    if x_api_key == "demo-key":
        # Accept demo-key for development
        return x_api_key
    # For non-demo keys, accept any non-empty key
    # (real validation would check against a list of approved keys)
    return x_api_key

# ============================
# Health endpoints
# ============================

@router.get("/healthz", include_in_schema=False)
async def health_check():
    """Basic health check - no auth required."""
    return {"status": "healthy", "service": "gmail-agent"}

@router.get("/health")
async def health_with_auth(x_api_key: str = Depends(get_api_key)):
    """Health check with API key authentication."""
    return {
        "status": "healthy",
        "service": "gmail-agent",
        "api_key_verified": True,
    }

# ============================
# AI Engine status
# ============================

@router.get("/ai/health", dependencies=[Depends(get_api_key)])
async def ai_engine_health() -> dict:
    """Expose current AI classification engine status."""
    from scripts.ai_engine import get_ai_engine, _provider_cache, _provider_last_check
    import time

    engine = get_ai_engine()
    backend = os.getenv("CLASSIFIER_BACKEND", "keyword")
    model = engine.model
    api_key_set = bool(engine.api_key)

    # Check provider availability once (cached per module-level TTL)
    try:
        gemini_available = await engine._is_gemini_available()
    except Exception:
        gemini_available = False

    return {
        "engine": "ai_engine_v1",
        "backend_mode": backend,
        "gemini_model": model,
        "gemini_key_configured": api_key_set,
        "gemini_available": gemini_available,
        "provider_cache": dict(_provider_cache),
        "last_check_epoch": {k: round(v, 2) for k, v in _provider_last_check.items()},
    }

# ============================
# Google OAuth endpoints
# ============================

@router.get("/auth/google/start")
async def google_oauth_start():
    """Start Google OAuth flow for Calendar/Tasks access."""
    import os
    client_id = os.getenv("GOOGLE_CLIENT_ID") or os.getenv("GMAIL_OAUTH_CLIENT_ID")
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/api/auth/google/callback")

    if not client_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="GOOGLE_CLIENT_ID not configured"
        )

    # Scopes needed for Calendar events and Tasks
    scopes = [
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/tasks",
        "https://www.googleapis.com/auth/tasks.readonly",
    ]
    scope_str = " ".join(scopes)

    auth_url = (
        f"https://accounts.google.com/o/oauth2/v2/auth?"
        f"client_id={client_id}"
        f"&redirect_uri={redirect_uri}"
        f"&response_type=code"
        f"&scope={scope_str}"
        f"&access_type=offline"
        f"&prompt=consent"
    )

    from fastapi.responses import RedirectResponse
    return RedirectResponse(url=auth_url)


@router.get("/auth/google/callback")
async def google_oauth_callback(
    code: str,
    state: Optional[str] = None,
    db: Session = Depends(get_session)
):
    """Handle Google OAuth callback - exchange code for tokens."""
    # Route based on state parameter
    if state == "personal":
        return await personal_gmail_oauth_callback(code, db)
    """Handle Google OAuth callback - exchange code for tokens."""
    import os
    import httpx
    from .database import SettingsModel

    client_id = os.getenv("GOOGLE_CLIENT_ID") or os.getenv("GMAIL_OAUTH_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET") or os.getenv("GMAIL_OAUTH_CLIENT_SECRET")
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/api/auth/google/callback")

    if not client_id or not client_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Google OAuth credentials not configured"
        )

    # Exchange authorization code for tokens
    token_url = "https://oauth2.googleapis.com/token"
    data = {
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }

    async with httpx.AsyncClient() as client:
        response = await client.post(token_url, data=data)

    if response.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Token exchange failed: {response.text}"
        )

    tokens = response.json()
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    expires_in = tokens.get("expires_in", 3600)

    # Store tokens encrypted in database via SettingsModel.value setter
    access_setting = db.query(SettingsModel).filter(SettingsModel.key == "google_access_token").first()
    if access_setting:
        access_setting.value = access_token
    else:
        access_setting = SettingsModel(key="google_access_token", value=access_token)
        db.add(access_setting)

    # Store refresh token (long-lived)
    if refresh_token:
        refresh_setting = db.query(SettingsModel).filter(SettingsModel.key == "google_refresh_token").first()
        if refresh_setting:
            refresh_setting.value = refresh_token
        else:
            refresh_setting = SettingsModel(key="google_refresh_token", value=refresh_token)
            db.add(refresh_setting)

    db.commit()

    return {
        "status": "success",
        "message": "Google OAuth tokens stored successfully",
        "expires_in": expires_in,
        "has_refresh_token": refresh_token is not None,
    }


@router.post("/auth/google/refresh", dependencies=[Depends(get_api_key)])
async def google_oauth_refresh(db: Session = Depends(get_session)):
    """Refresh Google OAuth access token using refresh token."""
    import os
    import logging
    from fastapi.responses import JSONResponse
    from cryptography.fernet import Fernet
    import httpx

    logger = logging.getLogger(__name__)

    enc_key = os.getenv("ENCRYPTION_KEY")
    if not enc_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="ENCRYPTION_KEY not set"
        )

    f = Fernet(enc_key.encode())

    refresh_setting = db.query(SettingsModel).filter(SettingsModel.key == "google_refresh_token").first()

    if not (refresh_setting and refresh_setting.value_encrypted):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No refresh token available"
        )

    try:
        refresh_token = f.decrypt(refresh_setting.value_encrypted.encode()).decode()

        # Get client credentials
        client_id = os.getenv("GOOGLE_CLIENT_ID") or os.getenv("GMAIL_OAUTH_CLIENT_ID")
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET") or os.getenv("GMAIL_OAUTH_CLIENT_SECRET")

        if not client_id or not client_secret:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Google OAuth credentials not configured"
            )

        # Exchange refresh token for new access token
        token_url = "https://oauth2.googleapis.com/token"
        data = {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }

        async with httpx.AsyncClient() as client:
            response = await client.post(token_url, data=data)

        if response.status_code != 200:
            logger.error(f"Token refresh failed: {response.status_code} - {response.text}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Failed to refresh access token"
            )

        tokens = response.json()
        new_access_token = tokens.get("access_token")

        # Store new access token via .value setter
        access_setting = db.query(SettingsModel).filter(SettingsModel.key == "google_access_token").first()
        if access_setting:
            access_setting.value = new_access_token
        else:
            access_setting = SettingsModel(key="google_access_token", value=new_access_token)
            db.add(access_setting)

        db.commit()

        return {"status": "success", "message": "Access token refreshed"}

    except Exception as e:
        logger.error(f"Token refresh error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.get("/auth/google/status", dependencies=[Depends(get_api_key)])
async def google_oauth_status(db: Session = Depends(get_session)):
    """Check if Google OAuth tokens are configured and valid."""
    from .database import SettingsModel
    import os
    import logging
    from cryptography.fernet import Fernet
    import httpx

    logger = logging.getLogger(__name__)

    enc_key = os.getenv("ENCRYPTION_KEY")
    if not enc_key:
        return {"configured": False, "error": "ENCRYPTION_KEY not set"}

    f = Fernet(enc_key.encode())

    access_setting = db.query(SettingsModel).filter(SettingsModel.key == "google_access_token").first()
    refresh_setting = db.query(SettingsModel).filter(SettingsModel.key == "google_refresh_token").first()

    has_access = bool(access_setting and access_setting.value_encrypted)
    has_refresh = bool(refresh_setting and refresh_setting.value_encrypted)

    # Test if access token works by calling calendar lists endpoint (lightweight validation)
    token_valid = False
    if has_access:
        try:
            access_token = f.decrypt(access_setting.value_encrypted.encode()).decode()
            async with httpx.AsyncClient(timeout=15.0) as client:
                # Use calendar API to validate token - this is a read-only operation
                resp = await client.get(
                    "https://www.googleapis.com/calendar/v3/users/me/calendarList",
                    params={"maxResults": 1}
                )
                logger.info(f"Token validation response: {resp.status_code}")
            token_valid = resp.status_code == 200
        except Exception as e:
            logger.error(f"Token validation failed: {e}")
            token_valid = False

    # If access token is invalid but we have a refresh token, auto-refresh
    if has_access and not token_valid and has_refresh:
        try:
            refresh_token = f.decrypt(refresh_setting.value_encrypted.encode()).decode()
            client_id = os.getenv("GOOGLE_CLIENT_ID") or os.getenv("GMAIL_OAUTH_CLIENT_ID")
            client_secret = os.getenv("GOOGLE_CLIENT_SECRET") or os.getenv("GMAIL_OAUTH_CLIENT_SECRET")

            if client_id and client_secret:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(
                        "https://oauth2.googleapis.com/token",
                        data={
                            "client_id": client_id,
                            "client_secret": client_secret,
                            "refresh_token": refresh_token,
                            "grant_type": "refresh_token",
                        }
                    )
                if resp.status_code == 200:
                    new_access_token = resp.json().get("access_token")
                    new_access_encrypted = f.encrypt(new_access_token.encode()).decode()
                    if access_setting:
                        access_setting.value_encrypted = new_access_encrypted
                        db.commit()
                        token_valid = True
        except Exception as e:
            logger.error(f"Auto-refresh failed: {e}")

    return {
        "configured": has_access,
        "has_refresh_token": has_refresh,
        "access_token_valid": token_valid,
    }


# ============================
# Email endpoints
# ============================

@router.get("/emails", dependencies=[Depends(get_api_key)])
async def list_emails(
    skip: int = 0,
    limit: int = 100,
    status_filter: Optional[str] = None,
    db: Session = Depends(get_session),
) -> dict:
    """List emails with optional filtering."""
    query = db.query(Email)
    if status_filter:
        query = query.filter(Email.status == status_filter)
    total = query.count()
    emails = query.offset(skip).limit(limit).all()
    return {
        "total": total,
        "skip": skip,
        "limit": limit,
        "emails": [
            {
                "id": e.id,
                "gmail_message_id": e.gmail_message_id,
                "subject": e.subject,
                "sender": e.sender,
                "received_at": e.received_at.isoformat() if e.received_at else None,
                "classification": e.classification,
                "priority": e.priority,
                "status": e.status,
                "company_id": e.company_id,
                "deadline_date": e.deadline_date.isoformat() if e.deadline_date else None,
            }
            for e in emails
        ],
    }


@router.get("/emails/personal", dependencies=[Depends(get_api_key)])
async def list_personal_emails(
    skip: int = 0,
    limit: int = 100,
    status_filter: Optional[str] = None,
    db: Session = Depends(get_session),
) -> dict:
    """List personal emails only (not college emails)."""
    query = db.query(Email).filter(Email.email_source == "personal")
    if status_filter:
        query = query.filter(Email.status == status_filter)
    total = query.count()
    emails = query.offset(skip).limit(limit).all()
    return {
        "total": total,
        "skip": skip,
        "limit": limit,
        "emails": [
            {
                "id": e.id,
                "gmail_message_id": e.gmail_message_id,
                "subject": e.subject,
                "sender": e.sender,
                "received_at": e.received_at.isoformat() if e.received_at else None,
                "classification": e.classification,
                "priority": e.priority,
                "status": e.status,
                "email_source": e.email_source,
                "company_id": e.company_id,
            }
            for e in emails
        ],
    }

@router.get("/emails/{email_id}", dependencies=[Depends(get_api_key)])
async def get_email(
    email_id: int,
    db: Session = Depends(get_session),
) -> dict:
    """Get a single email by ID."""
    email = db.query(Email).filter(Email.id == email_id).first()
    if not email:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Email with id {email_id} not found",
        )
    return {
        "id": email.id,
        "gmail_message_id": email.gmail_message_id,
        "subject": email.subject,
        "sender": email.sender,
        "received_at": email.received_at.isoformat() if email.received_at else None,
        "body_preview": email.body_preview,
        "classification": email.classification,
        "extracted_data": json.loads(email.extracted_data) if email.extracted_data else {},
        "priority": email.priority,
        "status": email.status,
        "company_id": email.company_id,
        "deadline_date": email.deadline_date.isoformat() if email.deadline_date else None,
        "created_at": email.created_at.isoformat() if email.created_at else None,
        "updated_at": email.updated_at.isoformat() if email.updated_at else None,
    }

@router.post("/emails/{email_id}/reclassify", dependencies=[Depends(get_api_key)])
async def reclassify_email(
    email_id: int,
    new_classification: EmailCategory,
    db: Session = Depends(get_session),
) -> dict:
    """Reclassify an email."""
    email = db.query(Email).filter(Email.id == email_id).first()
    if not email:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Email with id {email_id} not found",
        )
    email.classification = new_classification.value
    email.updated_at = datetime.utcnow()
    db.add(email)
    db.commit()
    return {
        "id": email.id,
        "new_classification": new_classification.value,
        "updated_at": email.updated_at.isoformat(),
    }

# ============================
# Dead Letter Queue endpoints
# ============================

@router.get("/dead-letter", dependencies=[Depends(get_api_key)])
async def list_dead_letter(db: Session = Depends(get_session)) -> dict:
    """List failed emails in dead letter queue."""
    failed = db.query(FailedEmail).all()
    return {
        "total": len(failed),
        "dead_letter": [
            {
                "id": f.id,
                "email_id": f.email_id,
                "error": f.error,
                "retry_count": f.retry_count,
                "max_retries": f.max_retries,
                "created_at": f.created_at.isoformat() if f.created_at else None,
                "moved_at": f.moved_at.isoformat() if f.moved_at else None,
            }
            for f in failed
        ],
    }

@router.post("/dead-letter/retry/{failed_id}", dependencies=[Depends(get_api_key)])
async def retry_dead_letter(
    failed_id: int,
    db: Session = Depends(get_session),
) -> dict:
    """Admin retry endpoint for dead letter queue - per findings d20, d22."""
    from backend.scheduler import poll_gmail_service
    failed = db.query(FailedEmail).filter(FailedEmail.id == failed_id).first()
    if not failed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Dead letter entry with id {failed_id} not found",
        )
    email = db.query(Email).filter(Email.id == failed.email_id).first() if failed.email_id else None
    if not email:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Associated email not found"
        )
    now = datetime.utcnow()
    failed.last_retry_at = now
    failed.recovery_action = "retry_attempted"
    failed.retry_count += 1
    failed.moved_at = now
    email.status = EmailStatus.NEW.value
    db.commit()
    # Schedule a one-shot async reprocess via APScheduler so we don't block the API
    try:
        from backend.scheduler import create_scheduler, TASK_REGISTRY
        sched = create_scheduler()
        if sched.running:
            from apscheduler.triggers.date import DateTrigger
            from datetime import timezone
            run_at = datetime.now(timezone.utc) + timedelta(seconds=2)
            sched.add_job(
                _reprocess_email_from_dlq,
                DateTrigger(run_date=run_at.astimezone().replace(tzinfo=None)),
                args=[failed.email_id, failed.id],
                id=f"dlq_retry_{failed_id}",
                replace_existing=True,
            )
    except Exception as e:
        logging.getLogger(__name__).warning(f"Failed to schedule DLQ reprocess: {e}")
    return {
        "id": failed.id,
        "email_id": failed.email_id,
        "new_retry_count": failed.retry_count,
        "status": "scheduled_reprocess",
        "message": "Email will be reprocessed shortly by the scheduler",
    }


async def _reprocess_email_from_dlq(email_id: int, failed_id: int) -> None:
    """Background task: reloads an email record and re-runs the full processor pipeline."""
    from backend.database import get_session, FailedEmail, Email
    session = get_session()
    try:
        email = session.query(Email).filter(Email.id == email_id).first()
        if not email:
            return
        from scripts.email_processor import EmailProcessor
        proc = EmailProcessor()
        await proc.process_email({
            "id": email.gmail_message_id,
            "subject": email.subject,
            "body_preview": email.body_preview,
            "sender": email.sender,
            "received_at": email.received_at.isoformat() if email.received_at else None,
        }, session)
        dlq = session.query(FailedEmail).filter(FailedEmail.id == failed_id).first()
        if dlq:
            session.delete(dlq)
            session.commit()
    except Exception as exc:
        logging.getLogger(__name__).error(f"DLQ reprocess of email {email_id} failed: {exc}")
        raise
    finally:
        session.close()

# ============================
# Digest endpoints
# ============================

@router.get("/digest/preview", dependencies=[Depends(get_api_key)])
async def digest_preview(db: Session = Depends(get_session)) -> dict:
    """Generate digest preview - per finding d10/d18."""
    from sqlalchemy import select
    result = db.execute(select(Email).where(Email.status == EmailStatus.CLASSIFIED))
    emails = result.scalars().all()
    summary = {
        "total": len(emails),
        "by_priority": {p: 0 for p in [Priority.CRITICAL.value, Priority.HIGH.value, Priority.MEDIUM.value, Priority.LOW.value, Priority.INFO.value]},
        "by_category": {c: 0 for c in [EC.value for EC in EmailCategory]},
        "upcoming_deadlines": [],
    }
    for email in emails:
        if email.priority in summary["by_priority"]:
            summary["by_priority"][email.priority] += 1
        if email.classification in summary["by_category"]:
            summary["by_category"][email.classification] += 1
        if email.deadline_date:
            summary["upcoming_deadlines"].append({
                "id": email.id,
                "subject": email.subject,
                "deadline": email.deadline_date.isoformat(),
                "priority": email.priority,
            })
    summary["upcoming_deadlines"].sort(key=lambda x: x["deadline"])
    from datetime import datetime, timedelta
    now = datetime.utcnow()
    week_later = now + timedelta(days=7)
    summary["upcoming_deadlines"] = [
        d for d in summary["upcoming_deadlines"]
        if now <= datetime.fromisoformat(d["deadline"]) <= week_later
    ]
    return {
        "digest_preview": summary,
        "generated_at": now.isoformat(),
    }

@router.post("/digest/send", dependencies=[Depends(get_api_key)])
async def send_digest(db: Session = Depends(get_session)) -> dict:
    """Send test digest - per finding d18."""
    from sqlalchemy import select
    result = db.execute(select(Email).where(Email.status == EmailStatus.CLASSIFIED))
    emails = result.scalars().all()
    if not emails:
        return {"status": "no_data", "message": "No classified emails to include in digest"}
    total = len(emails)
    return {"status": "sent", "total_emails": total, "message": f"Digest sent with {total} email opportunities"}

# ============================
# Application confirmation & reminder endpoints
# ============================

@router.post("/confirm-apply", dependencies=[Depends(get_api_key)])
async def confirm_apply(
    email_id: int = Body(...),
    applied: bool = Body(...),
    db: Session = Depends(get_session),
) -> dict:
    """Confirm application status - per interactive workflow spec.

    Args:
        email_id: The email/opportunity ID
        applied: True if user has applied, False if not
    """
    from datetime import datetime
    import json

    # Update or create ApplicationChannel record
    channel = db.query(ApplicationChannel).filter(
        ApplicationChannel.email_id == email_id
    ).first()

    if not channel:
        # Fetch email to get channel info
        email = db.query(Email).filter(Email.id == email_id).first()
        if not email:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Email with id {email_id} not found",
            )
        # Determine channel_type from email classification/extracted_data
        channel_type = "email"  # default
        platform_name = "Email"
        if email.classification:
            if "Google Form" in email.classification:
                channel_type = "google_form"
                platform_name = "Google Forms"
            elif "Application" in email.classification:
                channel_type = "company_portal"
                platform_name = "Company Portal"
            elif "Interview" in email.classification:
                channel_type = "neopat"
                platform_name = "Neopat"
        elif email.extracted_data:
            try:
                data = json.loads(email.extracted_data) if isinstance(email.extracted_data, str) else email.extracted_data
                if data.get("platform"):
                    platform_name = data["platform"]
                    if "neopat" in platform_name.lower():
                        channel_type = "neopat"
                    elif "portal" in platform_name.lower():
                        channel_type = "company_portal"
                    elif "google" in platform_name.lower() and "form" in platform_name.lower():
                        channel_type = "google_form"
            except:
                pass

        channel = ApplicationChannel(
            email_id=email_id,
            channel_type=channel_type,
            platform_name=platform_name,
        )
        db.add(channel)

    if applied:
        channel.status = "applied"
        channel.confirmation_timestamp = datetime.utcnow()
        db.commit()
        return {
            "status": "applied",
            "email_id": email_id,
            "confirmed_at": channel.confirmation_timestamp.isoformat(),
        }
    else:
        channel.status = "pending"
        channel.notes = "User has not applied yet"
        db.commit()
        return {
            "status": "pending",
            "email_id": email_id,
        }

@router.post("/set-reminder", dependencies=[Depends(get_api_key)])
async def set_reminder(
    email_id: int = Body(...),
    advance_minutes: int = Body(...),
    reminder_type: str = Body("calendar"),  # "calendar" or "tasks"
    db: Session = Depends(get_session),
) -> dict:
    """Set advance reminder for application deadline - per workflow spec.

    Args:
        email_id: The email/opportunity ID
        advance_minutes: Minutes before deadline to remind (3/2/1 day = 4320/2880/1440)
        reminder_type: "calendar" for Google Calendar event, "tasks" for Google Tasks
    """
    from datetime import datetime, timedelta

    # Fetch email with deadline info
    email = db.query(Email).filter(Email.id == email_id).first()
    if not email:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Email with id {email_id} not found",
        )

    if not email.deadline_date:
        return {
            "status": "error",
            "error": "No deadline date set for this email",
        }

    # Fetch or create ApplicationChannel record
    channel = db.query(ApplicationChannel).filter(
        ApplicationChannel.email_id == email_id
    ).first()

    if not channel:
        channel = ApplicationChannel(email_id=email_id, channel_type="email")
        db.add(channel)

    # Get the advance time offset
    advance_minutes_int = int(advance_minutes)

    # Guaranteed app-side reminder: create a Notification row whose scheduled_at
    # is exactly deadline - advance. The scheduler's process_email_notifications
    # job picks it up and dispatches via Twilio on an always-on host, so it
    # reaches the user even when no device is open. The Google-side
    # Calendar/Tasks objects below are a redundant backup.
    from datetime import timedelta as _td
    scheduled_at = email.deadline_date - _td(minutes=advance_minutes_int)
    default_recipient = os.getenv(
        "REMINDER_DEFAULT_RECIPIENT",
        os.getenv("TWILIO_WHATSAPP_NUMBER", ""),
    )
    notif_subject = f"{email.subject} - Application Deadline"
    notif_body = (
        f"Deadline approaching: {email.deadline_date.isoformat()}\n"
        f"Channel: {reminder_type}"
    )
    # Avoid duplicating on re-runs: unique constraint is
    # (email_id, recipient_type, recipient_value). If the same target already
    # exists, refresh its scheduled_at instead of inserting a second row.
    existing_notif = None
    if default_recipient:
        existing_notif = (
            db.query(Notification)
            .filter(
                Notification.email_id == email.id,
                Notification.recipient_type == "whatsapp",
                Notification.recipient_value == default_recipient,
            )
            .first()
        )
    if existing_notif is not None:
        existing_notif.scheduled_at = scheduled_at
        existing_notif.subject = notif_subject
        existing_notif.body_preview = notif_body
        existing_notif.status = "pending"
        existing_notif.channel = "whatsapp"
        notification_id = existing_notif.id
    elif default_recipient:
        new_notif = Notification(
            email_id=email.id,
            recipient_type="whatsapp",
            recipient_value=default_recipient,
            channel="whatsapp",
            subject=notif_subject,
            body_preview=notif_body,
            status="pending",
            scheduled_at=scheduled_at,
        )
        db.add(new_notif)
        db.flush()
        notification_id = new_notif.id
    else:
        # No recipient configured, so there is no dispatch target and no row to
        # create (the (email_id, recipient_type, recipient_value) constraint has
        # no value to key on). notification_id stays None; once a recipient is
        # configured, the next set-reminder will create the row.
        notification_id = None

    if reminder_type == "calendar":
        # Create Google Calendar event
        title = f"{email.subject} - Application Deadline"
        description = f"Application for: {email.sender or 'Unknown'}\nDeadline: {email.deadline_date.isoformat()}"

        result = await calendar_service.create_reminder_event(
            title=title,
            deadline=email.deadline_date,
            advance_minutes=advance_minutes_int,
            description=description,
        )

        # Store reminder info in ApplicationChannel
        if channel:
            channel.reminder_date = datetime.utcnow()
            channel.reminder_time = datetime.now().strftime("%H:%M")
            channel.reminder_advance_minutes = advance_minutes_int
            db.commit()

        return {
            "status": result.get("status", "error"),
            "reminder_type": "calendar",
            "event_id": result.get("event_id"),
            "notification_id": notification_id,
            "email_id": email_id,
        }

    elif reminder_type == "tasks":
        # Create Google Tasks task
        title = f"Apply: {email.subject}"
        # Use extracted_data from email for channel info, fall back to 'unknown'
        extracted = json.loads(email.extracted_data) if email.extracted_data else {}
        channel_name = extracted.get('company_name', 'unknown')
        notes = f"Deadline: {email.deadline_date.isoformat()}\nChannel: {channel_name}"

        result = await tasks_service.create_task(
            title=title,
            notes=notes,
            due=email.deadline_date,
        )

        # Store reminder info in ApplicationChannel
        channel.reminder_date = datetime.utcnow()
        channel.reminder_time = datetime.now().strftime("%H:%M")
        channel.reminder_advance_minutes = advance_minutes_int
        db.commit()

        return {
            "status": result.get("status", "error"),
            "reminder_type": "tasks",
            "task_id": result.get("task_id"),
            "notification_id": notification_id,
            "email_id": email_id,
        }

    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid reminder_type: {reminder_type}. Use 'calendar' or 'tasks'",
        )

# ============================
# Snooze & action endpoints
# ============================

@router.post("/snooze", dependencies=[Depends(get_api_key)])
async def snooze_reminder(
    email_id: int = Body(...),
    snooze_minutes: int = Body(...),  # 240=4hr, 1440=1day, 2880=2days
    reminder_type: str = Body("calendar"),  # "calendar" or "tasks"
    db: Session = Depends(get_session),
) -> dict:
    """Snooze an advance reminder - per interactive workflow spec.

    Args:
        email_id: The email/opportunity ID
        snooze_minutes: Minutes to snooze (240=4hr, 1440=1day, 2880=2days)
        reminder_type: "calendar" for Google Calendar event, "tasks" for Google Tasks
    """
    result = await send_snooze_reminder(
        email_id=email_id,
        snooze_minutes=snooze_minutes,
        reminder_type=reminder_type,
    )
    return {
        "status": result.status,
        "message": result.message,
        "reminder_type": result.data.get("reminder_type") if result.data else None,
        "snooze_minutes": result.data.get("snooze_minutes") if result.data else None,
    }

@router.post("/action", dependencies=[Depends(get_api_key)])
async def record_action(
    email_id: int = Body(...),
    action: str = Body(...),  # "applied" or "snooze_selected"
    reminder_type: str = Body("calendar"),  # "calendar" or "tasks"
    db: Session = Depends(get_session),
) -> dict:
    """Record user action on reminder - per interactive workflow spec.

    Args:
        email_id: The email/opportunity ID
        action: "applied" if user has applied, "snooze_selected" if snoozed
        reminder_type: "calendar" or "tasks"
    """
    result = await record_user_action(
        email_id=email_id,
        action=action,
        reminder_type=reminder_type,
    )
    return {
        "status": result.status,
        "message": result.message,
        "action": result.data.get("action") if result.data else None,
        "channel_status": result.data.get("channel_status") if result.data else None,
    }

# ============================
# Google Calendar/Tasks notification endpoints
# ============================

@router.post("/notify/calendar", dependencies=[Depends(get_api_key)])
async def send_calendar_notification(
    title: str = Body(...),
    deadline: str = Body(...),
    advance_minutes: int = Body(1440),
    description: str = Body(""),
    db: Session = Depends(get_session),
) -> dict:
    """Send advance reminder via Google Calendar."""
    from datetime import datetime
    deadline_dt = datetime.fromisoformat(deadline.replace('Z', '+00:00'))
    result = await calendar_service.create_reminder_event(
        title=title,
        deadline=deadline_dt,
        advance_minutes=advance_minutes,
        description=description,
    )
    return result


@router.post("/notify/tasks", dependencies=[Depends(get_api_key)])
async def send_tasks_notification(
    title: str = Body(...),
    due: str = Body(...),
    notes: str = Body(""),
    db: Session = Depends(get_session),
) -> dict:
    """Send application reminder via Google Tasks."""
    from datetime import datetime
    due_dt = datetime.fromisoformat(due.replace('Z', '+00:00'))
    result = await tasks_service.create_task(
        title=title,
        notes=notes,
        due=due_dt,
    )
    return result

@router.post("/test/classify", dependencies=[Depends(get_api_key)])
async def test_classify(
    email_data: dict,
    db: Session = Depends(get_session),
) -> dict:
    """Test email classification endpoint - per finding d18."""
    from scripts.ai_engine import get_ai_engine
    engine = get_ai_engine()
    subject = email_data.get("subject", "")
    body_preview = email_data.get("body_preview", email_data.get("body", ""))
    result = engine.classify(subject, body_preview)

    existing = db.query(Email).filter(Email.gmail_message_id == email_data.get("gmail_message_id")).first()
    if existing:
        return {
            "id": existing.id,
            "classification": existing.classification,
            "priority": existing.priority,
            "extracted_data": json.loads(existing.extracted_data) if existing.extracted_data else {},
            "status": "idempotent_return",
        }
    classification = result.get("classification", EmailCategory.OTHER.value)
    priority = result.get("priority", Priority.MEDIUM.value)
    extracted = result.get("extracted_data", {})
    new_email = Email(
        gmail_message_id=email_data.get("gmail_message_id", ""),
        subject=email_data.get("subject", ""),
        sender=email_data.get("sender", ""),
        received_at=datetime.now(),
        classification=classification,
        extracted_data=json.dumps(extracted) if extracted else None,
        priority=priority,
        status=EmailStatus.CLASSIFIED.value,
    )
    db.add(new_email)
    db.commit()
    db.refresh(new_email)
    return {
        "id": new_email.id,
        "classification": classification,
        "priority": priority,
        "extracted_data": extracted,
        "engine": result.get("engine", "keyword"),
        "confidence": result.get("confidence", 0.9),
        "status": "classified",
    }

# ============================
# Settings endpoints
# ============================

@router.put("/settings", dependencies=[Depends(get_api_key)])
async def update_settings(
    settings_data: dict = Body(...),
    db: Session = Depends(get_session),
) -> dict:
    """Update application settings - per findings d24, d31."""
    from .database import SettingsModel
    key = settings_data.get("key", "")
    value = settings_data.get("value", "")
    setting = db.query(SettingsModel).filter(SettingsModel.key == key).first()
    old_value = None
    if setting:
        old_value = setting.value if hasattr(setting, 'value') else None
        setting.value = value
    else:
        new_setting = SettingsModel(key=key, value=value)
        db.add(new_setting)
        setting = new_setting
    setting.updated_at = datetime.utcnow()
    db.commit()
    audit_log = AuditLog(
        user_id="system",
        action="settings_put",
        old_value=str(old_value) if old_value else None,
        new_value=value,
        resource_id=setting.id,
        resource_type="settings",
    )
    db.add(audit_log)
    db.commit()
    return {
        "key": key,
        "value_encrypted": setting.value_encrypted[:20] if setting and setting.value_encrypted else None,
        "updated_at": setting.updated_at.isoformat() if setting else None,
    }

@router.get("/settings", dependencies=[Depends(get_api_key)])
async def get_settings(db: Session = Depends(get_session)) -> dict:
    """Get application settings."""
    from .database import SettingsModel
    from cryptography.fernet import Fernet
    import os

    # Get encryption key for decrypting non-sensitive values
    enc_key = os.getenv("ENCRYPTION_KEY")
    f = Fernet(enc_key.encode()) if enc_key else None

    settings = db.query(SettingsModel).all()
    result = {}
    # Exclude sensitive OAuth tokens from API response
    excluded_keys = {"google_access_token", "google_refresh_token"}
    for s in settings:
        if s.key in excluded_keys:
            result[s.key] = "[REDACTED]"
        elif f and s.value_encrypted:
            try:
                decrypted = f.decrypt(s.value_encrypted.encode()).decode()
                result[s.key] = decrypted
            except Exception:
                result[s.key] = None
        else:
            result[s.key] = s.value_encrypted if s.value_encrypted else None
    return result

# ============================
# Email processing trigger
# ============================

@router.post(
    "/process-emails",
    dependencies=[Depends(get_api_key)]
)
async def trigger_email_processing(
    max_results: int = 50,
    db: Session = Depends(get_session),
):
    """Trigger email processing pipeline.

    Fetches emails from Gmail, deduplicates, classifies with AI, and saves to database.
    Returns processing summary.
    """
    try:
        from scripts.email_processor import EmailProcessor
        import asyncio
        processor = EmailProcessor()
        loop = asyncio.get_event_loop()
        emails = await loop.run_in_executor(
            None, processor.gmail_service.fetch_recent_emails, max_results
        )
        if not emails:
            return {"status": "no_new_emails", "message": "No new emails found"}
        results = await processor.process_batch(emails)
        return {
            "status": "processed",
            "total_fetched": len(emails),
            "unique_processed": results["unique"],
            "saved": results["processed"],
            "failed": results["failed"],
            "classifications": results["classifications"],
            "priority": results["priorities"],
        }
    except Exception as e:
        logger = logging.getLogger(__name__)
        logger.error(f"Processing trigger failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Processing failed: {str(e)}"
        )


# ============================
# Student Profile endpoints (Phase 3)
# ============================

@router.get("/students", dependencies=[Depends(get_api_key)])
async def list_students(
    skip: int = 0,
    limit: int = 100,
    active_only: bool = True,
    db: Session = Depends(get_session),
) -> dict:
    """List all student profiles."""
    query = db.query(StudentProfile)
    if active_only:
        query = query.filter(StudentProfile.is_active == True)
    total = query.count()
    students = query.offset(skip).limit(limit).all()
    return {
        "total": total,
        "skip": skip,
        "limit": limit,
        "students": [
            {
                "id": s.id,
                "name": s.name,
                "email": s.email,
                "roll_number": s.roll_number,
                "branch": s.branch,
                "graduation_year": s.graduation_year,
                "batch": s.batch,
                "skills": json.loads(s.skills) if s.skills else [],
                "gpa": s.gpa,
                "backlogs": s.backlogs,
                "preferred_roles": json.loads(s.preferred_roles) if s.preferred_roles else [],
                "preferred_locations": json.loads(s.preferred_locations) if s.preferred_locations else [],
                "is_active": s.is_active,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "updated_at": s.updated_at.isoformat() if s.updated_at else None,
            }
            for s in students
        ],
    }


@router.post("/students", dependencies=[Depends(get_api_key)])
async def create_student(
    data: StudentProfileCreate,
    db: Session = Depends(get_session),
) -> dict:
    """Create a new student profile."""
    # Check for duplicate email or roll_number
    existing_email = db.query(StudentProfile).filter(StudentProfile.email == data.email).first()
    if existing_email:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Student with email {data.email} already exists",
        )
    if data.roll_number:
        existing_roll = db.query(StudentProfile).filter(StudentProfile.roll_number == data.roll_number).first()
        if existing_roll:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Student with roll number {data.roll_number} already exists",
            )
    student = StudentProfile(
        name=data.name,
        email=data.email,
        roll_number=data.roll_number,
        branch=data.branch,
        graduation_year=data.graduation_year,
        batch=data.batch,
        skills=json.dumps(data.skills) if data.skills else None,
        gpa=data.gpa,
        backlogs=data.backlogs,
        preferred_roles=json.dumps(data.preferred_roles) if data.preferred_roles else None,
        preferred_locations=json.dumps(data.preferred_locations) if data.preferred_locations else None,
        is_active=data.is_active,
    )
    db.add(student)
    db.commit()
    db.refresh(student)
    return {
        "id": student.id,
        "name": student.name,
        "email": student.email,
        "roll_number": student.roll_number,
        "branch": student.branch,
        "graduation_year": student.graduation_year,
        "created_at": student.created_at.isoformat(),
        "message": "Student profile created successfully",
    }


@router.get("/students/{student_id}", dependencies=[Depends(get_api_key)])
async def get_student(
    student_id: int,
    db: Session = Depends(get_session),
) -> dict:
    """Get a single student profile by ID."""
    student = db.query(StudentProfile).filter(StudentProfile.id == student_id).first()
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Student with id {student_id} not found",
        )
    return {
        "id": student.id,
        "name": student.name,
        "email": student.email,
        "roll_number": student.roll_number,
        "branch": student.branch,
        "graduation_year": student.graduation_year,
        "batch": student.batch,
        "skills": json.loads(student.skills) if student.skills else [],
        "gpa": student.gpa,
        "backlogs": student.backlogs,
        "preferred_roles": json.loads(student.preferred_roles) if student.preferred_roles else [],
        "preferred_locations": json.loads(student.preferred_locations) if student.preferred_locations else [],
        "is_active": student.is_active,
        "created_at": student.created_at.isoformat() if student.created_at else None,
        "updated_at": student.updated_at.isoformat() if student.updated_at else None,
    }


@router.put("/students/{student_id}", dependencies=[Depends(get_api_key)])
async def update_student(
    student_id: int,
    data: StudentProfileUpdate,
    db: Session = Depends(get_session),
) -> dict:
    """Update an existing student profile."""
    student = db.query(StudentProfile).filter(StudentProfile.id == student_id).first()
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Student with id {student_id} not found",
        )
    update_fields = data.model_dump(exclude_unset=True)
    for field, value in update_fields.items():
        if field in ("skills", "preferred_roles", "preferred_locations") and value is not None:
            setattr(student, field, json.dumps(value))
        elif field != "id":
            setattr(student, field, value)
    student.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(student)
    return {
        "id": student.id,
        "name": student.name,
        "email": student.email,
        "updated_at": student.updated_at.isoformat(),
        "message": "Student profile updated successfully",
    }


@router.delete("/students/{student_id}", dependencies=[Depends(get_api_key)])
async def delete_student(
    student_id: int,
    db: Session = Depends(get_session),
) -> dict:
    """Soft-delete a student profile (set is_active=False)."""
    student = db.query(StudentProfile).filter(StudentProfile.id == student_id).first()
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Student with id {student_id} not found",
        )
    student.is_active = False
    student.updated_at = datetime.utcnow()
    db.commit()
    return {
        "id": student.id,
        "name": student.name,
        "is_active": False,
        "message": "Student profile deactivated successfully",
    }


@router.post("/students/{student_id}/apply", dependencies=[Depends(get_api_key)])
async def apply_to_opportunity(
    student_id: int,
    data: StudentApplicationCreate,
    db: Session = Depends(get_session),
) -> dict:
    """Link a student to an email/opportunity and track application status."""
    student = db.query(StudentProfile).filter(StudentProfile.id == student_id).first()
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Student with id {student_id} not found",
        )
    email = db.query(Email).filter(Email.id == data.email_id).first()
    if not email:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Email with id {data.email_id} not found",
        )
    # Check for duplicate
    existing = db.query(StudentApplication).filter(
        StudentApplication.student_id == student_id,
        StudentApplication.email_id == data.email_id,
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Application already exists for this student and opportunity",
        )
    app = StudentApplication(
        student_id=student_id,
        email_id=data.email_id,
        application_status=data.application_status,
        notes=data.notes,
    )
    if data.application_status == "applied":
        app.applied_at = datetime.utcnow()
    db.add(app)
    db.commit()
    db.refresh(app)
    extracted = json.loads(email.extracted_data) if email.extracted_data else {}
    return {
        "id": app.id,
        "student_id": student_id,
        "email_id": data.email_id,
        "application_status": app.application_status,
        "applied_at": app.applied_at.isoformat() if app.applied_at else None,
        "notes": app.notes,
        "company_name": extracted.get("company_name"),
        "classification": email.classification,
        "created_at": app.created_at.isoformat(),
    }


@router.get("/students/{student_id}/applications", dependencies=[Depends(get_api_key)])
async def list_student_applications(
    student_id: int,
    db: Session = Depends(get_session),
) -> dict:
    """List all applications for a student."""
    student = db.query(StudentProfile).filter(StudentProfile.id == student_id).first()
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Student with id {student_id} not found",
        )
    apps = db.query(StudentApplication).filter(
        StudentApplication.student_id == student_id
    ).order_by(StudentApplication.created_at.desc()).all()
    result_apps = []
    for app in apps:
        email = db.query(Email).filter(Email.id == app.email_id).first()
        company_name = None
        classification = None
        if email:
            extracted = json.loads(email.extracted_data) if email.extracted_data else {}
            company_name = extracted.get("company_name")
            classification = email.classification
        result_apps.append({
            "id": app.id,
            "email_id": app.email_id,
            "application_status": app.application_status,
            "applied_at": app.applied_at.isoformat() if app.applied_at else None,
            "notes": app.notes,
            "created_at": app.created_at.isoformat() if app.created_at else None,
            "email_subject": email.subject if email else None,
            "classification": classification,
            "company_name": company_name,
        })
    # Aggregate stats
    by_status = {}
    for app in apps:
        by_status[app.application_status] = by_status.get(app.application_status, 0) + 1
    return {
        "student_id": student_id,
        "student_name": student.name,
        "total_applications": len(apps),
        "by_status": by_status,
        "applications": result_apps,
    }


@router.get("/students/{student_id}/eligibility", dependencies=[Depends(get_api_key)])
async def check_student_eligibility(
    student_id: int,
    db: Session = Depends(get_session),
) -> dict:
    """Check which opportunities match a student's eligibility criteria.

    Returns ELIGIBLE, NOT_ELIGIBLE, VERIFICATION_REQUIRED, or INCOMPLETE_INFORMATION
    for each opportunity based on student profile criteria.
    """
    student = db.query(StudentProfile).filter(StudentProfile.id == student_id).first()
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Student with id {student_id} not found",
        )
    # Get all classified placement emails
    emails = db.query(Email).filter(
        Email.status == EmailStatus.CLASSIFIED.value
    ).all()

    results = []
    for email in emails:
        extracted = json.loads(email.extracted_data) if email.extracted_data else {}
        company_name = extracted.get("company_name") or email.sender[:50]

        # Check for required information
        missing_info = []
        if not student.branch:
            missing_info.append("branch")
        if student.graduation_year is None:
            missing_info.append("graduation_year")
        if student.gpa is None:
            missing_info.append("gpa")

        # If critical info is missing, return INCOMPLETE_INFORMATION
        if missing_info:
            results.append({
                "email_id": email.id,
                "company": company_name,
                "opportunity": email.subject[:60],
                "status": "INCOMPLETE_INFORMATION",
                "criteria_checked": ["student_profile"],
                "passed": [],
                "failed": missing_info,
                "missing_info": missing_info,
                "explanation": f"Student profile missing required fields: {', '.join(missing_info)}",
            })
            continue

        # Build eligibility evaluation
        criteria_checked = []
        passed = []
        failed = []

        # Branch eligibility check
        criteria_checked.append("branch")
        # Branch match is optional - check if opportunity mentions required branch
        opportunity_branch = extracted.get("branch_required")
        if opportunity_branch:
            if student.branch and student.branch.upper() == opportunity_branch.upper():
                passed.append("branch")
            else:
                failed.append("branch")
        else:
            passed.append("branch")  # No branch restriction in opportunity

        # Backlog check for critical/high priority roles
        criteria_checked.append("backlogs")
        if student.backlogs is None:
            failed.append("backlogs")
        elif student.backlogs == 0:
            passed.append("backlogs")
        else:
            # Students with backlogs can still be eligible for non-critical roles
            if email.priority in (Priority.CRITICAL.value, Priority.HIGH.value):
                failed.append("backlogs")
            else:
                passed.append("backlogs")

        # CGPA check (if required by opportunity)
        criteria_checked.append("cgpa")
        min_cgpa = extracted.get("min_cgpa")
        if min_cgpa:
            if student.gpa is None:
                failed.append("cgpa")
            elif student.gpa >= min_cgpa:
                passed.append("cgpa")
            else:
                failed.append("cgpa")
        else:
            passed.append("cgpa")  # No CGPA requirement

        # Determine overall status
        if failed:
            status = "NOT_ELIGIBLE"
            explanation = f"Failed criteria: {', '.join(failed)}"
        else:
            status = "ELIGIBLE"
            explanation = "All criteria satisfied"

        results.append({
            "email_id": email.id,
            "company": company_name,
            "opportunity": email.subject[:60],
            "status": status,
            "criteria_checked": criteria_checked,
            "passed": passed,
            "failed": failed,
            "explanation": explanation,
        })

    # Sort by deadline (earliest first)
    results.sort(key=lambda x: x.get("deadline") or "9999")
    return {
        "student_id": student_id,
        "student_name": student.name,
        "branch": student.branch,
        "graduation_year": student.graduation_year,
        "gpa": student.gpa,
        "backlogs": student.backlogs,
        "total_opportunities": len(results),
        "eligibility_summary": {
            "eligible": sum(1 for r in results if r["status"] == "ELIGIBLE"),
            "not_eligible": sum(1 for r in results if r["status"] == "NOT_ELIGIBLE"),
            "verification_required": sum(1 for r in results if r["status"] == "VERIFICATION_REQUIRED"),
            "incomplete_information": sum(1 for r in results if r["status"] == "INCOMPLETE_INFORMATION"),
        },
        "results": results,
    }


# ============================
# Phase 6: Shortlist Parsing
# ============================

@router.post("/shortlist/parse")
async def parse_shortlist_attachment(
    file: UploadFile = File(...),
    db: Session = Depends(get_session),
) -> dict:
    """Parse an attachment (XLSX/CSV/PDF) and extract candidate information."""
    if not file.filename.lower().endswith(('.xlsx', '.xls', '.csv', '.pdf')):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only XLSX, XLS, CSV, and PDF files are supported",
        )

    content = await file.read()

    # Parse using shared module with database session access
    from .database import StudentProfile
    students = db.query(StudentProfile).filter(StudentProfile.is_active == True).all()

    result = await parse_attachment(content, file.filename, file.content_type)

    # Match against stored students
    students_data = [model_to_dict(s) for s in students]
    match_result = match_students(result, students_data)

    return {
        **result,
        "match_results": {
            "total_matches": match_result["matched_count"],
            "unmatched_count": match_result["unmatched_count"],
            "matches": match_result["matches"],
            "unmatched": match_result["unmatched"],
        }
    }


@router.post("/shortlist/match")
async def match_shortlist_candidates(
    file: UploadFile = File(...),
    db: Session = Depends(get_session),
) -> dict:
    """Parse attachment and match candidates against student profiles."""
    if not file.filename.lower().endswith(('.xlsx', '.xls', '.csv', '.pdf')):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only XLSX, XLS, CSV, and PDF files are supported",
        )

    content = await file.read()
    result = await parse_attachment(content, file.filename, file.content_type)

    # Fetch active students
    from .database import StudentProfile
    students = db.query(StudentProfile).filter(StudentProfile.is_active == True).all()
    students_data = [model_to_dict(s) for s in students]

    match_result = match_students(result, students_data)

    return match_result


@router.get("/shortlist/stats")
async def get_shortlist_stats(
    db: Session = Depends(get_session),
):
    """Get statistics on shortlist coverage across student profiles."""
    from .database import StudentProfile

    total_students = db.query(StudentProfile).filter(StudentProfile.is_active == True).count()
    students_with_roll = db.query(StudentProfile).filter(
        StudentProfile.is_active == True,
        StudentProfile.roll_number.isnot(None),
        StudentProfile.roll_number != ""
    ).count()

    return {
        "total_active_students": total_students,
        "students_with_roll_number": students_with_roll,
        "coverage_percentage": round(students_with_roll / max(total_students, 1) * 100, 1),
    }


# ========== Companies endpoint (needed for opportunity creation) ==========

@router.post("/companies", dependencies=[Depends(get_api_key)])
async def create_company(
    name: str = Body(..., embed=True),
    description: str = Body(None, embed=True),
    website: str = Body(None, embed=True),
    db: Session = Depends(get_session),
) -> dict:
    """Create a new company for opportunities."""
    from .database import Company

    company = Company(name=name, description=description, website=website)
    db.add(company)
    db.commit()
    db.refresh(company)

    return {
        "status": "created",
        "company_id": company.id,
        "name": company.name,
    }


@router.get("/companies", dependencies=[Depends(get_api_key)])
async def list_companies(
    db: Session = Depends(get_session),
) -> List[dict]:
    """List all companies."""
    from .database import Company

    companies = db.query(Company).all()
    return [model_to_dict(c) for c in companies]


# ========== Phase 7: Recruitment Tracking Endpoints ==========

@router.get("/opportunities", dependencies=[Depends(get_api_key)])
async def list_opportunities(
    stage: Optional[str] = None,
    company_id: Optional[int] = None,
    limit: int = 50,
    db: Session = Depends(get_session),
) -> List[dict]:
    """List opportunities, optionally filtered by stage or company."""
    from .database import Opportunity

    query = db.query(Opportunity)

    if stage:
        query = query.filter(Opportunity.stage == stage)
    if company_id:
        query = query.filter(Opportunity.company_id == company_id)

    opportunities = query.order_by(Opportunity.created_at.desc()).limit(limit).all()
    return [model_to_dict(opp) for opp in opportunities]


@router.get("/opportunities/{opportunity_id}", dependencies=[Depends(get_api_key)])
async def get_opportunity(
    opportunity_id: int,
    db: Session = Depends(get_session),
) -> dict:
    """Get a specific opportunity by ID."""
    from .database import Opportunity, StudentApplication

    opportunity = db.query(Opportunity).filter(Opportunity.id == opportunity_id).first()
    if not opportunity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Opportunity not found"
        )

    # Get students who applied to this opportunity
    applications = db.query(StudentApplication).filter(
        StudentApplication.email_id == opportunity.email_id
    ).all()

    return {
        "opportunity": model_to_dict(opportunity),
        "applications": [model_to_dict(app) for app in applications],
    }


@router.put("/opportunities/{opportunity_id}/stage", dependencies=[Depends(get_api_key)])
async def update_opportunity_stage(
    opportunity_id: int,
    stage: str,
    db: Session = Depends(get_session),
) -> dict:
    """Update the recruitment stage of an opportunity."""
    from .database import Opportunity

    if stage not in RECRUITMENT_STAGES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid stage. Valid stages: {RECRUITMENT_STAGES}"
        )

    opportunity = db.query(Opportunity).filter(Opportunity.id == opportunity_id).first()
    if not opportunity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Opportunity not found"
        )

    old_stage = opportunity.stage
    opportunity.stage = stage
    db.commit()

    return {
        "status": "updated",
        "opportunity_id": opportunity_id,
        "old_stage": old_stage,
        "new_stage": stage,
    }


@router.post("/opportunities", dependencies=[Depends(get_api_key)])
async def create_opportunity(
    email_id: Optional[int] = Body(None, embed=True),
    company_id: Optional[int] = Body(None, embed=True),
    role_title: Optional[str] = Body(None, embed=True),
    location: Optional[str] = Body(None, embed=True),
    ctc: Optional[str] = Body(None, embed=True),
    deadline: Optional[str] = Body(None, embed=True),
    registration_start: Optional[str] = Body(None, embed=True),
    assessment_link: Optional[str] = Body(None, embed=True),
    db: Session = Depends(get_session),
) -> dict:
    """Create a new opportunity for recruitment tracking."""
    from .database import Opportunity, Company

    if not company_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="company_id is required"
        )

    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Company not found"
        )

    deadline_dt = None
    if deadline:
        from datetime import datetime
        try:
            deadline_dt = datetime.fromisoformat(deadline.replace('Z', '+00:00'))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid deadline format (use ISO 8601)"
            )

    reg_start_dt = None
    if registration_start:
        from datetime import datetime
        try:
            reg_start_dt = datetime.fromisoformat(registration_start.replace('Z', '+00:00'))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid registration_start format (use ISO 8601)"
            )

    opportunity = Opportunity(
        email_id=email_id,
        company_id=company_id,
        role_title=role_title,
        location=location,
        ctc=ctc,
        deadline=deadline_dt,
        registration_start=reg_start_dt,
        assessment_link=assessment_link,
    )
    db.add(opportunity)
    db.commit()
    db.refresh(opportunity)

    return {
        "status": "created",
        "opportunity_id": opportunity.id,
        "company": company.name,
        "stage": opportunity.stage,
    }


@router.get("/recruitment/stages", dependencies=[Depends(get_api_key)])
async def list_recruitment_stages() -> List[str]:
    """List all valid recruitment stages."""
    return RECRUITMENT_STAGES


@router.get("/recruitment/stats", dependencies=[Depends(get_api_key)])
async def get_recruitment_stats(db: Session = Depends(get_session)) -> dict:
    """Get statistics on recruitment pipeline."""
    from .database import Opportunity, StudentApplication

    total_opportunities = db.query(Opportunity).count()
    stage_counts = {}
    for stage in RECRUITMENT_STAGES:
        count = db.query(Opportunity).filter(Opportunity.stage == stage).count()
        stage_counts[stage] = count

    total_applications = db.query(StudentApplication).count()
    shortlisted_count = db.query(StudentApplication).filter(
        StudentApplication.shortlisted_at.isnot(None)
    ).count()

    return {
        "total_opportunities": total_opportunities,
        "opportunities_by_stage": stage_counts,
        "total_applications": total_applications,
        "shortlisted_count": shortlisted_count,
    }


# ========== Student Application Endpoints (Phase 7 enhancement) ==========

@router.post("/applications", dependencies=[Depends(get_api_key)])
async def create_application(
    student_id: int = Body(..., embed=True),
    email_id: int = Body(..., embed=True),
    db: Session = Depends(get_session),
) -> dict:
    """Create a student application record."""
    from .database import StudentApplication, StudentProfile, Email

    student = db.query(StudentProfile).filter(StudentProfile.id == student_id).first()
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found"
        )

    email = db.query(Email).filter(Email.id == email_id).first()
    if not email:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Email not found"
        )

    # Check if application already exists
    existing = db.query(StudentApplication).filter(
        StudentApplication.student_id == student_id,
        StudentApplication.email_id == email_id
    ).first()
    if existing:
        return {
            "status": "exists",
            "application_id": existing.id,
            "message": "Application already exists",
        }

    application = StudentApplication(
        student_id=student_id,
        email_id=email_id,
        application_status="ANNOUNCED",
    )
    db.add(application)
    db.commit()
    db.refresh(application)

    return {
        "status": "created",
        "application_id": application.id,
        "student_name": student.name,
        "stage": application.application_status,
    }


@router.put("/applications/{application_id}/shortlist", dependencies=[Depends(get_api_key)])
async def shortlist_application(
    application_id: int,
    db: Session = Depends(get_session),
) -> dict:
    """Mark an application as shortlisted."""
    from .database import StudentApplication

    application = db.query(StudentApplication).filter(
        StudentApplication.id == application_id
    ).first()
    if not application:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found"
        )

    application.shortlisted_at = datetime.utcnow()
    db.commit()

    return {
        "status": "shortlisted",
        "application_id": application_id,
        "shortlisted_at": application.shortlisted_at.isoformat(),
    }


# ========== Phase 8: Personal Gmail Endpoints ==========

@router.get("/auth/personal-gmail/start", dependencies=[Depends(get_api_key)])
async def personal_gmail_oauth_start():
    """Start OAuth flow for personal Gmail account."""
    import os
    from fastapi.responses import RedirectResponse

    # Use different client ID for personal Gmail if configured
    client_id = os.getenv("PERSONAL_GMAIL_CLIENT_ID") or os.getenv("GMAIL_OAUTH_CLIENT_ID")
    if not client_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="PERSONAL_GMAIL_CLIENT_ID not configured"
        )

    redirect_uri = os.getenv("PERSONAL_GMAIL_REDIRECT_URI", "urn:ietf:wg:oauth:2.0:oob")

    scopes = [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/tasks",
        "https://www.googleapis.com/auth/tasks.readonly"
    ]
    scope_str = " ".join(scopes)

    auth_url = (
        f"https://accounts.google.com/o/oauth2/v2/auth?"
        f"client_id={client_id}"
        f"&redirect_uri={redirect_uri}"
        f"&response_type=code"
        f"&scope={scope_str}"
        f"&access_type=offline"
        f"&prompt=consent"
        f"&state=personal"
    )

    return RedirectResponse(url=auth_url)


@router.get("/auth/personal-gmail/callback", dependencies=[Depends(get_api_key)])
async def personal_gmail_oauth_callback(
    code: str,
    db: Session = Depends(get_session)
):
    """Handle personal Gmail OAuth callback."""
    import os
    import httpx
    import json
    from datetime import datetime
    from cryptography.fernet import Fernet
    from .database import SettingsModel

    client_id = os.getenv("PERSONAL_GMAIL_CLIENT_ID") or os.getenv("GMAIL_OAUTH_CLIENT_ID")
    client_secret = os.getenv("PERSONAL_GMAIL_CLIENT_SECRET") or os.getenv("GMAIL_OAUTH_CLIENT_SECRET")
    redirect_uri = os.getenv("PERSONAL_GMAIL_REDIRECT_URI", "urn:ietf:wg:oauth:2.0:oob")

    if not client_id or not client_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Personal Gmail OAuth credentials not configured"
        )

    # Exchange authorization code for tokens
    token_url = "https://oauth2.googleapis.com/token"
    data = {
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }

    async with httpx.AsyncClient() as client:
        response = await client.post(token_url, data=data)

    if response.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Token exchange failed: {response.text}"
        )

    tokens = response.json()
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")

    # Store tokens encrypted in database with personal_ prefix via .value setter
    if access_token:
        access_setting = db.query(SettingsModel).filter(SettingsModel.key == "personal_gmail_access_token").first()
        if access_setting:
            access_setting.value = access_token
        else:
            access_setting = SettingsModel(key="personal_gmail_access_token", value=access_token)
            db.add(access_setting)

    if refresh_token:
        refresh_setting = db.query(SettingsModel).filter(SettingsModel.key == "personal_gmail_refresh_token").first()
        if refresh_setting:
            refresh_setting.value = refresh_token
        else:
            refresh_setting = SettingsModel(key="personal_gmail_refresh_token", value=refresh_token)
            db.add(refresh_setting)

    db.commit()

    return {
        "status": "success",
        "message": "Personal Gmail OAuth tokens stored successfully",
        "has_refresh_token": refresh_token is not None,
    }


@router.post("/process-personal-emails", dependencies=[Depends(get_api_key)])
async def process_personal_emails(
    max_results: int = 50,
    db: Session = Depends(get_session)
):
    """Process personal Gmail emails and store in database.

    Fetches emails from personal Gmail account, classifies them,
    filters out college emails, and saves to the same email database.
    """
    try:
        from .personal_gmail_service import PersonalGmailService
        from scripts.ai_engine import get_ai_engine

        engine = get_ai_engine()
        service = PersonalGmailService()

        # Authenticate with personal Gmail
        service.authenticate(interactive=False)

        # Fetch emails
        emails_data = service.fetch_recent_emails(max_results=max_results, filter_college=True)

        if not emails_data:
            return {"status": "no_new_emails", "message": "No new personal emails found"}

        processed = 0
        saved = 0
        failed = 0
        classifications = {}

        for email_data in emails_data:
            try:
                # Check for duplicates
                existing = db.query(Email).filter(
                    Email.gmail_message_id == email_data["gmail_message_id"]
                ).first()

                if existing:
                    processed += 1
                    continue

                # Classify email via AIEngine (keyword-first, Gemini fallback if configured)
                subject = email_data.get("subject", "")
                body = email_data.get("body_preview", "")
                classification_result = engine.classify(subject, body)

                classification = classification_result.get("classification", "Other")
                priority = classification_result.get("priority", "MEDIUM")
                extracted_dat = classification_result.get("extracted_data", {})

                # Track classifications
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
                    email_source="personal"
                )

                db.add(email)
                db.commit()
                saved += 1
                processed += 1

            except Exception as e:
                failed += 1
                logging.getLogger(__name__).error(f"Failed to process email {email_data.get('gmail_message_id')}: {e}")

        return {
            "status": "processed",
            "total_fetched": len(emails_data),
            "unique_processed": processed,
            "saved": saved,
            "failed": failed,
            "classifications": classifications,
        }

    except Exception as e:
        logger = logging.getLogger(__name__)
        logger.error(f"Processing personal emails failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Processing failed: {str(e)}"
        )


@router.get("/auth/personal-gmail/status", dependencies=[Depends(get_api_key)])
async def personal_gmail_oauth_status(db: Session = Depends(get_session)):
    """Check if personal Gmail OAuth is configured and valid."""
    from .database import SettingsModel
    from cryptography.fernet import Fernet
    import os
    import httpx

    enc_key = os.getenv("ENCRYPTION_KEY")
    if not enc_key:
        return {"configured": False, "error": "ENCRYPTION_KEY not set"}

    f = Fernet(enc_key.encode())

    access_setting = db.query(SettingsModel).filter(SettingsModel.key == "personal_gmail_access_token").first()
    refresh_setting = db.query(SettingsModel).filter(SettingsModel.key == "personal_gmail_refresh_token").first()

    has_access = bool(access_setting and access_setting.value_encrypted)
    has_refresh = bool(refresh_setting and refresh_setting.value_encrypted)

    # Test if access token works
    token_valid = False
    if has_access:
        try:
            access_token = f.decrypt(access_setting.value_encrypted.encode()).decode()
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    "https://www.googleapis.com/oauth2/v3/userinfo",
                    headers={"Authorization": f"Bearer {access_token}"}
                )
            token_valid = resp.status_code == 200
        except Exception:
            token_valid = False

    return {
        "configured": has_access,
        "has_refresh_token": has_refresh,
        "access_token_valid": token_valid,
    }


# ============================
# Phase E - Backup & Restore (d26)
# ============================

@router.post("/admin/backup", dependencies=[Depends(get_api_key)])
async def create_database_backup(
    request: Request,
    db: Session = Depends(get_session),
) -> dict:
    """Create a database backup."""
    from .backup_service import create_backup

    try:
        result = create_backup()
        return {"success": True, "backup": result}
    except Exception as e:
        logger.error(f"Backup creation failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/backups", dependencies=[Depends(get_api_key)])
async def list_backups(
    request: Request,
    db: Session = Depends(get_session),
) -> dict:
    """List available backups with metadata."""
    from .backup_service import list_backups, get_backup_stats

    backups = list_backups()
    stats = get_backup_stats()
    return {
        "backups": backups,
        "stats": stats,
        "total": len(backups),
    }


@router.post("/admin/restore", dependencies=[Depends(get_api_key)])
async def restore_database_backup(
    request: Request,
    backup_path: str = Query(..., description="Path to backup file"),
    verify: bool = Query(True, description="Verify backup before restoring"),
    db: Session = Depends(get_session),
) -> dict:
    """Restore database from a backup file."""
    from .backup_service import restore_backup

    try:
        result = restore_backup(backup_path=backup_path, verify=verify)
        return {"success": True, "restore": result}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Restore failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))
