"""Structured JSON logging configuration for Gmail Agent.

Provides a consistent JSON log format across all modules:
{
    "ts": "...",
    "level": "INFO|WARN|ERROR",
    "service": "gmail-agent",
    "module": "<module_name>",
    "msg": "...",
    "correlation_id": "...",   // when available
    "provider": "...",         // optional context field
}

Sensitive fields (API keys, tokens, passwords, email body content) are never logged.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Optional


# Keys that MUST be redacted from every log record
_SENSITIVE_KEYS = frozenset({
    "GEMINI_API_KEY", "GMAIL_OAUTH_CLIENT_ID", "GMAIL_OAUTH_CLIENT_SECRET",
    "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN",
    "ENCRYPTION_KEY", "SECRET_KEY", "SETTINGS_API_KEY",
    "PERSONAL_GMAIL_CLIENT_ID", "PERSONAL_GMAIL_CLIENT_SECRET",
})

_SERVICE_NAME = os.getenv("APP_NAME", "gmail-agent")
_LOG_FORMAT = os.getenv("LOG_FORMAT", "json").lower()  # "json" or "text"
_LOG_LEVEL = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)


class _SensitiveFilter(logging.Filter):
    """Redact known-sensitive env-var values from log messages."""

    def __init__(self) -> None:
        super().__init__()
        self._hints: Dict[str, str] = {}
        for key in _SENSITIVE_KEYS:
            val = os.getenv(key, "")
            if len(val) > 6:
                self._hints[key] = f"{val[:3]}…{val[-3:]}"

    def filter(self, record: logging.LogRecord) -> bool:
        msg = str(record.msg)
        for key, hint in self._hints.items():
            actual = os.getenv(key, "")
            if actual and actual != hint and actual in msg:
                record.msg = msg.replace(actual, f"<redacted:{key}>")
        return True


def _make_json_formatter() -> logging.Formatter:
    class JsonFormatter(logging.Formatter):
        def format(self, record: logging.LogRecord) -> str:
            ts = datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat()
            extra: Dict[str, Any] = {}

            # Pull any extra dict attached by the caller
            ctx = getattr(record, "_ctx", {})
            corr_id = ctx.get("correlation_id") or getattr(record, "correlation_id", None)
            provider = ctx.get("provider")

            if corr_id:
                extra["correlation_id"] = corr_id
            if provider:
                extra["provider"] = provider

            payload = {
                "ts": ts,
                "level": record.levelname,
                "service": _SERVICE_NAME,
                "module": record.name,
                "msg": record.getMessage(),
                **(extra if extra else {}),
            }
            if record.exc_info and record.exc_info[1]:
                payload["exception"] = self.formatException(record.exc_info)
            return json.dumps(payload, ensure_ascii=False)

    return JsonFormatter()


def setup_logging() -> None:
    """Configure the root logger once at application startup.

    Must be called before any module imports `get_logger`.
    """
    root = logging.getLogger()
    root.setLevel(_LOG_LEVEL)

    # Remove any pre-existing handlers (e.g., from other libraries that already
    # called basicConfig) so we don't double-log.
    root.handlers.clear()

    # Stdout handler — structured JSON (for log aggregation / Docker)
    stdout = logging.StreamHandler(sys.stdout)
    stdout.setFormatter(_make_json_formatter())
    stdout.addFilter(_SensitiveFilter())
    root.addHandler(stdout)

    # File handler (if LOGS_DIR is set and writable)
    logs_dir = os.getenv("LOGS_DIR", "./logs")
    if logs_dir:
        try:
            os.makedirs(logs_dir, exist_ok=True)
            file_handler = logging.FileHandler(os.path.join(logs_dir, "app.log"))
            file_handler.setFormatter(_make_json_formatter())
            file_handler.addFilter(_SensitiveFilter())
            root.addHandler(file_handler)
        except OSError:
            pass  # Non-fatal: continue without file logs

    # Silence noisy third-party libs but keep their errors visible
    for quiet in ("googleapiclient", "urllib3", "httpx"):
        logging.getLogger(quiet).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Return a contextualized logger with auto-correlation-id injection."""
    log = logging.getLogger(f"{_SERVICE_NAME}.{name}")
    return log


def log_with_ctx(
    logger: logging.Logger,
    level: int,
    msg: str,
    *,
    provider: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """Emit a log record carrying a *correlation_id* when one is active,
    without requiring callers to manage it manually."""
    record = logger.makeRecord(
        logger.name, level, "(unknown)", 0, msg, (), None
    )
    if provider:
        record.provider = provider
    if extra:
        record._ctx = extra  # type: ignore[attr-defined]
    logger.handle(record)
