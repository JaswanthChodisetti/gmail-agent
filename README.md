# Gmail Placement Agent

> **AI-powered Gmail monitoring for college placement opportunities**

An intelligent email classification system that automatically monitors Gmail accounts for placement-related emails, extracts key information (company names, deadlines, assessment links, interview schedules), and creates actionable reminders in Google Calendar. Built for students who don't want to miss placement opportunities buried in their inbox.

[![Python 3.13](https://img.shields.io/badge/python-3.13-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-green.svg)](https://fastapi.tiangolo.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-261%20passing-brightgreen.svg)]()

---

## Problem Statement

College placement seasons generate hundreds of emails daily — placement drives, assessment tests, interview invitations, and deadline reminders. Manually tracking these is error-prone and time-consuming. This system automates the entire pipeline: **fetch → classify → extract → remind → visualize**.

---

## Features

| Feature | Status | Description |
|---------|--------|-------------|
| **Dual Gmail Account Monitoring** | ✅ Implemented | Polls both college and personal Gmail accounts simultaneously |
| **AI Email Classification** | ✅ Implemented | Gemini 2.5 Flash Lite + keyword fallback classifies emails into 8 categories |
| **Deadline Extraction & Tracking** | ✅ Implemented | Parses DD/MM/YYYY, relative dates, and structured deadlines from email content |
| **Google Calendar Integration** | ✅ Implemented | Creates events with popup/email/dialog reminders (no Twilio/WhatsApp dependency) |
| **Daily Digest** | ✅ Implemented | Automated morning summary of upcoming deadlines and new opportunities |
| **React Dashboard** | ✅ Implemented | Live overview: emails, companies, deadlines, statistics, settings |
| **Recruiter Shortlist Parser** | ✅ Implemented | Upload Excel/CSV/PDF shortlists → auto-create company records |
| **Scheduler Hardening** | ✅ Implemented | APScheduler + SQLAlchemyJobStore, lease-based single-process ownership, exponential backoff retry |
| **Database Hardening** | ✅ Implemented | Composite indexes, DLQ persistence, AES-256 encrypted settings, automated backup/restore |
| **Observability** | ✅ Implemented | Correlation IDs, structured JSON logging, circuit breakers, health endpoints |
| **Docker Deployment** | 🔄 In Progress | Dockerfile, docker-compose, systemd, Supervisor configs ready |
| **Production Hardening** | 📋 Planned | Rate limiting, API versioning, OpenAPI spec, comprehensive CI/CD |

### Email Categories Classified
- `Placement Drive` — New company visiting campus
- `Assessment Link` — Online test/assessment invitation
- `Interview Schedule` — Interview date/time/venue
- `Offer Letter` — Job offer notifications
- `Shortlist` — Recruiter shortlist uploads
- `Deadline Reminder` — Application/exam deadline alerts
- `Company Info` — Pre-placement talks, company presentations
- `Other` — Non-placement emails (auto-filtered)

---

## Architecture

```
┌─────────────┐     ┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│   Gmail     │────▶│   Email     │────▶│   AI         │────▶│   SQLite DB     │
│   API       │     │   Processor │     │   Classifier │     │   (Encrypted)   │
└─────────────┘     └─────────────┘     └──────────────┘     └────────┬────────┘
                                                                       │
                    ┌────────────────┐     ┌──────────────┐            │
                    │  Google        │◀───│  Scheduler   │◀───────────┘
                    │  Calendar      │     │  (APScheduler)│
                    └────────────────┘     └──────────────┘
                           │
                           ▼
                    ┌────────────────┐     ┌──────────────┐
                    │  React         │◀───│  FastAPI     │
                    │  Dashboard     │     │  Backend     │
                    └────────────────┘     └──────────────┘
```

### Key Design Decisions
- **Single-process scheduler**: SQLite lease mechanism prevents duplicate job execution across containers/instances
- **Encrypted token storage**: OAuth tokens encrypted at rest with AES-256-CBC
- **Graceful AI degradation**: Keyword classifier fallback when Gemini API quota exceeded
- **Deduplication**: Gmail message IDs prevent re-processing across restarts
- **Circuit breakers**: Protects against cascading failures from external APIs

---

## Tech Stack

| Layer | Technology |
|-------|------------|
| **Language** | Python 3.13 |
| **Backend** | FastAPI 0.100+, SQLAlchemy 2.0, APScheduler 3.10 |
| **AI/ML** | Google Gemini API (gemini-2.5-flash-lite), keyword fallback |
| **Database** | SQLite (dev), PostgreSQL-ready (prod) |
| **Frontend** | React 18, TypeScript, Vite, Tailwind CSS, Recharts |
| **APIs** | Gmail API, Google Calendar API, Google Tasks API |
| **Observability** | Structured JSON logging, correlation IDs, circuit breakers |
| **Deployment** | Docker, docker-compose, systemd, Supervisor |
| **Testing** | pytest, 261 tests passing (unit + integration + E2E) |

---

## Workflow

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           EMAIL PROCESSING PIPELINE                          │
└─────────────────────────────────────────────────────────────────────────────┘

1. SCHEDULED POLL (every 60s)
   └─▶ APScheduler triggers email_processor.py

2. FETCH & DEDUP
   └─▶ Gmail API: list messages (max 50 per account)
   └─▶ Check gmail_message_id against DB → skip if exists

3. CLASSIFY
   └─▶ Try Gemini 2.5 Flash Lite (primary)
   └─▶ Fallback: Keyword-based classifier (quota-safe)
   └─▶ Output: category, priority, confidence, extracted_data

4. PERSIST
   └─▶ Save Email record with classification
   └─▶ Upsert Company from extracted_data
   └─▶ Create Opportunity if deadline found
   └─▶ Auto-create Calendar reminder for deadlines

5. NOTIFY (Google Calendar only)
   └─▶ Popup reminder: 1 day before deadline
   └─▶ Email reminder: 3 days before deadline
   └─▶ Dialog reminder: on deadline day

6. DASHBOARD & DIGEST
   └─▶ React UI polls /api/emails, /api/companies, /api/deadlines
   └─▶ Daily digest at 9 AM: summary of new/urgent items
```

---

## Quick Start

### Prerequisites
- Python 3.13+
- Node.js 18+ (for frontend)
- Google Cloud project with APIs enabled

### 1. Clone & Setup
```bash
git clone <your-fork-url>
cd gmail_agent

# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install Python dependencies
pip install --upgrade pip
pip install -r requirements.txt

# Install frontend dependencies
cd frontend && npm install && cd ..
```

### 2. Configure Environment
```bash
# Copy template and edit with your credentials
cp .env.example .env
nano .env  # Fill in ALL required values
```

**Required `.env` values:**
| Variable | Source |
|----------|--------|
| `GMAIL_OAUTH_CLIENT_ID` | Google Cloud Console → Credentials |
| `GMAIL_OAUTH_CLIENT_SECRET` | Google Cloud Console → Credentials |
| `GEMINI_API_KEY` | Google AI Studio → Get API Key |
| `ENCRYPTION_KEY` | Generate: `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `SECRET_KEY` | Generate: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `SETTINGS_API_KEY` | Generate: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |

### 3. Google Cloud Setup
1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create/select project → **APIs & Services** → **Enable APIs**:
   - Gmail API
   - Google Calendar API
   - Google Tasks API
3. **Credentials** → **Create Credentials** → **OAuth Client ID** (Desktop app)
4. Add redirect URI: `http://localhost:8080/auth/callback`
5. Download JSON → save as `credentials.json` in project root
6. (Optional) Repeat for personal account → `personal_credentials.json`

### 4. OAuth Authorization
```bash
# College account
python3 scripts/gmail_oauth.py

# Personal account (optional)
python3 scripts/personal_gmail_oauth.py
```
- Browser opens → authorize → paste callback URL back in terminal
- Tokens saved encrypted to `token.json` / `personal_token.json`

### 5. Initialize Database & Run Tests
```bash
# Initialize database
python3 -c "from backend.database import init_db; init_db()"

# Run full test suite (261 tests)
make test
# OR
pytest tests/ -v --tb=short
```

### 6. Start Application
```bash
# Development (backend + frontend)
make dev

# OR manually:
# Terminal 1: Backend
source .env && uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload

# Terminal 2: Frontend
cd frontend && npm run dev
```

**Access:**
- API: http://localhost:8000
- Dashboard: http://localhost:5173
- API Docs: http://localhost:8000/docs
- Health Check: http://localhost:8000/healthz

---

## Environment Configuration

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `GMAIL_OAUTH_CLIENT_ID` | ✅ | — | Google OAuth client ID |
| `GMAIL_OAUTH_CLIENT_SECRET` | ✅ | — | Google OAuth client secret |
| `GEMINI_API_KEY` | ✅ | — | Gemini API key for classification |
| `ENCRYPTION_KEY` | ✅ | — | 32-byte hex (AES-256 key) |
| `SECRET_KEY` | ✅ | — | JWT/session secret |
| `SETTINGS_API_KEY` | ✅ | — | API key for /api/settings |
| `DATABASE_URL` | ❌ | `sqlite:///./gmail_agent.db` | SQLAlchemy connection string |
| `DEBUG` | ❌ | `false` | Enable debug mode |
| `ENVIRONMENT` | ❌ | `production` | `development` or `production` |
| `SCHEDULER_POLL_INTERVAL_SECONDS` | ❌ | `60` | Email poll frequency |
| `DIGEST_SCHEDULE_HOUR` | ❌ | `9` | Daily digest hour (24h) |
| `DIGEST_SCHEDULE_MINUTE` | ❌ | `0` | Daily digest minute |
| `FRONTEND_URL` | ❌ | `http://localhost:5173` | CORS origin for frontend |

---

## API Reference

All endpoints require `X-API-Key` header (default: `demo-key` in dev, set `SETTINGS_API_KEY` in prod).

### Health & Monitoring
| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/healthz` | Public liveness probe (no auth) |
| `GET` | `/health` | Full health + circuit breaker status |

### Email Processing
| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/process-emails` | Fetch & classify new emails |
| `GET` | `/api/emails` | List emails (pagination, filters) |
| `GET` | `/api/emails/{id}` | Get email details |
| `POST` | `/api/test/classify` | Test classification on raw text |

### Companies & Opportunities
| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/companies` | List all companies |
| `POST` | `/api/companies` | Create/update company |
| `DELETE` | `/api/companies/{id}` | Delete company |
| `GET` | `/api/opportunities` | List opportunities |
| `POST` | `/api/opportunities` | Create opportunity |

### Deadlines & Reminders
| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/deadlines` | List upcoming deadlines |
| `POST` | `/api/deadlines` | Create deadline + calendar reminder |
| `DELETE` | `/api/deadlines/{id}` | Delete deadline + calendar event |

### Digest & Shortlists
| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/digest/preview` | Preview daily digest |
| `POST` | `/api/digest/send` | Trigger immediate digest |
| `POST` | `/api/shortlists/upload` | Upload Excel/CSV/PDF shortlist |

### Settings
| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/settings` | Get all settings (requires SETTINGS_API_KEY) |
| `POST` | `/api/settings` | Update settings |

---

## Testing

```bash
# All tests (261 passing)
make test

# Unit tests only
make test-unit

# Integration tests only
make test-integration

# With coverage report
make test-coverage

# Specific test files
pytest tests/test_scheduler.py -v          # Scheduler hardening (50 tests)
pytest tests/test_phase_g_e2e.py -v        # E2E integration (24 tests)
pytest tests/test_ai_engine.py -v          # AI classification
pytest tests/test_deadline_reminder_logic.py -v  # Deadline logic
```

### Test Categories
| Test File | Focus | Count |
|-----------|-------|-------|
| `test_scheduler.py` | APScheduler lease, retry, misfire recovery | 50 |
| `test_phase_g_e2e.py` | Shortlist parser, reminder scheduling, DLQ | 24 |
| `test_ai_engine.py` | Gemini + keyword classification | 18 |
| `test_deadline_reminder_logic.py` | Deadline parsing, reminder decisions | 48 |
| `test_database.py` | DB hardening, indexes, encryption, backup | 35 |
| `test_observability.py` | Logging, correlation IDs, circuit breakers | 30 |
| `test_api.py` | All REST endpoints | 56 |

---

## Deployment

### Docker (Recommended)
```bash
# Build
docker build -t gmail-agent:latest .

# Run (mount required files)
docker run -d \
  --name gmail-agent \
  --restart unless-stopped \
  -p 8000:8000 \
  -v $(pwd)/gmail_agent.db:/app/gmail_agent.db \
  -v $(pwd)/token.json:/app/token.json \
  -v $(pwd)/personal_token.json:/app/personal_token.json \
  -v $(pwd)/.enc_key:/app/.enc_key \
  -v $(pwd)/credentials.json:/app/credentials.json \
  -v $(pwd)/personal_credentials.json:/app/personal_credentials.json \
  -v $(pwd)/logs:/app/logs \
  -v $(pwd)/backups:/app/backups \
  --env-file .env \
  gmail-agent:latest
```

### Docker Compose
```bash
docker-compose up -d
```

### Systemd (Linux VMs)
```bash
sudo cp gmail-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable gmail-agent
sudo systemctl start gmail-agent
sudo systemctl status gmail-agent
```

### Supervisor (WSL2 / Lightweight)
```bash
sudo apt-get install supervisor
sudo cp supervisor.conf /etc/supervisor/conf.d/gmail-agent.conf
sudo supervisorctl reread && sudo supervisorctl update
sudo supervisorctl start gmail-agent
```

### Production Checklist
- [ ] Set `ENVIRONMENT=production` and `DEBUG=false`
- [ ] Use PostgreSQL (`DATABASE_URL=postgresql://...`)
- [ ] Configure reverse proxy (Nginx) with SSL
- [ ] Set up log rotation (`logrotate-gmail-agent`)
- [ ] Schedule automated backups (`make db-backup` via cron)
- [ ] Monitor `/health` endpoint with alerting

---

## Security

| Measure | Implementation |
|---------|----------------|
| **Secret Management** | `.env` gitignored; `.env.example` with placeholders only |
| **Token Encryption** | AES-256-CBC at rest (`.enc_key` generated on first run) |
| **Gmail Scopes** | Read-only (`gmail.readonly`, `calendar.events`, `tasks`) |
| **API Authentication** | API key required on all non-health endpoints |
| **Circuit Breakers** | Prevents cascade failures (Gemini, Gmail, Calendar, DB) |
| **Input Validation** | Pydantic models on all API inputs |
| **SQL Injection** | SQLAlchemy ORM (parameterized queries) |
| **CORS** | Restricted to `FRONTEND_URL` in production |

> ⚠️ **This is a student project** — not a production-hardened enterprise system. Review security posture before deploying to sensitive environments.

---

## Limitations & Known Issues

| Limitation | Impact | Mitigation |
|------------|--------|------------|
| **Gemini Free Tier Quota** | 20 requests/day on flash-lite | Keyword fallback handles overflow |
| **Single-process Scheduler** | Cannot scale horizontally | Lease mechanism prevents duplicates; run one instance |
| **SQLite Concurrency** | Write contention under load | Use PostgreSQL for production |
| **No Rate Limiting** | API vulnerable to abuse | Add Redis-backed rate limiter (planned) |
| **No API Versioning** | Breaking changes possible | Plan v1 prefix for stable release |
| **Personal OAuth Manual** | Requires separate script | Unified OAuth flow planned |

---

## Roadmap

| Version | Focus | Status |
|---------|-------|--------|
| **v0.9** | Deployment hardening, Docker fixes, CI/CD | 🔄 In Progress |
| **v1.0** | Production release: rate limiting, API v1, OpenAPI spec, comprehensive tests | 📋 Planned |
| **v1.1** | Multi-user support, webhook-based Gmail push, Slack/Discord notifications | 📋 Planned |
| **v1.2** | ML-based priority scoring, email thread tracking, mobile PWA | 💡 Ideas |

---

## Contributing

1. Fork the repository
2. Create a feature branch: `git checkout -b feature/amazing-feature`
3. Make changes with tests
4. Run test suite: `make test`
5. Submit a Pull Request

### Code Standards
- Type hints on all new functions
- Docstrings for public APIs
- Follow existing patterns in `backend/`, `shared/`
- Tests required for new features

---

## License

MIT License — see [LICENSE](LICENSE) for details.

---

## Acknowledgments

- Built for students navigating placement season
- Powered by Google APIs and Gemini AI
- Inspired by the need to never miss a deadline again 🎯

---

**Star this repo if it helped you land your dream placement!** ⭐