# Deploy Gmail Agent to Multiple Targets

This skill provides deployment commands and guidance for the Gmail Agent project.

## Usage

```
/deploy-gmail-agent <platform>
```

Where `<platform>` is: `docker`, `systemd`, `railway`, `render`, or `fly`

## Platforms

### Docker (Recommended for local/Cloud)

```bash
# Build and run
docker build -t gmail-agent:latest .
docker run -d \
  --name gmail-agent \
  --restart unless-stopped \
  -p 8000:8000 \
  -v $(pwd)/gmail_agent.db:/app/gmail_agent.db \
  -v $(pwd)/token.json:/app/token.json \
  -v $(pwd)/.enc_key:/app/.enc_key \
  -v $(pwd)/logs:/app/logs \
  -v $(pwd)/backups:/app/backups \
  --env-file .env \
  gmail-agent:latest

# With docker-compose
docker-compose up -d
```

### Systemd (Linux server)

```bash
# Install
sudo cp gmail-agent.service /etc/systemd/system/
sudo useradd -r -s /bin/false gmailagent
sudo mkdir -p /opt/gmail-agent
sudo chown gmailagent:gmailagent /opt/gmail-agent

# Copy files
sudo cp -r . /opt/gmail-agent/
sudo chmod +x /opt/gmail-agent/main.py

# Configure environment
sudo cp .env.example /opt/gmail-agent/.env
sudo nano /opt/gmail-agent/.env  # Set your secrets

# Set proper permissions
sudo chown -R gmailagent:gmailagent /opt/gmail-agent

# Enable and start
sudo systemctl daemon-reload
sudo systemctl enable gmail-agent
sudo systemctl start gmail-agent

# Check status
sudo systemctl status gmail-agent
```

### Railway

```bash
# Install Railway CLI
npm install -g @railway/cli

# Login
railway login

# Initialize project
railway init

# Set environment variables
railway variables set ENVIRONMENT=production
railway variables set DATABASE_URL=$(railway link --id database)

# Deploy
railway up
```

### Render

```bash
# Create render.yaml
# Or use the Render dashboard:
# 1. Create new Web Service
# 2. Build command: docker build -t gmail-agent .
# 3. Start command: docker run -p 8000:8000 -e ENV_FILE=/etc/secrets/.env gmail-agent
# 4. Set environment variables in dashboard
```

### Fly.io

```bash
# Install Fly CLI
curl -L https://fly.io/install.sh | sh

# Launch application
fly launch --name gmail-agent --image github.com/jaswanth25/gmail-agent

# Set secrets
fly secrets set GMAIL_OAUTH_CLIENT_ID=your_id
fly secrets set GMAIL_OAUTH_CLIENT_SECRET=your_secret
fly secrets set GEMINI_API_KEY=your_key
fly secrets set SETTINGS_API_KEY=your_api_key
fly secrets set ENCRYPTION_KEY=your_key

# Deploy
fly deploy
```

## Health Monitoring

The application exposes two health endpoints:

- **Public health check**: `GET /healthz` (no auth required)
- **Full health check**: `GET /health` (requires X-API-Key header)

### Health response from /health:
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

## Backup Strategy

```bash
# Manual backup
make db-backup

# Automated backup with cron
0 2 * * * cd /opt/gmail-agent && /opt/gmail-agent/.venv/bin/python scripts/db_list_backups.py > /dev/null 2>&1

# Restore from backup
make db-restore BACKUP_FILE=gmail_agent_20240101_020000.db.gz
```

## SSL/TLS Termination

For production deployments with HTTPS, use a reverse proxy:

### Nginx configuration:
```nginx
server {
    listen 80;
    server_name your-domain.com;
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name your-domain.com;

    ssl_certificate /etc/letsencrypt/live/your-domain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/your-domain.com/privkey.pem;

    location / {
        proxy_pass http://localhost:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

## Log Rotation

```bash
# Create /etc/logrotate.d/gmail-agent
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