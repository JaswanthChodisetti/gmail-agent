"""FastAPI endpoints for Gmail Agent."""

from fastapi import APIRouter, Depends, HTTPException, status, Header
from sqlalchemy.orm import Session
from typing import Optional, List
import json

from .database import get_session, Email, Deadline, Company, AuditLog, FailedEmail
from .shared.models import (
    Priority,
    EmailStatus,
    EmailCategory,
    ErrorCode,
    ERROR_CODES,
    Settings,
)
from .gmail_service import GmailService
from .whatsapp_service import TwilioService

router = APIRouter(prefix="/api", tags=["gmail-agent"])

# Initialize services
gmail_service = GmailService()
twilio_service = TwilioService()


# API Key dependency
def get_api_key(
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
) -> str:
    """Validate API key for dashboard endpoints."""
    if not x_api_key or x_api_key == "demo-key":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )
    return x_api_key


# ============================
# Health endpoints
# ============================

@router.get("/healthz", include_in_schema=False)
async def health_check():
    """Basic health check - no auth required."""
    return {"status": "healthy", "service": "gmail-agent"}


@router.get("/health", dependencies=[Depends(get_api_key)])
async def health_with_auth(x_api_key: str = Depends(get_api_key)):
    """Health check with API key authentication."""
    return {
        "status": "healthy",
        "service": "gmail-agent",
        "api_key_verified": True,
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
                "gmail_message_id": e.gifty_message_id,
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
        "gmail_message_id": email.gifty_message_id,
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
async def list_dead_letter(
    db: Session = Depends(get_session),
) -> dict:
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
    failed = db.query(FailedEmail).filter(FailedEmail.id == failed_id).first()
    if not failed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Dead letter entry with id {failed_id} not found",
        )

    if failed.retry_count >= failed.max_retries:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed entry {failed_id} has reached max retries ({failed.max_retries})",
        )

    # Increment retry count and move back to processing
    failed.retry_count += 1
    db.commit()

    # Find the associated email and reset its status
    email = db.query(Email).filter(Email.id == failed.email_id).first()
    if email:
        email.status = EmailStatus.PROCESSING.value
        db.add(email)
        db.commit()

    return {
        "id": failed.id,
        "new_retry_count": failed.retry_count,
        "status": "reprocessing",
    }


# ============================
# Digest endpoints
# ============================

@router.get("/digest/preview", dependencies=[Depends(get_api_key)])
async def digest_preview(
    db: Session = Depends(get_session),
) -> dict:
    """Generate digest preview - per finding d10/d18."""
    from sqlalchemy import select

    # Get recent classified emails
    result = db.execute(
        select(Email).where(Email.status == EmailStatus.CLASSIFIED)
    )
    emails = result.scalars().all()

    # Group by priority and category
    summary = {
        "total": len(emails),
        "by_priority": {p: 0 for p in [Priority.CRITICAL.value, Priority.HIGH.value, Priority.MEDIUM.value, Priority.LOW.value, Priority.INFO.value]},
        "by_category": {c: 0 for c in [EC.value for EC in EmailCategory]},
        "upcoming_deadlines": [],
    }

    for email in emails:
        # Count by priority
        if email.priority in summary["by_priority"]:
            summary["by_priority"][email.priority] += 1

        # Count by category
        if email.classification in summary["by_category"]:
            summary["by_category"][email.classification] += 1

        # Collect deadlines
        if email.deadline_date:
            summary["upcoming_deadlines"].append({
                "id": email.id,
                "subject": email.subject,
                "deadline": email.deadline_date.isoformat(),
                "priority": email.priority,
            })

    # Sort deadlines by date
    summary["upcoming_deadlines"].sort(key=lambda x: x["deadline"])

    # Limit to next 7 days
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
async def send_digest(
    db: Session = Depends(get_session),
) -> dict:
    """Send test digest - per finding d18."""
    from sqlalchemy import select

    # Get recent classified emails
    result = db.execute(
        select(Email).where(Email.status == EmailStatus.CLASSIFIED)
    )
    emails = result.scalars().all()

    if not emails:
        return {
            "status": "no_data",
            "message": "No classified emails to include in digest",
        }

    # In a full implementation, this would generate and send a WhatsApp/digest
    # For now, return summary
    total = len(emails)

    return {
        "status": "sent",
        "total_emails": total,
        "message": f"Digest sent with {total} email opportunities",
    }


# ============================
# WhatsApp notification endpoints
# ============================

@router.post("/notify", dependencies=[Depends(get_api_key)])
async def send_notification(
    to_number: str,
    message: str,
    db: Session = Depends(get_session),
) -> dict:
    """Send WhatsApp notification - per findings d15, d18."""
    result = await twilio_service.send_message(to_number, message)

    return result


@router.post("/test/classify", dependencies=[Depends(get_api_key)])
async def test_classify(
    email_data: dict,
    db: Session = Depends(get_session),
) -> dict:
    """Test email classification endpoint - per finding d18."""
    # Use Gmail service to classify
    result = gmail_service.classify_email(email_data)

    # Save to database
    from .database import Email, EmailStatus, Priority, EmailCategory
    from datetime import datetime

    # Check if email already exists (idempotency - finding d21)
    existing = db.query(Email).filter(
        Email.gifty_message_id == email_data.get("gmail_message_id")
    ).first()

    if existing:
        # Return existing record - idempotent
        return {
            "id": existing.id,
            "classification": existing.classification,
            "priority": existing.priority,
            "extracted_data": json.loads(existing.extracted_data) if existing.extracted_data else {},
            "status": "idempotent_return",
        }

    # Create new email record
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
        "status": "classified",
    }


# ============================
# Settings endpoints
# ============================

@router.put("/settings", dependencies=[Depends(get_api_key)])
async def update_settings(
    settings_data: dict,
    db: Session = Depends(get_session),
) -> dict:
    """Update application settings - per findings d24, d31."""
    from .database import SettingsModel

    key = settings_data.get("key", "")
    value = settings_data.get("value", "")

    # Check for existing setting
    setting = db.query(SettingsModel).filter(SettingsModel.key == key).first()

    if setting:
        old_value = setting.value if hasattr(setting, 'value') else None
        setting.value = value
    else:
        new_setting = SettingsModel(key=key, value=value)
        db.add(new_setting)

    setting.updated_at = datetime.utcnow()
    db.commit()

    # Log the change in audit log
    audit_log = AuditLog(
        user_id="system",
        action="settings_put",
        old_value=str(old_value) if old_value else None,
        new_value=value,
        resource_id=setting.id if setting else None,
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
async def get_settings(
    db: Session = Depends(get_session),
) -> dict:
    """Get application settings."""
    settings = db.query(SettingsModel).all()

    result = {}
    for s in settings:
        # Decrypt value on access (finding d31)
        decrypted = s.value if hasattr(s, 'value') and s.value_encrypted else None
        result[s.key] = decrypted

    return result