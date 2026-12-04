"""Main FastAPI application for Gmail Agent."""

from fastapi import FastAPI
from backend.api import router

app = FastAPI(
    title='Gmail Agent - Placement Mail Intelligence & WhatsApp Notification',
    description='AI-powered email placement classification with WhatsApp notifications',
    version='1.0.0'
)

app.include_router(router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)