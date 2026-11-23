"""Gmail Agent Shared - Shared utilities and constants."""

from pydantic import BaseModel, Field


class Settings(BaseModel):
    """Application settings model."""

    gmail_oauth_client_id: str = Field(default="", alias="GMAIL_OAUTH_CLIENT_ID")
    gmail_oauth_client_secret: str = Field(default="", alias="GMAIL_OAUTH_CLIENT_SECRET")
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    ai_provider: str = Field(default="gemini", alias="AI_PROVIDER")
    twilio_account_sid: str = Field(default="", alias="TWILIO_ACCOUNT_SID")
    twilio_auth_token: str = Field(default="", alias="TWILIO_AUTH_TOKEN")
    twilio_whatsapp_number: str = Field(
        default="+14155238886", alias="TWILIO_WHATSAPP_NUMBER"
    )
    database_url: str = Field(
        default="sqlite:///./gmail_agent.db", alias="DATABASE_URL"
    )
    secret_key: str = Field(default="change-this-to-a-secure-random-value")
    settings_api_key: str = Field(
        default="change-this-to-a-secure-api-key", alias="SETTINGS_API_KEY"
    )
    encryption_key: str = Field(
        default="change-this-to-a-32-byte-encryption-key"
    )
    app_name: str = Field(default="gmail-agent", alias="APP_NAME")
    app_description: str = Field(
        default="AI Placement Mail Intelligence & WhatsApp Notification Agent"
    )
    debug: bool = Field(default=True, alias="DEBUG")
    environment: str = Field(default="development", alias="ENVIRONMENT")
    scheduler_poll_interval_seconds: int = Field(
        default=60, alias="SCHEDULER_POLL_INTERVAL_SECONDS"
    )
    digest_schedule_hour: int = Field(default=9, alias="DIGEST_SCHEDULE_HOUR")
    digest_schedule_minute: int = Field(default=0, alias="DIGEST_SCHEDULE_MINUTE")
    data_dir: str = Field(default="./data", alias="DATA_DIR")
    logs_dir: str = Field(default="./logs", alias="LOGS_DIR")
    backup_dir: str = Field(default="./backups", alias="BACKUP_DIR")


# Error code registry
class ErrorCode(BaseModel):
    """Structured error code with context and recovery."""

    code: str
    severity: str
    message: str
    context: str = ""
    recovery: str = ""


# Error code definitions
ERROR_CODES = {
    "AUTH_GMAIL_001": ErrorCode(
        code="AUTH_GMAIL_001",
        severity="Critical",
        message="Gmail OAuth authentication failed",
        context="Missing or invalid client credentials",
        recovery="Re-run OAuth flow with valid credentials",
    ),
    "GMAIL_FETCH_001": ErrorCode(
        code="GMAIL_FETCH_001",
        severity="High",
        message="Failed to fetch emails from Gmail",
        context="Network error or API rate limit",
        recovery="Check connectivity and retry, verify OAuth token is valid",
    ),
    "PARSE_001": ErrorCode(
        code="PARSE_001",
        severity="High",
        message="Failed to parse email content",
        context="Email format unexpected or corrupted",
        recovery="Verify email format, check attachment handling",
    ),
    "AI_CLASSIFY_001": ErrorCode(
        code="AI_CLASSIFY_001",
        severity="High",
        message="AI classification failed",
        context="Prompt failed or provider error",
        recovery="Check AI provider credentials, verify prompt template",
    ),
    "AI_EXTRACT_001": ErrorCode(
        code="AI_EXTRACT_001",
        severity="High",
        message="AI information extraction failed",
        context="Structured output generation failed",
        recovery="Validate output schema, check AI provider response format",
    ),
    "WA_SEND_001": ErrorCode(
        code="WA_SEND_001",
        severity="High",
        message="Failed to send WhatsApp notification",
        context="Twilio API error or invalid number",
        recovery="Verify Twilio credentials and sandbox status, check phone number format",
    ),
    "SCHED_001": ErrorCode(
        code="SCHED_001",
        severity="High",
        message="Scheduler job failed",
        context="APScheduler configuration or job error",
        recovery="Check APScheduler configuration, review job logs",
    ),
    "DIGEST_001": ErrorCode(
        code="DIGEST_001",
        severity="Medium",
        message="Failed to generate daily digest",
        context="Database query error or data missing",
        recovery="Check database connectivity, verify email data exists",
    ),
}


# Priority levels
class Priority(str, Enum):
    """Email priority levels."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


# Email status
class EmailStatus(str, Enum):
    """Email processing status."""

    NEW = "NEW"
    PROCESSING = "PROCESSING"
    CLASSIFIED = "CLASSIFIED"
    NOTIFIED = "NOTIFIED"
    DIGESTED = "DIGESTED"
    FAILED = "FAILED"
    IN_DEAD_LETTER = "IN_DEAD_LETTER"


# Classification categories
class EmailCategory(str, Enum):
    """13 email classification categories."""

    PLACEMENT_DRIVE = "Placement Drive"
    INTERVIEW_SCHEDULE = "Interview Schedule"
    ASSESSMENT_LINK = "Assessment Link"
    OFFER_LETTER = "Offer Letter"
    COMPANY_PROFILE = "Company Profile"
    ELIGIBILITY_CRITERIA = "Eligibility Criteria"
    DEADLINE_REMINDER = "Deadline Reminder"
    REGISTRATION_LINK = "Registration Link"
    RESULT_ANNOUNCEMENT = "Result Announcement"
    PRE_PLACEMENT_TALK = "Pre-Placement Talk"
    RESUME_SHORTSLIST = "Resume Shortlist"
    GD_PI_SCHEDULE = "GD/PI Schedule"
    OTHER = "Other"


# Model exports
__all__ = [
    "Settings",
    "ErrorCode",
    "ERROR_CODES",
    "Priority",
    "EmailStatus",
    "EmailCategory",
]