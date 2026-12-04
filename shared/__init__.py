"""Gmail Agent Shared - Shared utilities and constants."""
from pydantic import BaseModel, Field

from .models import (
    Settings,
    ErrorCode,
    ERROR_CODES,
    Priority,
    EmailStatus,
    EmailCategory,
)

__all__ = [
    "Settings",
    "ErrorCode",
    "ERROR_CODES",
    "Priority",
    "EmailStatus",
    "EmailCategory",
]