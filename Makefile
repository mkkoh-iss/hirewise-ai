SHELL := /bin/bash

COMPOSE_FILE := infra/docker-compose.yml
COMPOSE_DEV_FILE := infra/docker-compose.dev.yml
AI_COMPOSE_PROJECT ?= hirewise_ai
LEGACY_COMPOSE_PROJECT ?= infra
SHARED_NETWORK_NAME ?= hirewise_shared
WAIT_RETRIES ?= 90
WAIT_SLEEP_SECONDS ?= 2
ORCHESTRATOR_READY_URL ?= http://127.0.0.1:8000/health
SSE_INTERNAL_READY_URL ?= http://sse:8102/health
UV_BIN ?= $(shell command -v uv 2>/dev/null || echo uv)
UV_SYNC_ARGS ?= --frozen --all-extras --group dev
PYTHON_BIN ?= $(CURDIR)/.venv/bin/python
BOOTSTRAP_PYTHON ?= $(shell if command -v python3 >/dev/null 2>&1; then echo python3; elif command -v python >/dev/null 2>&1; then echo python; else echo python3; fi)
ENV_FILE ?= .env
COMPOSE_ENV_FILE_FLAG := $(if $(wildcard $(ENV_FILE)),--env-file $(ENV_FILE),)
PYTHON_REQUIRED_MAJOR ?= 3
PYTHON_REQUIRED_MINOR ?= 11

.PHONY: help sync preflight-compose-env up up-dev check-python test e2e ui-screening-regression down reset-orchestrator-db seed-dev-data bootstrap-dev-data scoring-drift-check

help:
	@printf "Available targets:\n"
	@printf "  make sync  - Create/update the project .venv from uv.lock\n"
	@printf "  make up    - Start HireWise services with Docker Compose\n"
	@printf "  make up-dev - Start HireWise services with local dev overrides\n"
	@printf "  make check-python - Verify local Python runtime is supported\n"
	@printf "  make test  - Run unit/integration tests\n"
	@printf "  make e2e   - Run Docker-backed E2E tests\n"
	@printf "  make ui-screening-regression - Run the UI screening workflow regression via Playwright\n"
	@printf "  make reset-orchestrator-db - Recreate orchestrator SQLite schema\n"
	@printf "  make seed-dev-data - Insert deterministic local seed data\n"
	@printf "  make bootstrap-dev-data - Reset orchestrator DB and seed local fixtures\n"
	@printf "  make scoring-drift-check - Run weekly scoring drift checks and open incidents on breach\n"
	@printf "  make down  - Stop HireWise services\n"

sync:
	@$(UV_BIN) sync $(UV_SYNC_ARGS)

preflight-compose-env:
	@$(BOOTSTRAP_PYTHON) ./scripts/validate_compose_env.py --env-file $(ENV_FILE)

check-python:
	@$(UV_BIN) run --frozen python -c "import sys; actual = sys.version_info[:2]; expected = ($(PYTHON_REQUIRED_MAJOR), $(PYTHON_REQUIRED_MINOR)); print(f'Python runtime OK: {sys.version.split()[0]} ({sys.executable})') if actual == expected else sys.exit(f'Unsupported Python {sys.version.split()[0]}. Expected {expected[0]}.{expected[1]}.x')"

up:
	@$(MAKE) preflight-compose-env
	@docker compose -p $(LEGACY_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down >/dev/null 2>&1 || true
	docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) up --build -d
	@sleep 2
	@echo "Waiting for SSE container health..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		container_id="$$(docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) ps -q sse 2>/dev/null)"; \
		if [ -n "$$container_id" ]; then \
			container_health=$$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$$container_id" 2>/dev/null || true); \
			if [ "$$container_health" = "healthy" ]; then \
				echo "SSE container is healthy."; \
				break; \
			fi; \
			if [ "$$container_health" = "unhealthy" ] || [ "$$container_health" = "exited" ] || [ "$$container_health" = "dead" ]; then \
				echo "SSE became $$container_health during startup."; \
				docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) ps; \
				docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) logs --tail=120 sse; \
				exit 1; \
			fi; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "SSE did not become ready in time."; \
			docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) ps; \
			docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) logs --tail=120 sse; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done
	@echo "Waiting for orchestrator readiness..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		if $(BOOTSTRAP_PYTHON) -c "import urllib.request; urllib.request.urlopen('$(ORCHESTRATOR_READY_URL)', timeout=3).read()" >/dev/null 2>&1; then \
			echo "Orchestrator is ready."; \
			break; \
		fi; \
		container_id="$$(docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) ps -q orchestrator 2>/dev/null)"; \
		if [ -n "$$container_id" ]; then \
			container_health=$$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$$container_id" 2>/dev/null || true); \
			if [ "$$container_health" = "unhealthy" ] || [ "$$container_health" = "exited" ] || [ "$$container_health" = "dead" ]; then \
				echo "Orchestrator became $$container_health during startup."; \
				docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) ps; \
				docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) logs --tail=120 orchestrator; \
				exit 1; \
			fi; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "Orchestrator did not become ready in time."; \
			docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) ps; \
			docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) logs --tail=120 orchestrator; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done
	@echo "Verifying orchestrator can reach SSE on the Docker network..."
	@if ! docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) exec -T orchestrator python -c "import urllib.request; urllib.request.urlopen('$(SSE_INTERNAL_READY_URL)', timeout=3).read()" >/dev/null 2>&1; then \
		echo "Orchestrator cannot reach SSE on the Docker network."; \
		docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) ps; \
		docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) logs --tail=120 sse; \
		docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) logs --tail=120 orchestrator; \
		exit 1; \
	fi

up-dev:
	@$(MAKE) preflight-compose-env
	@docker compose -p $(LEGACY_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down >/dev/null 2>&1 || true
	docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) up --build -d
	@sleep 2
	@echo "Waiting for SSE container health..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		container_id="$$(docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) ps -q sse 2>/dev/null)"; \
		if [ -n "$$container_id" ]; then \
			container_health=$$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$$container_id" 2>/dev/null || true); \
			if [ "$$container_health" = "healthy" ]; then \
				echo "SSE container is healthy."; \
				break; \
			fi; \
			if [ "$$container_health" = "unhealthy" ] || [ "$$container_health" = "exited" ] || [ "$$container_health" = "dead" ]; then \
				echo "SSE became $$container_health during startup."; \
				docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) ps; \
				docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) logs --tail=120 sse; \
				exit 1; \
			fi; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "SSE did not become ready in time."; \
			docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) ps; \
			docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) logs --tail=120 sse; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done
	@echo "Waiting for orchestrator readiness..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		if $(BOOTSTRAP_PYTHON) -c "import urllib.request; urllib.request.urlopen('$(ORCHESTRATOR_READY_URL)', timeout=3).read()" >/dev/null 2>&1; then \
			echo "Orchestrator is ready."; \
			break; \
		fi; \
		container_id="$$(docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) ps -q orchestrator 2>/dev/null)"; \
		if [ -n "$$container_id" ]; then \
			container_health=$$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$$container_id" 2>/dev/null || true); \
			if [ "$$container_health" = "unhealthy" ] || [ "$$container_health" = "exited" ] || [ "$$container_health" = "dead" ]; then \
				echo "Orchestrator became $$container_health during startup."; \
				docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) ps; \
				docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) logs --tail=120 orchestrator; \
				exit 1; \
			fi; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "Orchestrator did not become ready in time."; \
			docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) ps; \
			docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) logs --tail=120 orchestrator; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done
	@echo "Verifying orchestrator can reach SSE on the Docker network..."
	@if ! docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) exec -T orchestrator python -c "import urllib.request; urllib.request.urlopen('$(SSE_INTERNAL_READY_URL)', timeout=3).read()" >/dev/null 2>&1; then \
		echo "Orchestrator cannot reach SSE on the Docker network."; \
		docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) ps; \
		docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) logs --tail=120 sse; \
		docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) logs --tail=120 orchestrator; \
		exit 1; \
	fi

test:
	@$(MAKE) sync
	@$(MAKE) check-python
	$(UV_BIN) run --frozen pytest tests/

e2e:
	@$(MAKE) sync
	PYTHON_BIN="$(PYTHON_BIN)" ./scripts/run_e2e.sh

ui-screening-regression: sync
	RUN_E2E_UI_PLAYWRIGHT=1 PYTHON_BIN="$(PYTHON_BIN)" ./scripts/run_e2e.sh tests/e2e/test_ui_screening_workflow_playwright.py

reset-orchestrator-db: sync check-python
	PYTHON_BIN="$(PYTHON_BIN)" ./scripts/reset_orchestrator_db.sh

seed-dev-data: sync check-python
	PYTHON_BIN="$(PYTHON_BIN)" ./scripts/seed_dev_data.py

bootstrap-dev-data: reset-orchestrator-db seed-dev-data

scoring-drift-check: sync check-python
	$(UV_BIN) run --frozen python ./scripts/run_scoring_drift_checks.py --db orchestrator.db

down:
	docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down
	@docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(LEGACY_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down >/dev/null 2>&1 || true
