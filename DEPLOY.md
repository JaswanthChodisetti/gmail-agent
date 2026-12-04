# Gmail Agent Deployment Guide (WSL2 / Local Linux)

## Quick Start (Recommended for Development)

```bash
cd /home/Jaswanth25/gmail_agent
source .venv/bin/activate
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Access at: `http://localhost:8000` or `http://0.0.0.0:8000`

---

## Production: Supervisor Process Manager

### Step 1: Install Supervisor

```bash
sudo apt-get update
sudo apt-get install -y supervisor
```

### Step 2: Setup Application Directory

```bash
# Create application user (optional but recommended)
sudo adduser --system --no-create-home gmailagent

# Copy project to production location
sudo mkdir -p /opt/gmail-agent
sudo cp -r backend shared scripts main.py requirements.txt .env* .claude supervisor.conf /opt/gmail-agent/

# Create required directories
sudo mkdir -p /opt/gmail-agent/logs /opt/gmail-agent/data /opt/gmail-agent/backups
sudo chown -R gmailagent:gmailagent /opt/gmail-agent
```

### Step 3: Configure Environment

```bash
# Set your secrets in production env file
sudo nano /opt/gmail-agent/.env.production  # or use sudo visudo if needed

# Update supervisor config to use production env
# Edit: sudo nano /etc/supervisor/conf.d/gmail-agent.conf
```

Create `/etc/supervisor/conf.d/gmail-agent.conf`:

```ini
[program:gmail-agent]
command=/opt/gmail-agent/.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000 --workers 2
directory=/opt/gmail-agent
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

[program:gmail-agent-worker]
command=/opt/gmail-agent/.venv/bin/python scripts/email_processor.py
directory=/opt/gmail-agent
autostart=true
autorestart=true
startretries=3
stdout_logfile=/opt/gmail-agent/logs/worker.stdout.log
stdout_logfile_maxbytes=10MB
stderr_logfile=/opt/gmail-agent/logs/worker.stderr.log
stderr_logfile_maxbytes=10MB
```

### Step 4: Setup Virtual Environment

```bash
sudo /opt/gmail-agent/.venv/bin/pip install -r /opt/gmail-agent/requirements.txt
```

### Step 5: Enable and Start

```bash
# Reload supervisor configuration
sudo supervisorctl reread
sudo supervisorctl update

# Start services
sudo supervisorctl start gmail-agent
sudo supervisorctl start gmail-agent-worker

# Check status
sudo supervisorctl status
```

### Monitoring

```bash
# View logs
sudo tail -f /opt/gmail-agent/logs/stdout.log
sudo tail -f /opt/gmail-agent/logs/stderr.log

# Restart after changes
sudo supervisorctl restart gmail-agent

# Stop all services
sudo supervisorctl stop gmail-agent gmail-agent-worker
```

---

## HTTPS with Nginx Reverse Proxy (Optional)

```bash
# Install nginx
sudo apt-get install -y nginx

# Configure nginx
sudo nano /etc/nginx/sites-available/gmail-agent
```

Add this config to `/etc/nginx/sites-available/gmail-agent`:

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

## Cron Job: Database Backup Automation

```bash
# Edit crontab
crontab -e
```

Add this line to backup daily at 2 AM:

```cron
0 2 * * * cd /home/Jaswanth25/gmail_agent && /home/Jaswanth25/gmail_agent/.venv/bin/python scripts/db_list_backups.py > /dev/null 2>&1
```

Or use systemd timer instead of cron:

```ini
# /etc/systemd/system/gmail-backup.timer
[Unit]
Description=Daily database backup

[Timer]
OnCalendar=*-*-* 02:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl enable gmail-backup.timer
sudo systemctl start gmail-backup.timer
```

---

## Health Checks

The application exposes two health endpoints:

| Endpoint | Auth Required | Description |
|----------|---------------|-------------|
| `GET /healthz` | No | Public check for load balancers |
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
    "twilio": {"state": "closed", "failures": 0},
    "database": {"state": "closed", "failures": 0}
  }
}
```

---

## Troubleshooting

### Check logs
```bash
sudo journalctl -u gmail-agent -n 100
tail -f /opt/gmail-agent/logs/stdout.log
tail -f /opt/gmail-agent/logs/stderr.log
```

### Verify services running
```bash
supervisorctl status
ps aux | grep uvicorn
```

### Restart service
```bash
sudo supervisorctl restart gmail-agent
sudo systemctl reload nginx  # if using nginx
```

### Test OAuth token
```bash
python3 test_oauth.py
```

### Run test suite
```bash
source .venv/bin/activate
pytest tests/ -v
```