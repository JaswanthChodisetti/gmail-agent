"""FastAPI application skeleton for Gmail Agent."""

from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from .shared.models import Settings, ErrorCode, ERROR_CODES, Priority, EmailStatus, EmailCategory

# Create FastAPI app
app = FastAPI(
    title="Gmail Agent API",
    description="AI Placement Mail Intelligence & WhatsApp Notification Agent",
    version="0.1.0",
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Health check endpoint
@app.get("/healthz", include_in_schema=False)
async def health_check():
    """Health check endpoint for monitoring."""
    return {
        "status": "healthy",
        "service": "gmail-agent",
        "version": "0.1.0",
    }


# API key authentication dependency
def get_api_key(
    api_key: str = ...  # Will use Header() in actual usage
) -> str:
    """Validate API key for dashboard endpoints."""
    # In production, validate against SETTINGS_API_KEY
    if not api_key or api_key == "demo-key":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )
    return api_key


# Root endpoint
@app.get("/")
async def root():
    """Root endpoint returning API info."""
    return {
        "name": "Gmail Agent API",
        "version": "0.1.0",
        "status": "running",
    }


# Health endpoint with dependencies check
@app.get("/health")
async def health(
    api_key: str = Depends(get_api_key),
) -> dict:
    """Health endpoint with API key authentication."""
    return {
        "status": "healthy",
        "service": "gmail-agent",
        "version": "0.1.0",
        "api_key_verified": True,
    }