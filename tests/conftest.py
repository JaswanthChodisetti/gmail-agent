"""Pytest configuration for Gmail Agent."""

import os
from pathlib import Path

# Load .env before any imports that depend on environment variables
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")
