# Gmail Agent Deployment Guide

## Quick Start (Development)

```bash
# Clone and enter project
cd gmail_agent

# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install --upgrade pip
pip install -r requirements.txt

# Configure environment
cp .env.example .env
nano .env  # Fill in your credentials

# Initialize database
python3 -c "from backend.database import init_db; init_db()"

# Run application
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```

Access at: `http://localhost:8000`
API Documentation: `http://localhost:8000/docs`

---

## Deployment Audit

Before deploying to production, review [DEPLOYMENT_AUDIT.md](./DEPLOYMENT_AUDIT.md). It documents deployment considerations: scheduler ownership under multiple workers, OAuth credential mounting, Docker Compose configuration, and other operational items.

---

## Production Deployment Options

### Option 1: Docker (Recommended for Cloud)

```bash
# Build image
docker build -t gmail-agent:latest .

# Run container with required volumes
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

**Docker Compose:**
```bash
docker-compose up -d
```

### Option 2: Systemd (Linux VMs / Bare Metal)

```bash
# 1. Create service user
sudo adduser --system --no-create-home gmailagent

# 2. Copy project to production location
sudo mkdir -p /opt/gmail-agent
sudo cp -r backend shared scripts main.py requirements.txt .env* supervisor.conf /opt/gmail-agent/

# 3. Create required directories
sudo mkdir -p /opt/gmail-agent/logs /opt/gmail-agent/data /opt/gmail-agent/backups
sudo chown -R gmailagent:gmailagent /opt/gmail-agent

# 4. Create virtual environment and install dependencies
sudo -u gmailagent python3 -m venv /opt/gmail-agent/.venv
sudo -u gmailagent /opt/gmail-agent/.venv/bin/pip install -r /opt/gmail-agent/requirements.txt

# 5. Install systemd service
sudo cp gmail-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable gmail-agent
sudo systemctl start gmail-agent

# 6. Check status
sudo systemctl status gmail-agent
```

**Service file** (`gmail-agent.service`):
```ini
[Unit]
Description=Gmail Agent - AI Placement Mail Intelligence
After=network.target

[Service]
Type=simple
User=gmailagent
WorkingDirectory=/opt/gmail-agent
EnvironmentFile=/opt/gmail-agent/.env
ExecStart=/opt/gmail-agent/.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1
Restart=on-failure
RestartSec=5
StandardOutput=append:/opt/gmail-agent/logs/stdout.log
StandardError=append:/opt/gmail-agent/logs/stderr.log

# Security hardening
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=/opt/gmail-agent/logs /opt/gmail-agent/data /opt/gmail-agent/backups /opt/gmail-agent/gmail_agent.db

[Install]
WantedBy=multi-user.target
```

> **Important**: Use `--workers 1` (not 2) to avoid dual scheduler instances. The scheduler lease mechanism prevents duplicate jobs, but single-worker is simpler and avoids unnecessary complexity.

### Option 3: Supervisor (WSL2 / Lightweight)

```bash
# 1. Install supervisor
sudo apt-get update && sudo apt-get install -y supervisor

# 2. Create application user (optional)
sudo adduser --system --no-create-home gmailagent

# 3. Copy project
sudo mkdir -p /opt/gmail-agent
sudo cp -r backend shared scripts main.py requirements.txt .env* supervisor.conf /opt/gmail-agent/
sudo mkdir -p /opt/gmail-agent/logs /opt/gmail-agent/data /opt/gmail-agent/backups
sudo chown -R gmailagent:gmailagent /opt/gmail-agent

# 4. Setup virtual environment
sudo -u gmailagent python3 -m venv /opt/gmail-agent/.venv
sudo -u gmailagent /opt/gmail-agent/.venv/bin/pip install -r /opt/gmail-agent/requirements.txt

# 5. Configure supervisor
sudo cp supervisor.conf /etc/supervisor/conf.d/gmail-agent.conf

# 6. Start services
sudo supervisorctl reread
sudo supervisorctl update
sudo supervisorctl start gmail-agent
sudo supervisorctl status
```

**Supervisor config** (`supervisor.conf`):
```ini
[program:gmail-agent]
command=/opt/gmail-agent/.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1
directory=/opt/gmail-agent
user=gmailagent
autostart=true
autorestart=true
stopwaitsecs=30
stdout_logfile=/opt/gmail-agent/logs/stdout.log
stdout_logfile_maxbytes=10MB
stdout_logfile_backups=5
stderr_logfile=/opt/gmail-agent/logs/stderr.log
stderr_logfile_maxbytes=10MB
stderr_logfile_backups=5
environment=PYTHONUNBUFFERED="1",PYTHONDONTWRITEBYTECODE="1"

# Email processor worker (optional - for manual batch processing)
[program:gmail-agent-worker]
command=/opt/gmail-agent/.venv/bin/python scripts/email_processor.py
directory=/opt/gmail-agent
user=gmailagent
autostart=false
autorestart=true
startretries=3
stdout_logfile=/opt/gmail-agent/logs/worker.stdout.log
stderr_logfile=/opt/gmail-agent/logs/worker.stderr.log
```

---

## HTTPS with Nginx Reverse Proxy

```bash
# Install nginx
sudo apt-get install -y nginx

# Configure site
sudo nano /etc/nginx/sites-available/gmail-agent
```

```nginx
server {
    listen 80;
    server_name your-domain.com;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        
        # WebSocket support for SSE
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
```

```bash
# Enable site
sudo ln -s /etc/nginx/sites-available/gmail-agent /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx

# Add SSL with Let's Encrypt
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d your-domain.com
```

---

## Automated Database Backups

### Cron (Simple)
```bash
# Edit crontab for gmailagent user
sudo crontab -u gmailagent -e

# Daily at 2 AM
0 2 * * * cd /opt/gmail-agent && /opt/gmail-agent/.venv/bin/python scripts/db_list_backups.py > /dev/null 2>&1
```

### Systemd Timer (Robust)
```bash
# /etc/systemd/system/gmail-backup.service
[Unit]
Description=Gmail Agent Database Backup

[Service]
Type=oneshot
User=gmailagent
WorkingDirectory=/opt/gmail-agent
EnvironmentFile=/opt/gmail-agent/.env
ExecStart=/opt/gmail-agent/.venv/bin/python scripts/db_list_backups.py

# /etc/systemd/system/gmail-backup.timer
[Unit]
Description=Daily database backup timer

[Timer]
OnCalendar=*-*-* 02:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable gmail-backup.timer
sudo systemctl start gmail-backup.timer
```

---

## Scheduler Ownership: TTL Configuration

The scheduler uses a SQLite-based lease mechanism (`scheduler_ownership` table) to ensure exactly one APScheduler instance runs across multiple processes.

### Environment Variable

| Variable | Default | Description |
|----------|---------|-------------|
| `SCHEDULER_LEASE_TTL` | `30` | Lease TTL in seconds. Owner renews heartbeat every `TTL/2`. |

### Tradeoff Analysis

| TTL Value | Failover Time | Pros | Cons |
|-----------|---------------|------|------|
| **10-15s** | ~10-15s | Fast recovery after hard kill | Vulnerable to GC pauses, brief DB latency spikes |
| **30s (default)** | ~30s | Balanced; tolerant of typical GC pauses | 30s window where no scheduler runs after hard kill |
| **60-120s** | ~60-120s | Very resilient to pauses/latency | Long outage if owner dies; delayed failure detection |

### Recommendations

- **Development / Single-worker**: Keep default 30s or increase to 60s to avoid noise from laptop sleep/hibernate
- **Production (supervised, single host)**: 30s is a good balance — supervisor restarts crashed workers quickly
- **High-availability (multiple hosts)**: Consider 15s if fast failover is critical, but monitor for spurious lease theft

> **Note**: The heartbeat renewal runs every `TTL/2` seconds. A hard-killed owner (SIGKILL) stops renewing immediately. The lease becomes "stale" when `heartbeat_at < now() - TTL`. The next worker to call `claim_scheduler_lease()` will steal it. Worst-case failover = TTL + time until next claim attempt.

---

## Health Checks

| Endpoint | Auth Required | Description |
|----------|---------------|-------------|
| `GET /healthz` | No | Public liveness probe for load balancers |
| `GET /health` | X-API-Key header | Full circuit breaker status |

Example health response:
```json
{
  "status": "healthy",
  "service": "gmail-agent",
  "version": "0.1.0",
  "api_key_verified": true,
  "circuit_breakers": {
    "gemini": {"state": "closed", "failures": 0},
    "gmail": {"state": "closed", "failures": 0},
    "database": {"state": "closed", "failures": 0}
  }
}
```

---

## Log Rotation

Create `/etc/logrotate.d/gmail-agent`:

```bash
/opt/gmail-agent/logs/*.log {
    daily
    rotate 14
    compress
    delaycompress
    missingok
    notifempty
    create 0644 gmailagent gmailagent
}
```

---

## Troubleshooting

### Check Logs
```bash
# Systemd
sudo journalctl -u gmail-agent -n 100

# Supervisor
tail -f /opt/gmail-agent/logs/stdout.log
tail -f /opt/gmail-agent/logs/stderr.log

# Docker
docker logs gmail-agent -f
```

### Verify Services Running
```bash
# Systemd
sudo systemctl status gmail-agent

# Supervisor
supervisorctl status

# Docker
docker ps | grep gmail-agent
```

### Restart Service
```bash
# Systemd
sudo systemctl restart gmail-agent

# Supervisor
sudo supervisorctl restart gmail-agent

# Docker
docker restart gmail-agent
```

### Test OAuth Token
```bash
python3 test_oauth.py
```

### Run Test Suite
```bash
source .venv/bin/activate
pytest tests/ -v
```

---

## Production Checklist

- [ ] Set `ENVIRONMENT=production` and `DEBUG=false` in `.env`
- [ ] Generate strong `SECRET_KEY`, `SETTINGS_API_KEY`, `ENCRYPTION_KEY`
- [ ] Use PostgreSQL (`DATABASE_URL=postgresql://...`) for production
- [ ] Configure reverse proxy (Nginx) with SSL/TLS
- [ ] Set up log rotation
- [ ] Schedule automated database backups
- [ ] Monitor `/health` endpoint with alerting
- [ ] Ensure only ONE scheduler instance runs (`--workers 1`)
- [ ] Mount `credentials.json` and `personal_credentials.json` in Docker
- [ ] Review `DEPLOYMENT_AUDIT.md` for additional considerations