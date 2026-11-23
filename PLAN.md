<!-- /autoplan restore point: "/home/Jaswanth25/.gstack/tmp/autoplan/autoplan-restore-20261123-100931.md" -->
## Implementation plan
# AI Placement Mail Intelligence & WhatsApp Notification Agent - Implementation Plan

## Project Overview
Build a production-quality AI-powered system that monitors a college Gmail account, identifies placement-related emails, extracts actionable information, sends instant WhatsApp notifications, and provides a daily placement digest with a React dashboard.

## Technology Stack
- **Backend**: Python, FastAPI, Gmail API (OAuth 2.0), SQLite, APScheduler
- **AI**: Gemini API (configurable provider), structured JSON outputs
- **WhatsApp**: Twilio WhatsApp Sandbox (migrate to Business Cloud API later)
- **Frontend**: React, Tailwind CSS, Recharts

## Phase 1: Architecture & Environment Setup
- [ ] Initialize git repository
- [ ] Create project structure (backend/, frontend/, shared/)
- [ ] Set up Python virtual environment and dependencies
- [ ] Create FastAPI application skeleton
- [ ] Design database schema (SQLAlchemy models)
- [ ] Create .env.example with all required environment variables
- [ ] Set up logging configuration

## Phase 2: FastAPI Backend & Database
- [ ] Implement SQLAlchemy models for: Email, PlacementEmail, Company, Deadline, Notification, Settings
- [ ] Create database initialization and migration utilities
- [ ] Build core API endpoints (health, emails, placements, companies, deadlines)
- [ ] Set up APScheduler for background tasks
- [ ] Implement configuration management (Pydantic Settings)

## Phase 3: Gmail OAuth & Email Retrieval
- [ ] Implement Gmail OAuth 2.0 authentication flow
- [ ] Create Gmail service for fetching emails
- [ ] Implement email parsing (HTML/plain text, attachments, links)
- [ ] Add email deduplication (track processed message IDs)
- [ ] Build email polling mechanism with configurable intervals
- [ ] Handle email threads correctly

## Phase 4: AI Classification & Information Extraction
- [ ] Design AI prompt templates for classification
- [ ] Implement AI service with configurable providers (Gemini default)
- [ ] Create structured output schemas (Pydantic models)
- [ ] Build email classification pipeline
- [ ] Implement information extraction for all required fields
- [ ] Add priority classification logic
- [ ] Handle edge cases and validation

## Phase 5: WhatsApp Notifications
- [ ] Integrate Twilio WhatsApp Sandbox
- [ ] Create notification service with templates
- [ ] Implement priority-based notification rules
- [ ] Add duplicate prevention
- [ ] Support WhatsApp Business Cloud API migration path

## Phase 6: Deadline Tracking & Daily Digest
- [ ] Build deadline tracking system
- [ ] Implement daily digest generation
- [ ] Schedule automatic digest delivery
- [ ] Create deadline urgency calculations
- [ ] Track upcoming assessments and interviews

## Phase 7: React Dashboard
- [ ] Set up React + Vite + TypeScript project
- [ ] Configure Tailwind CSS
- [ ] Build Overview page with stats
- [ ] Create Email Intelligence page (search, filter, view)
- [ ] Build Deadline Tracker (calendar, lists)
- [ ] Create Company Tracker
- [ ] Build Settings page
- [ ] Add Recharts for analytics

## Phase 8: Integration & End-to-End Testing
- [ ] Connect all backend services
- [ ] Integrate frontend with backend API
- [ ] Test Gmail OAuth flow end-to-end
- [ ] Test AI classification with real emails
- [ ] Test WhatsApp notifications
- [ ] Test daily digest generation
- [ ] Verify dashboard functionality

## Phase 9: Documentation & Deployment
- [ ] Create comprehensive README
- [ ] Document OAuth setup for Gmail and Twilio
- [ ] Add deployment guide (Docker, systemd, etc.)
- [ ] Create testing instructions
- [ ] Add error handling and logging improvements
- [ ] Security audit

## Key Architectural Decisions
1. **Modular service layer**: Separate services for Gmail, AI, WhatsApp, Database
2. **Async processing**: Use asyncio for email fetching and AI classification
3. **Configuration-driven**: All providers configurable via environment variables
4. **Security-first**: OAuth tokens encrypted, no hardcoded secrets
4. **Extensible AI layer**: Provider-agnostic interface for AI services
5. **Reliability**: Retry logic, deduplication, graceful recovery

## Security Considerations
- Gmail read-only scope only
- Encrypted token storage
- Environment variables for all secrets
- No automatic email modifications
- No automatic job applications
- No automatic replies
- Input sanitization for AI prompts

## Timeline Estimate
- Phase 1-2: 2-3 days
- Phase 3: 2-3 days
- Phase 4: 2-3 days
- Phase 5: 1-2 days
- Phase 6: 1-2 days
- Phase 7: 3-4 days
- Phase 8: 2-3 days
- Phase 9: 1-2 days
Total: ~16-22 days
## Findings Implementation (All 38 d1a-d38a recommendations from Final Approval Gate)

The following fixes are recommended (option "a" for each finding) to be incorporated into this plan before Phase 1 implementation. Each item marked "changes_plan: true" in the gate requires a plan edit.

### CEO Phase Findings (d1-d8)

**d1. AI Safety Refusals** [Critical]: Add RefusalError handling — log refusal, mark email for manual review, send dashboard alert.  
_Plan edit: Add RefusalError exception class, refusal logging in Gmail service, dashboard alert endpoint, manual review queue marker._

**d2. WhatsApp Auth Failures** [Critical]: Add TwilioAuthError handling — immediate dashboard alert, email notification fallback.  
_Plan edit: Add TwilioAuthError exception, auth failure logging, dashboard alert on auth failure, email fallback notification path._

**d3. Scheduler Crash** [Critical]: Add health endpoint, systemd watchdog, crash alerting, auto-restart policy.  
_Plan edit: Add /health endpoint, systemd service file with Restart=always, crash detection loop, automated restart script._

**d4. Database Migration Failure** [Critical]: Add migration rollback procedure, pre-deploy backup, zero-downtime migration strategy.  
_Plan edit: Add migration rollback script, pre-deploy backup step in CI, zero-downtime migration with feature flags._

**d5. Large Email Attachments** [Critical]: Stream attachments, enforce size limit (10MB default), reject oversized with log.  
_Plan edit: Add attachment size check (10MB limit), streaming download with progress, oversized email rejection and logging._

**d6. OAuth Token Expiry** [High]: Implement automatic token refresh with expiry detection, fallback to re-auth flow.  
_Plan edit: Add token expiry detection (expires_at check), automatic refresh using refresh_token, re-auth flow fallback with user notification._

**d7. No Authentication on Dashboard API** [High]: Add API key authentication middleware, configurable via env var.  
_Plan edit: Add API key dependency, validate on all /api/* routes, SETTINGS_API_KEY env var configuration, 401 on missing/invalid key._

**d8. No Circuit Breakers for External APIs** [High]: Implement circuit breaker pattern — failure threshold, timeout, half-open state.  
_Plan edit: Add circuit breaker library (pybreaker or httpx-based), configure for Gmail/Gemini/Twilio with failure threshold 5, timeout 30s, half-open probe._

### DX Phase Findings (d9-d20)

**d9. No Health Check Endpoint** [Critical]: Add /health endpoint checking DB, scheduler, Gmail API, Gemini API, Twilio API connectivity.  
_Plan edit: Add /healthz endpoint that pings DB connection, scheduler status, external API connectivity, returns overall status._

**d10. No End-to-End Pipeline Test** [Critical]: Create test_pipeline.py that takes sample .eml file and runs classification, extraction, notification (dry-run), digest preview.  
_Plan edit: Add test_pipeline.py script with sample .eml input, end-to-end dry-run mode, classification + extraction output, notification preview, digest preview generation._

**d11. No Guided Gmail OAuth Setup** [Critical]: Create interactive OAuth script — validates credentials, opens browser, handles callback, encrypts and stores token, verifies with test fetch.  
_Plan edit: Add gmail-oauth-setup script that initiates OAuth flow, handles callback, stores encrypted token, verifies with test Gmail fetch, displays setup complete status._

**d12. No Correlation IDs** [Critical]: Add correlation ID middleware, propagate through async boundaries, include in all structured logs.  
_Plan edit: Add correlation ID middleware using contextvars, propagate through all async boundaries, include in every structured log entry, gateway for trace ID propagation._

**d13. No Stable Error Codes** [Critical]: Define error code registry — AUTH_GMAIL_001, GMAIL_FETCH_001, PARSE_001, AI_CLASSIFY_001, AI_EXTRACT_001, WA_SEND_001, SCHED_001, DIGEST_001.  
_Plan edit: Create error_code_registry.py with all defined codes, each operation raises specific error code, docs include code meaning and recovery actions._

**d14. No Makefile / Task Runner** [High]: Add Makefile with setup, dev, gmail-auth, twilio-test, migrate, test, db:backup, logs, shell.  
_Plan edit: Add Makefile with targets: setup, dev, gmail-auth, twilio-test, migrate, test, db:backup, logs, shell — each with clear description._

**d15. No Twilio Test Command** [High]: Create script that sends test message to configured number, validates credentials, sandbox status.  
_Plan edit: Add twilio-test script that sends test WhatsApp message, validates Twilio credentials, checks sandbox status, reports delivery status._

**d16. No Structured Logging with Redaction** [High]: Implement JSON logging with redaction rules for API keys, tokens, phone numbers, email content.  
_Plan edit: Add structured JSON logging (structlog or logging.JSON), redaction rules for sensitive fields (oauth_tokens, api_keys, phone numbers, email content), configure log format._

**d17. AI Prompts Hardcoded in Python** [High]: Move prompts to YAML config files, add hot reload on file change.  
_Plan edit: Move all AI prompt templates to prompts/ directory as .yaml files, add prompt reloader that watches for changes and reloads without restart._

**d18. No API Endpoints for Testing** [High]: Add /api/test/classify, /api/test/notify, /api/digest/preview, /api/digest/send endpoints.  
_Plan edit: Add FastAPI test endpoints: POST /api/test/classify (classify single email), POST /api/test/notify (send test notification), GET /api/digest/preview (generate digest preview), POST /api/digest/send (send test digest)._

**d19. No CLI Entry Point** [High]: Create Typer-based CLI — gmail-agent auth gmail, gmail-agent poll, gmail-agent classify, gmail-agent digest.  
_Plan edit: Add Typer-based CLI script with commands: auth, poll, classify, digest, each with help text and required args._

**d20. No Dead Letter Queue for Failed Emails** [Critical]: Add failed_emails table, move failed items after 3 retries, alert on dashboard, admin retry endpoint.  
_Plan edit: Add failed_emails database table, auto-move after 3 processing retries, dashboard dead letter queue view, admin retry endpoint POST /api/dead-letter/retry._

### Eng Phase Findings (d21-d38)

**d21. No Idempotency Key Enforcement** [Critical]: Add unique constraint on gmail_message_id, use SELECT FOR UPDATE during processing, return existing record on conflict.  
_Plan edit: Add UniqueConstraint(gmail_message_id) on Email model, use SELECT FOR UPDATE with SKIP LOCKED during processing, return existing record on conflict, idempotent fetch pattern._

**d22. No Dead Letter Queue for Failed Emails** [Critical]: Add failed_emails table, move failed items after 3 retries, alert on dashboard, admin retry endpoint.  
_Plan edit: Add failed_emails table (email_id, error, retry_count, created_at), move to failed_emails after 3 retries, dashboard dead letter queue view, admin retry endpoint POST /api/dead-letter/retry._

**d23. APScheduler Memory Job Store** [Critical]: Configure SQLAlchemyJobStore with SQLite/PostgreSQL, persist job state across restarts.  
_Plan edit: Configure APScheduler with SQLAlchemyJobStore (SQLite URL or PostgreSQL), persist job state in database instead of memory, job survives restarts._

**d24. No Audit Log for Settings Changes** [Critical]: Add AuditLog model — timestamp, user, action, old_value, new_value; log all settings PUT, manual email reprocess.  
_Plan edit: Add AuditLog model (id, timestamp, user_id, action, old_value, new_value, resources affected), log on settings changes via middleware, log manual email reprocess events._

**d25. Gmail API Client is Sync** [Critical]: Wrap all googleapiclient calls in asyncio.to_thread() or use httpx async with Gmail REST API directly.  
_Plan edit: Wrap googleapiclient calls with asyncio.to_thread(), OR migrate to Gmail REST API with httpx async client, add benchmark to compare approaches._

**d26. No Backup/Restore Strategy for SQLite** [Critical]: Add db:backup command (sqlite3 .backup), db:restore, document procedure, test in CI.  
_Plan edit: Add db:backup Makefile target (sqlite3 .backup), db:restore target, documented procedure, CI test that backup can be restored._

**d27. No API Authentication on Dashboard Endpoints** [Critical]: Add API key dependency, validate on all /api/* routes, configure via SETTINGS_API_KEY env var.  
_Plan edit: Same as d7 — add API key middleware, validate on all routes, SETTINGS_API_KEY env var, 401 on missing/invalid key (this is a duplicate emphasis from eng perspective)._

**d28. Twilio Webhook Lacks Signature Validation** [Critical]: Add X-Twilio-Signature validation using Twilio request validator, reject invalid with 403.  
_Plan edit: Add Twilio request validator, validate X-Twilio-Signature on all webhook endpoints, reject invalid signatures with 403, log rejected webhooks._

**d29. Email and PlacementEmail Models Duplicate** [High]: Merge into Email model with classification (JSON), extracted_data (JSON), priority, status fields.  
_Plan edit: Merge Email and PlacementEmail into single Email model with classification (JSON column), extracted_data (JSON column), priority column, status column, remove PlacementEmail model._

**d30. Missing Database Indexes** [High]: Add indexes — gmail_message_id (unique), priority, deadline_date, processed_at, company_id, status.  
_Plan edit: Add database indexes: Unique index on gmail_message_id, index on priority, index on deadline_date, index on processed_at, index on company_id, index on status, migration script to add indexes._

**d31. Settings Model Doesn't Encrypt Sensitive Values** [High]: Use encrypted column type for oauth_tokens, api_keys; decrypt on access via property.  
_Plan edit: Add encrypted column type for oauth_tokens and api_keys (using cryptography or SQLCipher), property to decrypt on access, keep encrypted in DB, decrypt transparently for use._

**d32. No Connection Pooling for HTTP Clients** [High]: Configure httpx.Client with limits — max_connections=20, max_keepalive_connections=5.  
_Plan edit: Create shared httpx.Client with Limits(max_connections=20, max_keepalive_connections=5), use across all API calls (Gmail, Gemini, Twilio), configure timeouts._

**d33. Sequential AI Classification** [High]: Add asyncio.Semaphore(5), process emails concurrently, batch similar prompts.  
_Plan edit: Add asyncio.Semaphore(5) for concurrent AI processing, batch similar classification prompts, add rate limiting, measure improvement from sequential._

**d34. No Query Optimization in Digest Generation** [High]: Use selectinload for relationships, single query with joins, add database indexes.  
_Plan edit: Use selectinload() for email-company relationships in digest, single query with joins where possible, add database indexes from d30, optimize digest query performance._

**d35. No Circuit Breaker for External APIs** [High]: Implement circuit breaker — failure threshold 5, timeout 60s, half-open probe.  
_Plan edit: Same circuit breaker pattern as d8 but with different timeout (60s instead of 30s), configure for all external APIs, add metrics for circuit state._

**d36. Scheduler Job Overlap** [High]: Use SELECT FOR UPDATE SKIP LOCKED on email fetch, or distributed lock (Redis).  
_Plan edit: Use SELECT FOR UPDATE SKIP LOCKED when fetching emails for processing, add scheduler lock (RethinkDB or Redis-based), prevent concurrent poll runs._

**d37. No Structured Error Codes** [High]: Define error code registry with stable codes, context, recovery actions for all operations.  
_Plan edit: Same as d13 — define comprehensive error code registry, each operation has specific code, include context and recovery actions in docs._

**d38. No Correlation ID Propagation** [High]: Add correlation ID middleware, contextvars for propagation, include in all logs.  
_Plan edit: Same as d12 — correlation ID middleware with contextvars, propagate through all async boundaries, include in structured logs at every level._

---

### Summary of Plan Changes Required

All 38 findings require "option a" — applying the fix to the plan. The complete list of edits includes:

1. **Security & Reliability**: Circuit breakers, error codes, authentication, correlation IDs, audit logging
2. **Data Integrity**: Idempotency enforcement, dead letter queue, database backup, indexes, encrypted settings
3. **Performance**: Connection pooling, concurrent AI classification, query optimization, index addition
4. **Observability**: Health checks, structured logging, metrics, dashboard alerts
5. **Developer Experience**: Makefile, CLI, test pipeline, guided OAuth, API test endpoints
6. **Code Quality**: Merged models, async processing, config-driven prompts, webhook validation

**Cost**: All 38 items reopen CEO, DX, and Eng review cycles once the plan is revised. The plan must be revised before Phase 1 implementation can begin in earnest.
