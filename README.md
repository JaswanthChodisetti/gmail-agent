# Gmail Agent – AI Placement Mail Intelligence System

[![Python 3.13](https://img.shields.io/badge/python-3.13-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-green.svg)](https://fastapi.tiangolo.com)
[![Tests](https://github.com/jaswanth25/gmail-agent/actions/workflows/test.yml/badge.svg)](https://github.com/jaswanth25/gmail-agent/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

AI-powered Gmail monitoring system that identifies placement-related emails, classifies them with Gemini LLM, sends instant notifications via Google Calendar/Tasks, and provides a live React dashboard.

## What It Does

| Feature | Description |
|---------|-------------|
| **Gmail Monitoring** | Polls college + personal Gmail accounts every 60 seconds |
| **AI Classification** | Identifies placement drives, assessments, interview schedules via Gemini Flash Lite |
| **Deadline Tracking** | Extracts company names, deadlines, and priority from emails |
| **Google Calendar Integration** | Auto-adds upcoming deadlines as calendar events |
| **WhatsApp Notifications** | Sends real-time alerts for high-priority placement opportunities |
| **React Dashboard** | Live overview of placement activity, email intelligence, and deadline tracker |
| **Daily Digest** | Automated summary sent each morning at configurable time |

## Tech Stack

- **Backend**: Python 3.13, FastAPI, SQLAlchemy, APScheduler
- **AI**: Gemini API (gemini-3.5-flash-lite) with keyword fallback classifier
- **Database**: SQLite with encrypted sensitive fields
- **Frontend**: React 18, Tailwind CSS, Recharts, Vite
- **Notifications**: Google Calendar API, WhatsApp (Twilio Sandbox → Business Cloud ready)

## Quick Start

```bash
# Clone and enter project
cd gmail_agent

# Setup virtual environment
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Configure environment
cp .env.example .env
nano .env  # Fill in your secrets

# Run tests
pytest tests/ -v

# Initialize database
python -c "from backend.database import init_db; init_db()"

# Run application
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Access at `http://localhost:8000`

## Gmail OAuth Setup

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a new project or select existing
3. Enable **Gmail API**, **Calendar API**, **Tasks API**
4. Create **OAuth 2.0 credentials** (Desktop app type)
5. Add redirect URI: `http://localhost:8000/api/auth/google/callback`
6. Download credentials JSON → save as `credentials.json`
7. Run OAuth flow:

```bash
python scripts/gmail_oauth.py
```

8. Complete browser consent, paste callback URL into terminal

Repeat same flow for personal account using `scripts/personal_gmail_oauth.py`.

## WhatsApp Notification Setup (Optional)

### Option A: Twilio WhatsApp Sandbox (Recommended for testing)
1. Sign up at [Twilio Console](https://console.twilio.com/)
2. Navigate to **Try it Out → Send a WhatsApp Message**
3. Join sandbox by texting code shown in console
4. Set Twilio credentials in `.env`:

```bash
TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxx
TWILIO_AUTH_TOKEN=your_auth_token
TWILIO_WHATSAPP_NUMBER=+17372212163
TEST_WHATSAPP_NUMBER=+91XXXXXXXXXX
```

### Option B: Twilio WhatsApp Business Cloud API
Set after upgrading from sandbox:
```bash
TWILIO_WHATSAPP_FROM=twilio_number_in_e164
```

See full docs: [DEPLOY.md](./DEPLOY.md)

## API Endpoints

| Method | Path | Description | Auth |
|--------|------|-------------|------|
| `GET` | `/healthz` | Public health check | None |
| `GET` | `/health` | Full health + circuit breakers | X-API-Key |
| `GET` | `/api/emails` | List all emails | X-API-Key |
| `POST` | `/api/process-emails` | Fetch & classify emails | X-API-Key |
| `POST` | `/api/companies` | Create/update company | X-API-Key |
| `DELETE` | `/api/companies/{id}` | Delete company | X-API-Key |
| `POST` | `/api/deadlines` | Create reminder | X-API-Key |
| `GET` | `/api/digest/preview` | Preview daily digest | X-API-Key |
| `POST` | `/api/digest/send` | Trigger immediate digest | X-API-Key |
| `POST` | `/api/test/classify` | Test classification endpoint | X-API-Key |

All API routes require header `X-API-Key: <your_key>` (default: `demo-key` in dev).

## Project Structure

```
gmail_agent/
├── backend/
│   ├── main.py              # FastAPI application entry point
│   ├── api.py               # All API endpoints
│   ├── database.py          # SQLAlchemy models + session management
│   ├── scheduler.py         # APScheduler background jobs
│   ├── gmail_service.py     # Gmail API integration (college account)
│   ├── personal_gmail_service.py  # Personal Gmail account service
│   ├── google_calendar_service.py   # Calendar event creation
│   ├── whatsapp_service.py    # WhatsApp notification sender
│   └── shortlist_parser.py  # Excel/CSV/PDF parsing for recruiter shortlists
├── scripts/
│   ├── gmail_oauth.py       # Interactive OAuth token exchange
│   ├── email_processor.py   # CLI email processing pipeline
│   └── ai_engine.py         # Gemini classification engine
├── shared/
│   ├── models.py            # Pydantic schemas + SQLAlchemy models
│   ├── circuit_breaker.py   # Resilience pattern implementation
│   ├── correlation_id.py    # Request tracing middleware
│   └── logging_config.py    # Structured JSON logging setup
├── frontend/                # React + TypeScript dashboard
│   ├── src/pages/           # Overview, Emails, Companies, Deadlines, Settings
│   └── dist/                # Built production bundle
├── tests/                   # 150+ pytest test cases
│   ├── test_phase_g_e2e.py  # End-to-end integration tests
│   └── test_scheduler.py    # Scheduler hardening tests
├── backups/                 # Automated database backups
├── logs/                    # Application log files
├── Makefile                 # Developer convenience commands
├── docker-compose.yml       # Docker orchestration (optional)
├── supervisord.conf         # Linux process manager config
└── DEPLOY.md               # Production deployment guide
```

## Testing

```bash
# Run all tests
make test

# Run specific phase
pytest tests/test_phase_g_e2e.py -v
pytest tests/test_scheduler.py -v
pytest tests/test_ai_engine.py -v

# Run with coverage
pytest --cov=. --cov-report=term-missing tests/
```

## Deployment

### Docker (local/cloud)
```bash
docker build -t gmail-agent .
docker run -d --name gmail-agent -p 8000:8000 --env-file .env gmail-agent
```

### Supervisor (Linux servers / WSL2)
```bash
sudo apt-get install supervisor
sudo cp supervisor.conf /etc/supervisor/conf.d/gmail-agent.conf
sudo supervisorctl reread && sudo supervisorctl update
sudo supervisorctl start gmail-agent
```

### Systemd (production Linux VMs)
```bash
sudo cp gmail-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable gmail-agent
sudo systemctl start gmail-agent
```

Full guides: see [DEPLOY.md](./DEPLOY.md)

## Security Notes

- **Never commit** `.env`, `credentials.json`, or `token.json` to git (blocked by `.gitignore`)
- Gmail scope is read-only (`gmail.readonly`) — no email modifications possible
- All tokens are encrypted at rest with AES-256-CBC using the key from `.enc_key`
- API key authentication required on all dashboard endpoints
- Circuit breakers prevent cascading failures if external APIs are down
- See [Phase E Report](./PHASE_E_REPORT.md) for detailed security audit findings

## Roadmap Status

| Phase | Name | Status | Tests |
|-------|------|--------|-------|
| 1 | Architecture & Environment | ✅ Complete | — |
| 2 | FastAPI Backend & Database | ✅ Complete | — |
| 3 | Gmail OAuth & Email Retrieval | ✅ Complete | — |
| 4 | AI Classification Engine | ✅ Complete | — |
| 5 | WhatsApp Notifications | ✅ Complete | — |
| 6 | Deadline Tracking & Daily Digest | ✅ Complete | — |
| 7 | React Dashboard | ✅ Complete | — |
| 8 | Integration & Testing | ✅ Complete | 38 |
| 8A | Observability | ✅ Complete | 55 |
| 8B | Scheduler Hardening | ✅ Complete | 105 |
| 8C | Database Hardening | ✅ Complete | 126 |
| 8D | End-to-End Integration | ✅ Complete | 150 |
| **H** | **Deployment & Monitoring** | 🔄 In Progress | — |
| I | Documentation & Release | ⬜ Pending | — |

---

Built with ❤️ for students chasing placements. Good luck! 🎯
