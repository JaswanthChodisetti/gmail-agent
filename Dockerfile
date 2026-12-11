# Multi-stage Dockerfile for Gmail Agent
# Build stage
FROM python:3.13-slim AS builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    git \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Poetry for dependency management
RUN pip install --no-cache-dir poetry==1.8.3

# Copy only requirements for dependency installation
COPY requirements.txt ./
RUN poetry config virtualenvs.create false && \
    poetry config virtualenvs.in-project false && \
    poetry install --no-root --only main --no-interaction || \
    pip install --no-cache-dir -r requirements.txt

# Production stage
FROM python:3.13-slim AS production

WORKDIR /app

# Create non-root user
RUN useradd --create-home --shell /bin/bash appuser && \
    mkdir -p /app/logs /app/data /app/backups && \
    chown -R appuser:appuser /app

# Install runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    sqlite3 \
    && rm -rf /var/lib/apt/lists/*

# Copy virtual environment from builder
COPY --from=builder /usr/local/lib/python3.13/site-packages /usr/local/lib/python3.13/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy application code
COPY backend/ backend/
COPY shared/ shared/
COPY scripts/ scripts/
COPY main.py ./

# Copy non-Python files
COPY frontend/dist/ frontend/dist/
COPY .env.example .env.example

# Set proper ownership
RUN chown -R appuser:appuser /app

# Switch to non-root user
USER appuser

# Environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LOG_LEVEL=INFO \
    ENVIRONMENT=production

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz')" || exit 1

# Create data directories at runtime
RUN mkdir -p /app/logs /app/data /app/backups

# Run the application (single worker to avoid dual scheduler)
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]