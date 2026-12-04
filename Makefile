# Gmail Agent - Developer Experience Makefile
# Phase B: Developer Experience (Makefile + CLI)
#
# Usage:
#   make setup       - Install dependencies, initialize database
#   make dev         - Start backend + frontend in development
#   make gmail-auth  - Run Gmail OAuth setup (interactive)
#   make gmail-auth-test - Test existing Gmail token
#   make twilio-test - Test Twilio/WhatsApp configuration
#   make test        - Run full test suite
#   make db-backup   - Create database backup
#   make db-restore  - Restore from latest backup
#   make logs        - Tail application logs
#   make shell       - Open interactive Python shell with app context
#   make check-env   - Check environment configuration
#   make db-shell    - Open SQLite CLI
#   make db-list-backups - List available backups

# ============================================================================
# Configuration
# ============================================================================

# Use bash for source command
SHELL := /bin/bash

# Project paths
PROJECT_ROOT := $(shell pwd)
BACKEND_DIR := $(PROJECT_ROOT)/backend
FRONTEND_DIR := $(PROJECT_ROOT)/frontend
SCRIPTS_DIR := $(PROJECT_ROOT)/scripts
VENV_DIR := $(PROJECT_ROOT)/.venv
BACKUP_DIR := $(PROJECT_ROOT)/backups
LOGS_DIR := $(PROJECT_ROOT)/logs

# Python and tools
PYTHON := $(VENV_DIR)/bin/python
PIP := $(VENV_DIR)/bin/pip
UVICORN := $(VENV_DIR)/bin/uvicorn
PYTEST := $(VENV_DIR)/bin/pytest

# Environment
ENV_FILE := $(PROJECT_ROOT)/.env
ENV_EXAMPLE := $(PROJECT_ROOT)/.env.example

# Colors for output
RED := \033[0;31m
GREEN := \033[0;32m
YELLOW := \033[1;33m
BLUE := \033[0;34m
NC := \033[0m  # No Color

# ============================================================================
# Helper Functions
# ============================================================================

# Check if .env exists
define check_env
	@if [ ! -f "$(ENV_FILE)" ]; then \
		echo "$(RED)Error: .env file not found!$(NC)"; \
		echo "Copy .env.example to .env and configure your credentials:"; \
		echo "  cp $(ENV_EXAMPLE) $(ENV_FILE)"; \
		echo "Then edit .env with your actual values."; \
		exit 1; \
	fi
endef

# Check if virtual environment exists
define check_venv
	@if [ ! -d "$(VENV_DIR)" ]; then \
		echo "$(RED)Error: Virtual environment not found!$(NC)"; \
		echo "Run 'make setup' first to create the environment."; \
		exit 1; \
	fi
endef

# Print section header
define print_header
	@printf '%b\n' "$(BLUE)==================================================$(NC)"
	@printf '%b\n' "$(BLUE)  $(1)$(NC)"
	@printf '%b\n' "$(BLUE)==================================================$(NC)"
endef

# Print success message
define print_success
	@printf '%b\n' "$(GREEN)✅  $(1)$(NC)"
endef

# Print warning message
define print_warning
	@printf '%b\n' "$(YELLOW)⚠️  $(1)$(NC)"
endef

# Print error message
define print_error
	@echo "$(RED)❌  $(1)$(NC)"
endef

# ============================================================================
# Main Targets
# ============================================================================

.PHONY: help setup dev gmail-auth gmail-auth-test twilio-test test db-backup db-restore db-shell db-list-backups logs shell check-env

# Default target - show help
help:
	@echo "$(BLUE)Gmail Agent - Developer Commands$(NC)"
	@echo ""
	@echo "$(YELLOW)Available targets:$(NC)"
	@echo "  $(GREEN)setup$(NC)          - Install dependencies, initialize database"
	@echo "  $(GREEN)dev$(NC)            - Start backend + frontend in development"
	@echo "  $(GREEN)gmail-auth$(NC)      - Run Gmail OAuth setup (interactive)"
	@echo "  $(GREEN)gmail-auth-test$(NC) - Test existing Gmail token"
	@echo "  $(GREEN)twilio-test$(NC)    - Test Twilio/WhatsApp configuration"
	@echo "  $(GREEN)test$(NC)           - Run full test suite"
	@echo "  $(GREEN)db-backup$(NC)      - Create database backup"
	@echo "  $(GREEN)db-restore$(NC)     - Restore from latest backup"
	@echo "  $(GREEN)logs$(NC)           - Tail application logs"
	@echo "  $(GREEN)shell$(NC)          - Open interactive Python shell with app context"
	@echo "  $(GREEN)check-env$(NC)      - Check environment configuration"
	@echo "  $(GREEN)db-shell$(NC)       - Open SQLite CLI on database"
	@echo "  $(GREEN)db-list-backups$(NC) - List available backups"
	@echo ""

# ------------------------------------------------------------
# setup: Install dependencies and initialize database
# ------------------------------------------------------------
setup: $(VENV_DIR)/bin/activate
	$(call print_header,Setting up Gmail Agent)
	$(call print_header,Installing Python dependencies)
	$(PIP) install --upgrade pip
	$(PIP) install -r $(PROJECT_ROOT)/requirements.txt
	$(call print_success,Python dependencies installed)

	$(call print_header,Installing frontend dependencies)
	cd $(FRONTEND_DIR) && npm install
	$(call print_success,Frontend dependencies installed)

	$(call print_header,Initializing database)
	$(PYTHON) -c "import sys; sys.path.insert(0, '$(BACKEND_DIR)'); from database import init_db; init_db(); print('Database initialized successfully')"
	$(call print_success,Database initialized)

	$(call print_header,Creating required directories)
	mkdir -p $(BACKUP_DIR) $(LOGS_DIR) $(PROJECT_ROOT)/data
	$(call print_success,Directories created)

	$(call print_header,Setup complete!)
	@echo ""
	@echo "Next steps:"
	@echo "  1. Configure .env if not done: cp .env.example .env"
	@echo "  2. Run Gmail OAuth: make gmail-auth"
	@echo "  3. Start development: make dev"
	@echo "  4. Run tests: make test"

$(VENV_DIR)/bin/activate:
	$(call print_header,Creating virtual environment)
	python3 -m venv $(VENV_DIR)
	$(call print_success,Virtual environment created)

# ------------------------------------------------------------
# dev: Start backend and frontend in development mode
# ------------------------------------------------------------
dev:
	$(call print_header,Starting Gmail Agent in development mode)
	$(call check_env)
	$(call check_venv)

	# Check if ports are available
	@echo "Checking ports..."
	@if lsof -i :8000 >/dev/null 2>&1; then \
		echo "$(YELLOW)⚠️  Port 8000 is already in use$(NC)"; \
	fi
	@if lsof -i :5173 >/dev/null 2>&1; then \
		echo "$(YELLOW)⚠️  Port 5173 is already in use$(NC)"; \
	fi

	@echo ""
	@echo "Starting backend on http://localhost:8000"
	@echo "Starting frontend on http://localhost:5173"
	@echo ""
	@echo "$(YELLOW)Press Ctrl+C to stop both servers$(NC)"
	@echo ""

	# Start backend in background
	cd $(PROJECT_ROOT) && source .env && $(UVICORN) backend.main:app --host 0.0.0.0 --port 8000 --reload &
	BACKEND_PID=$$!

	# Start frontend in background
	cd $(FRONTEND_DIR) && npm run dev &
	FRONTEND_PID=$$!

	# Trap Ctrl+C to kill both processes
	trap "kill $$BACKEND_PID $$FRONTEND_PID 2>/dev/null; echo ''; echo 'Servers stopped.'" INT

	# Wait for both processes
	wait $$BACKEND_PID $$FRONTEND_PID

# ------------------------------------------------------------
# gmail-auth: Run Gmail OAuth setup
# ------------------------------------------------------------
gmail-auth:
	$(call print_header,Gmail OAuth Setup)
	$(call check_env)
	$(call check_venv)

	@echo "Running interactive Gmail OAuth flow..."
	@echo "This will open a browser window for authorization."
	@echo ""

	cd $(PROJECT_ROOT) && source .env && $(PYTHON) $(SCRIPTS_DIR)/gmail_oauth.py

	@echo ""
	$(call print_success,Gmail OAuth setup complete!)
	@echo "You can now test the token with: make gmail-auth-test"

# Test existing token
gmail-auth-test:
	$(call print_header,Testing Gmail Token)
	$(call check_env)
	$(call check_venv)

	cd $(PROJECT_ROOT) && source .env && $(PYTHON) $(SCRIPTS_DIR)/gmail_oauth.py --test

# ------------------------------------------------------------
# twilio-test: Test Twilio/WhatsApp configuration
# ------------------------------------------------------------
twilio-test:
	$(call print_header,Testing Twilio/WhatsApp Configuration)
	$(call check_env)
	$(call check_venv)

	@echo "Checking Twilio credentials..."
	@if grep -q "TWILIO_ACCOUNT_SID" $(ENV_FILE) && grep -q "TWILIO_AUTH_TOKEN" $(ENV_FILE); then \
		echo "Twilio credentials found in .env"; \
	else \
		echo "$(YELLOW)⚠️  Twilio credentials not found in .env$(NC)"; \
		echo "Note: WhatsApp integration is currently on hold (Phase D)"; \
		echo "Notifications use Google Calendar/Tasks instead"; \
	fi

	@echo ""
	@echo "Testing Twilio API connectivity..."
	cd $(PROJECT_ROOT) && source .env && $(PYTHON) $(SCRIPTS_DIR)/twilio_test.py

	$(call print_success,Twilio test complete)

# ------------------------------------------------------------
# test: Run full test suite
# ------------------------------------------------------------
test:
	$(call print_header,Running Test Suite)
	$(call check_venv)

	@echo "Running all tests..."
	cd $(PROJECT_ROOT) && $(PYTEST) tests/ -v --tb=short

	@echo ""
	$(call print_success,Test suite complete)

# Run specific test categories
test-unit:
	$(call print_header,Running Unit Tests)
	$(call check_venv)
	cd $(PROJECT_ROOT) && $(PYTEST) tests/ -v -k "not integration" --tb=short

test-integration:
	$(call print_header,Running Integration Tests)
	$(call check_venv)
	cd $(PROJECT_ROOT) && $(PYTEST) tests/ -v -k "integration" --tb=short

test-coverage:
	$(call print_header,Running Tests with Coverage)
	$(call check_venv)
	cd $(PROJECT_ROOT) && $(PYTEST) tests/ --cov=backend --cov=scripts --cov-report=term-missing --cov-report=html

# ------------------------------------------------------------
# db-backup: Create database backup
# ------------------------------------------------------------
db-backup:
	$(call print_header,Creating Database Backup)
	$(call check_env)
	$(call check_venv)

	@echo "Creating backup with WAL checkpoint..."
	@cd $(PROJECT_ROOT) && source .env && $(PYTHON) -c "import sys; sys.path.insert(0, '.'); from backend.backup_service import create_backup; result = create_backup(); print(f'✅ Backup created: {result[\"filename\"]}'); print(f'   Path: {result[\"path\"]}'); print(f'   Size: {result[\"size_bytes\"]} bytes'); print(f'   Integrity: {result[\"integrity_check\"]}')"

	$(call print_success,Backup complete)

# ------------------------------------------------------------
# db-restore: Restore from latest backup
# ------------------------------------------------------------
db-restore:
	$(call print_header,Restoring Database from Backup)
	$(call check_env)
	$(call check_venv)

	@echo "Finding latest backup..."
	@cd $(PROJECT_ROOT) && source .env && $(PYTHON) $(SCRIPTS_DIR)/db_restore.py

	$(call print_success,Restore complete)

# ------------------------------------------------------------
# logs: Tail application logs
# ------------------------------------------------------------
logs:
	$(call print_header,Tailing Application Logs)
	$(call check_env)

	@echo "Tailing logs from $(LOGS_DIR)..."
	@echo "Press Ctrl+C to stop"
	@echo ""

	# Find the most recent log file
	LATEST_LOG=$$(ls -t $(LOGS_DIR)/*.log 2>/dev/null | head -1)
	if [ -z "$$LATEST_LOG" ]; then
		echo "$(YELLOW)No log files found in $(LOGS_DIR)$(NC)"
		echo "Start the application first with 'make dev'"
		exit 1
	fi

	tail -f $$LATEST_LOG

# ------------------------------------------------------------
# shell: Open interactive Python shell with app context
# ------------------------------------------------------------
shell:
	$(call print_header,Opening Interactive Python Shell)
	$(call check_env)
	$(call check_venv)

	@echo "Loading app context..."
	@echo "Available: db (session), models (Email, Company, etc.), services"
	@echo "Press Ctrl+D to exit"
	@echo ""

	@cd $(PROJECT_ROOT) && source .env && $(PYTHON) -c "import sys; sys.path.insert(0, '.'); from dotenv import load_dotenv; load_dotenv(); from backend.database import get_session, Email, Company, Opportunity, FailedEmail, Notification, SettingsModel, init_db; from backend.gmail_service import GmailService; from backend.google_calendar_service import GoogleCalendarService; from backend.google_tasks_service import GoogleTasksService; from scripts.gmail_oauth import load_token_encrypted; from shared.models import EmailStatus, EmailCategory, Priority; init_db(); db = get_session(); print('✅ Shell ready!'); print('Available variables:'); print('  db          - Database session'); print('  Email       - Email model'); print('  Company     - Company model'); print('  Opportunity - Opportunity model'); print('  FailedEmail - FailedEmail model'); print('  Notification - Notification model'); print('  SettingsModel - Settings model'); print('  GmailService - Gmail service'); print('  GoogleCalendarService - Calendar service'); print('  GoogleTasksService - Tasks service'); print('  load_token_encrypted - OAuth token loader'); import code; code.interact(local=locals(), banner='')"

# ------------------------------------------------------------
# check-env: Check environment configuration
# ------------------------------------------------------------
check-env:
	$(call print_header,Checking Environment Configuration)
	@if [ ! -f "$(ENV_FILE)" ]; then \
		echo "$(RED)❌ .env file not found$(NC)"; \
		echo "Run 'cp .env.example .env' and configure"; \
		exit 1; \
	fi
	@echo "$(GREEN)✅ .env file exists$(NC)"
	@echo ""
	@echo "Required variables:"
	@for var in GMAIL_OAUTH_CLIENT_ID GMAIL_OAUTH_CLIENT_SECRET GEMINI_API_KEY ENCRYPTION_KEY DATABASE_URL; do \
		if grep -q "^$$var=" $(ENV_FILE); then \
			val=$$(grep "^$$var=" $(ENV_FILE) | cut -d'=' -f2-); \
			if [ "$$var" = "GMAIL_OAUTH_CLIENT_SECRET" ] || [ "$$var" = "GEMINI_API_KEY" ] || [ "$$var" = "ENCRYPTION_KEY" ]; then \
				echo "  $$var: **** (hidden)"; \
			else \
				echo "  $$var: $$val"; \
			fi; \
		else \
			echo "  $(RED)❌ $$var: NOT SET$(NC)"; \
		fi; \
	done

# ------------------------------------------------------------
# db-shell: Open SQLite CLI on database
# ------------------------------------------------------------
db-shell:
	$(call print_header,Opening Database Shell)
	$(call check_env)
	@echo "Opening SQLite CLI for $(PROJECT_ROOT)/gmail_agent.db"
	@echo "Type '.tables' to list tables, '.schema' for schema"
	@sqlite3 $(PROJECT_ROOT)/gmail_agent.db

# ------------------------------------------------------------
# db-list-backups: List available backups
# ------------------------------------------------------------
db-list-backups:
	$(call print_header,Listing Available Backups)
	$(call check_env)
	$(call check_venv)
	@cd $(PROJECT_ROOT) && source .env && $(PYTHON) $(SCRIPTS_DIR)/db_list_backups.py
# ============================================================================
# Deployment Targets (Phase H)
# ============================================================================

docker-build: $(CHECK_VENV)
	$(call print_header,Building Docker Image)
	docker build -t gmail-agent:latest .

docker-run: $(CHECK_VENV)
	$(call print_header,Starting Gmail Agent Container)
	docker run -d \
		--name gmail-agent \
		--restart unless-stopped \
		-p 8000:8000 \
		-v $(shell pwd)/gmail_agent.db:/app/gmail_agent.db \
		-v $(shell pwd)/token.json:/app/token.json \
		-v $(shell pwd)/.enc_key:/app/.enc_key \
		-v $(shell pwd)/logs:/app/logs \
		-v $(shell pwd)/backups:/app/backups \
		--env-file .env \
		gmail-agent:latest

docker-stop:
	$(call print_header,Stopping Gmail Agent Container)
	docker stop gmail-agent || true
	docker rm gmail-agent || true

docker-clean: docker-stop
	$(call print_header,Cleaning Docker Resources)
	docker rmi gmail-agent:latest || true
	docker volume prune -f

deploy-supervisor: $(CHECK_VENV)
	$(call print_header,Deploying to Supervisor)
	sudo cp supervisor.conf /etc/supervisor/conf.d/gmail-agent.conf
	sudo supervisorctl reread
	sudo supervisorctl update
	sudo supervisorctl start gmail-agent gmail-agent-worker

deploy-systemd: $(CHECK_VENV)
	$(call print_header,Deploying to Systemd)
	sudo cp gmail-agent.service /etc/systemd/system/
	sudo systemctl daemon-reload
	sudo systemctl enable gmail-agent
	sudo systemctl start gmail-agent

check-deploy-ready:
	$(call print_header,Checking Deployment Readiness)
	@echo "🔍 Checking deployment prerequisites..."
	@test -f requirements.txt && echo "✓ requirements.txt found" || echo "✗ requirements.txt missing"
	@test -f .env.example && echo "✓ .env.example found" || echo "✗ .env.example missing"
	@test -f frontend/dist/index.html && echo "✓ Frontend built" || echo "✗ Frontend not built - run: cd frontend && npm run build"
	@echo ""
	@echo "Run 'make docker-build' or 'make deploy-systemd' to deploy."

.PHONY: docker-build docker-run docker-stop docker-clean deploy-supervisor deploy-systemd check-deploy-ready
