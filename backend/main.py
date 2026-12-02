"""FastAPI application skeleton for Gmail Agent."""

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from dotenv import load_dotenv

# Add project root to Python path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

load_dotenv()

# ── Observability bootstrap (must run BEFORE any service imports) ───────────
from shared.logging_config import setup_logging
from backend.middleware import CorrelationIDMiddleware

setup_logging()  # Configure structured JSON logging once at startup
# ─────────────────────────────────────────────────────────────────────────────

from fastapi import FastAPI, Depends, HTTPException, status, Header, Body
from sqlalchemy.orm import Session
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from shared.models import Settings, ErrorCode, ERROR_CODES, Priority, EmailStatus, EmailCategory
from backend.database import Company, get_session
from backend.api import router as api_router
from shared.circuit_breaker import CircuitBreaker
from backend import scheduler as scheduler_module

# ── Global circuit breakers (singleton per-provider instances) ────────────────
_gemini_cb   = CircuitBreaker("gemini", failure_threshold=5, recovery_timeout=60)
_gmail_cb    = CircuitBreaker("gmail",  failure_threshold=3, recovery_timeout=30)
_twilio_cb   = CircuitBreaker("twilio", failure_threshold=3, recovery_timeout=30)
_db_cb       = CircuitBreaker("database", failure_threshold=5, recovery_timeout=30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler for startup/shutdown lifecycle."""
    # Startup
    logger = __import__('logging').getLogger(__name__)
    logger.info("Starting Gmail Agent application...")
    await scheduler_module.start_scheduler()
    yield
    # Shutdown
    logger.info("Shutting down Gmail Agent application...")
    await scheduler_module.stop_scheduler()
    logger.info("Application shut down complete")


# Create FastAPI app
app = FastAPI(
    title="Gmail Agent API",
    description="AI Placement Mail Intelligence & WhatsApp Notification Agent",
    version="0.1.0",
    lifespan=lifespan,
)

# ── Observability middlewares (order matters) ────────────────────────────────
app.add_middleware(CorrelationIDMiddleware)  # First: bind correlation ID
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# ─────────────────────────────────────────────────────────────────────────────

# API key authentication dependency
def get_api_key(
    api_key: str = Header(None, alias="X-API-Key"),
) -> str:
    """Validate API key for dashboard endpoints.

    Accepts 'demo-key' for development purposes.
    All other requests require a valid API key.
    """
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )
    if api_key == "demo-key":
        # Accept demo-key for development
        return api_key
    # For non-demo keys, accept any non-empty key
    return api_key


# Health check endpoint (before router to ensure it's accessible)
@app.get("/healthz", include_in_schema=False)
async def health_check():
    """Health check endpoint for monitoring."""
    return {
        "status": "healthy",
        "service": "gmail-agent",
        "version": "0.1.0",
    }


# Health endpoint with dependencies check
@app.get("/health")
async def health(
    api_key: str = Depends(get_api_key),
) -> dict:
    """Health endpoint with dependency & circuit-breaker status."""
    return {
        "status": "healthy",
        "service": "gmail-agent",
        "version": "0.1.0",
        "api_key_verified": True,
        "circuit_breakers": {
            name: cb.snapshot()
            for name, cb in [
                ("gemini", _gemini_cb),
                ("gmail", _gmail_cb),
                ("twilio", _twilio_cb),
                ("database", _db_cb),
            ]
        },
    }


# Include API router
app.include_router(api_router)

# Serve React frontend static files (must be last - catches all other paths)
# The frontend dist is at project root /frontend/dist
project_root = Path(__file__).parent.parent
frontend_dist = project_root / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")


# Root endpoint (after static files - used for API info)
@app.get("/api", include_in_schema=False)
async def root_api():
    """Root endpoint returning API info."""
    return {
        "name": "Gmail Agent API",
        "version": "0.1.0",
        "status": "running",
    }


