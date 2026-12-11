# Deployment Audit — Gmail Placement Agent

**Status:** Draft  
**Date:** 2026-12-11  
**Scope:** Audit of Docker deployment path, reconciled against current working tree.

> **Note:** This project no longer contains Twilio/WhatsApp notification code (removed 2026-12-10). Findings from the pre-removal audit are restated here with their current status.

---

## Findings Register

| # | Finding | Severity | Status |
|---|---------|----------|--------|
| 1 | Docker runs `--workers 2`; each process spins up its own APScheduler with in-memory job lock | High | **LIVE** — see §2 |
| 2 | `credentials.json` not mounted into container; required for OAuth re-auth path | Medium | **LIVE** — see §3 |
| 3 | `docker-compose.yml` `secrets:` block is inert/misleading (file secrets not mounted to app paths) | Low | **LIVE** — see §4 |

---

## 1. Dual Scheduler Under `--workers 2` (LIVE)

### Mechanism
- **Dockerfile:77** — `CMD ["uvicorn", "main:app", ..., "--workers", "2"]`
- Each uvicorn worker imports `main:app`. `main.py` sets `app = FastAPI(..., lifespan=lifespan)`; the `lifespan` calls `start_scheduler()` on startup.
- With `--workers 2`, **two independent processes each start an APScheduler `AsyncIOScheduler`** against the **same** `SQLAlchemyJobStore` (`backend/scheduler.py`, `poll_gmail` + `daily_digest` in `TASK_REGISTRY`).
- The overlap guard is an **in-process dict**: `_job_status_store: dict[str, str] = {}` — "In-memory lock: job_id -> running/idle". It cannot be shared across workers.

### Impact (Post-Twilio Removal)
The pre-removal concern was duplicate WhatsApp notifications. That specific failure is gone. Residual hazards:
1. **Duplicate Gmail polling** — `poll_gmail_service()` runs in both workers on each 60s tick → two concurrent fetches of the same messages and two `process_batch` runs.
2. **Double digest** — `send_daily_digest()` runs in both workers at scheduled time. Currently a placeholder (`TODO: implement actual digest sending`), so only redundant work today; becomes real duplicate-notification bug when implemented.
3. **SQLite write contention** — both workers issue write transactions to same `gmail_agent.db`. APScheduler's `SQLAlchemyJobStore` plus email inserts can hit "database is locked".

> **Note:** Data is not corrupted by #1 — email processor dedupes on `gmail_message_id`, so re-processed batch is a no-op on inserts. Cost is redundant API calls, redundant digest work, and lock contention.

### Recommended Remediation (Pick One)

**Preferred — Single scheduler, N web workers:**
- Set `--workers 1` in Dockerfile for all-in-one container (app is small; one worker is fine at this scale), **OR**
- Split scheduler out: one container/service running scheduler, and `--workers N` web-only processes that skip `start_scheduler()` (gate behind `SCHEDULER_ENABLED=true` env var).

**If keeping multiple workers:**
- Move overlap guard to shared store (e.g., Redis service in `docker-compose.yml`), or
- Make job claim a single atomic DB `UPDATE ... WHERE status='pending'` that both workers serialize on.

This aligns with the "always-on host" gap tracked in project memory: scheduler needs a single, reliably-running owner; `--workers 2` currently gives it two.

---

## 2. `credentials.json` Not Mounted (LIVE)

### Mechanism
- `backend/gmail_service.py:34` — `CREDENTIALS_PATH = os.getenv("GMAIL_CREDENTIALS_PATH", "./credentials.json")`. App expects it at `/app/credentials.json` inside container.
- `docker-compose.yml` `volumes:` mounts: `gmail_agent_data:/app/data`, `..._backups:/app/backups`, `..._logs:/app/logs`, `./gmail_agent.db`, `./token.json`, `./.enc_key`. **No `./credentials.json` bind mount.**
- `credentials.json` appears only in non-standard `secrets:` block, which does not place the file where the app reads it.

### Impact — Narrowed
Runtime Gmail API calls are authenticated via **encrypted `token.json`** (`token.json` + `.enc_key`, both mounted). Steady-state polling works without `credentials.json`.

`credentials.json` is only required on **OAuth bootstrap / re-login path**: when no valid stored token exists, `gmail_service.py:64` checks `os.path.exists(CREDENTIALS_PATH)` and prompts user to download OAuth credentials if absent.

A container that can't re-auth will be stuck once its token can't be refreshed.

### Recommended Remediation
Add bind mount for host `credentials.json` into container:
```yaml
volumes:
  - ./credentials.json:/app/credentials.json:ro   # OAuth client JSON (read-only)
  - ./token.json:/app/token.json:rw               # already present
  - ./.enc_key:/app/.enc_key:rw                   # already present
```

> **Note:** Re-auth inside a container is awkward — interactive OAuth flow is a host-side step via `scripts/gmail_oauth.py`. For production, prefer generating/refreshing the token on the host and mounting it read-write.

---

## 3. `docker-compose.yml` `secrets:` Block Is Inert/Misleading (LIVE, Hygiene)

`docker-compose.yml` declares a `secrets:` section using file-based secrets (`.env`, `token.json`, `.enc_key`, `credentials.json`, `gmail_agent.db`). Three problems:

1. **File secrets not mounted to app paths.** A file-based secret named `.env` is published under `/run/secrets/.env`; the app loads config via `env_file: .env` and bind mounts. Nothing in the app reads `/run/secrets/`.
2. **These are not secrets.** `gmail_agent.db` is mutable application data and `.env` is a config file — putting them in `secrets:` is conceptually wrong (secrets are immutable, sensitive material).
3. **Net effect: block is decorative.** Real injection happens through `env_file:` + `volumes:`.

### Recommended Remediation
Drop the `secrets:` block and rely on `env_file` + `volumes` (with `credentials.json` mount from §2). Keep actual secret values in `.env` (gitignored) and pass them via `env_file`; don't model the DB as a secret.

---

## 4. Deployment Prerequisites (Current, Twilio-Free)

Secrets/config the app needs (from `backend/` + `.env.example`; **do not commit real values**):

| Variable | Description |
|----------|-------------|
| `GMAIL_OAUTH_CLIENT_ID` / `GMAIL_OAUTH_CLIENT_SECRET` | Google OAuth credentials |
| `GMAIL_REDIRECT_URI` | OAuth redirect URI |
| `credentials.json` | OAuth client JSON (host-side) |
| `token.json` + `.enc_key` | Encrypted OAuth tokens (valid, mounted) |
| `GEMINI_API_KEY` | Classifier API key (keyword fallback if absent/`PERMISSION_DENIED`) |
| `ENCRYPTION_KEY` | 32-byte base64 — encrypts at-rest settings |
| `SETTINGS_API_KEY` | X-API-Key auth (local dev uses `demo-key`) |
| `DATABASE_URL` | Default `sqlite:///./gmail_agent.db` |

Volumes required at runtime:
- `gmail_agent.db`, `token.json`, `.enc_key`
- `credentials.json` (for re-auth path, per §2)
- `data/`, `backups/`, `logs/` directories

---

## 5. Verification Commands (Safe — No Deploy, No Real Notifications)

```bash
# 1. Confirm app imports + routes register (in-process, no network calls)
python3 -c "from backend.main import app; print('routes:', len(app.routes))"

# 2. Run reminder + scheduler + acceptance suites (all mocked; no real Calendar/Events)
python3 -m pytest tests/test_deadline_reminder_logic.py \
                  tests/test_scheduler.py \
                  tests/test_phase_i_acceptance.py -q

# 3. Static: confirm no Twilio dependency/refs remain
grep -rniE "twilio|whatsapp" requirements.txt Dockerfile docker-compose.yml Makefile && echo "FOUND" || echo "clean"
```

**Reminder delivery is now Google-side only:** `create_reminder_event` sets `reminders.useDefault=false` with `popup` + `email` + `dialog` overrides at `advance_minutes` (`backend/google_calendar_service.py:99-110`), so a deadline reminder reaches the account's inbox even with no device open. Tests assert these overrides and assert **no** app-side `Notification` row is created.

---

## 6. Out of Scope / Not Changed

No code was modified by this audit — only this document. Applying §1 (scheduler single-owner), §2 (credentials mount), or §3 (secrets-block cleanup) are follow-ups that each need their own review and, for §2/§3, changes to `docker-compose.yml` and `Dockerfile`. Nothing here deploys, commits, touches OAuth credentials, or modifies Git state.