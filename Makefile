SHELL := /bin/bash

COMPOSE_FILE := infra/docker-compose.yml
COMPOSE_DEV_FILE := infra/docker-compose.dev.yml
CONSTITUTION_DIR ?= ../hirewise-constitution
CONSTITUTION_COMPOSE_FILE := $(CONSTITUTION_DIR)/infra/docker-compose.yml
AI_COMPOSE_PROJECT ?= hirewise_ai
CONSTITUTION_COMPOSE_PROJECT ?= hirewise_constitution
LEGACY_COMPOSE_PROJECT ?= infra
SHARED_NETWORK_NAME ?= hirewise_shared
WAIT_RETRIES ?= 90
WAIT_SLEEP_SECONDS ?= 2
CONSTITUTION_READY_URL ?= http://127.0.0.1:8101/constitution/current
SSE_READY_URL ?= http://127.0.0.1:8102/health
ORCHESTRATOR_READY_URL ?= http://127.0.0.1:8000/api/admin/constitution/versions
PYTHON_BIN ?= $(shell if [ -x .venv311/bin/python ]; then echo .venv311/bin/python; elif [ -x .venv/bin/python ]; then echo .venv/bin/python; elif [ -x venv/bin/python ]; then echo venv/bin/python; elif command -v python3 >/dev/null 2>&1; then echo python3; else echo python; fi)
PYTHON_REQUIRED_MAJOR ?= 3
PYTHON_REQUIRED_MINOR ?= 11

.PHONY: help up up-dev check-python test e2e down reset-orchestrator-db reset-constitution-db seed-dev-data bootstrap-dev-data

help:
	@printf "Available targets:\n"
	@printf "  make up    - Start constitution + HireWise services with Docker Compose\n"
	@printf "  make up-dev - Start constitution + HireWise services with local dev overrides\n"
	@printf "  make check-python - Verify local Python runtime is supported\n"
	@printf "  make test  - Run unit/integration tests\n"
	@printf "  make e2e   - Run Docker-backed E2E tests\n"
	@printf "  make reset-orchestrator-db - Recreate orchestrator SQLite schema\n"
	@printf "  make reset-constitution-db - Recreate constitution SQLite schema\n"
	@printf "  make seed-dev-data - Insert deterministic local seed data\n"
	@printf "  make bootstrap-dev-data - Reset orchestrator DB and seed local fixtures\n"
	@printf "  make down  - Stop constitution + HireWise services\n"

check-python:
	@$(PYTHON_BIN) -c "import sys; actual = sys.version_info[:2]; expected = ($(PYTHON_REQUIRED_MAJOR), $(PYTHON_REQUIRED_MINOR)); print(f'Python runtime OK: {sys.version.split()[0]} ({sys.executable})') if actual == expected else sys.exit(f'Unsupported Python {sys.version.split()[0]}. Expected {expected[0]}.{expected[1]}.x')"

up:
	@if [ ! -f "$(CONSTITUTION_COMPOSE_FILE)" ]; then \
		echo "Missing constitution compose file: $(CONSTITUTION_COMPOSE_FILE)"; \
		echo "Set CONSTITUTION_DIR to your constitution repo path and retry."; \
		exit 1; \
	fi
	@docker network inspect $(SHARED_NETWORK_NAME) >/dev/null 2>&1 || docker network create $(SHARED_NETWORK_NAME) >/dev/null
	@docker compose -p $(LEGACY_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down >/dev/null 2>&1 || true
	@docker compose -p $(LEGACY_COMPOSE_PROJECT) -f $(CONSTITUTION_COMPOSE_FILE) down >/dev/null 2>&1 || true
	docker compose -p $(CONSTITUTION_COMPOSE_PROJECT) -f $(CONSTITUTION_COMPOSE_FILE) up --build -d
	docker compose -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) up --build -d
	@echo "Waiting for constitution API readiness..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		if curl -fsS --max-time 3 "$(CONSTITUTION_READY_URL)" >/dev/null 2>&1; then \
			echo "Constitution API is ready."; \
			break; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "Constitution API did not become ready in time."; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done
	@echo "Waiting for SSE readiness..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		if curl -fsS --max-time 3 "$(SSE_READY_URL)" >/dev/null 2>&1; then \
			echo "SSE is ready."; \
			break; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "SSE did not become ready in time."; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done
	@echo "Waiting for orchestrator readiness..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		if curl -fsS --max-time 3 "$(ORCHESTRATOR_READY_URL)" >/dev/null 2>&1; then \
			echo "Orchestrator is ready."; \
			break; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "Orchestrator did not become ready in time."; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done

up-dev:
	@if [ ! -f "$(CONSTITUTION_COMPOSE_FILE)" ]; then \
		echo "Missing constitution compose file: $(CONSTITUTION_COMPOSE_FILE)"; \
		echo "Set CONSTITUTION_DIR to your constitution repo path and retry."; \
		exit 1; \
	fi
	@docker network inspect $(SHARED_NETWORK_NAME) >/dev/null 2>&1 || docker network create $(SHARED_NETWORK_NAME) >/dev/null
	@docker compose -p $(LEGACY_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down >/dev/null 2>&1 || true
	@docker compose -p $(LEGACY_COMPOSE_PROJECT) -f $(CONSTITUTION_COMPOSE_FILE) down >/dev/null 2>&1 || true
	docker compose -p $(CONSTITUTION_COMPOSE_PROJECT) -f $(CONSTITUTION_COMPOSE_FILE) up --build -d
	docker compose -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) up --build -d
	@echo "Waiting for constitution API readiness..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		if curl -fsS --max-time 3 "$(CONSTITUTION_READY_URL)" >/dev/null 2>&1; then \
			echo "Constitution API is ready."; \
			break; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "Constitution API did not become ready in time."; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done
	@echo "Waiting for SSE readiness..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		if curl -fsS --max-time 3 "$(SSE_READY_URL)" >/dev/null 2>&1; then \
			echo "SSE is ready."; \
			break; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "SSE did not become ready in time."; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done
	@echo "Waiting for orchestrator readiness..."
	@for attempt in $$(seq 1 $(WAIT_RETRIES)); do \
		if curl -fsS --max-time 3 "$(ORCHESTRATOR_READY_URL)" >/dev/null 2>&1; then \
			echo "Orchestrator is ready."; \
			break; \
		fi; \
		if [ "$$attempt" -eq "$(WAIT_RETRIES)" ]; then \
			echo "Orchestrator did not become ready in time."; \
			exit 1; \
		fi; \
		sleep $(WAIT_SLEEP_SECONDS); \
	done

test:
	@$(MAKE) check-python
	$(PYTHON_BIN) -m pytest tests/

e2e:
	PYTHON_BIN="$(PYTHON_BIN)" ./scripts/run_e2e.sh

reset-orchestrator-db: check-python
	PYTHON_BIN="$(PYTHON_BIN)" ./scripts/reset_orchestrator_db.sh

reset-constitution-db: check-python
	PYTHON_BIN="$(PYTHON_BIN)" CONSTITUTION_DIR="$(CONSTITUTION_DIR)" ./scripts/reset_constitution_db.sh

seed-dev-data: check-python
	PYTHON_BIN="$(PYTHON_BIN)" ./scripts/seed_dev_data.py

bootstrap-dev-data: reset-orchestrator-db seed-dev-data

down:
	@if [ ! -f "$(CONSTITUTION_COMPOSE_FILE)" ]; then \
		echo "Missing constitution compose file: $(CONSTITUTION_COMPOSE_FILE)"; \
		echo "Set CONSTITUTION_DIR to your constitution repo path and retry."; \
		exit 1; \
	fi
	docker compose -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down
	docker compose -p $(CONSTITUTION_COMPOSE_PROJECT) -f $(CONSTITUTION_COMPOSE_FILE) down
	@docker compose -p $(LEGACY_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down >/dev/null 2>&1 || true
	@docker compose -p $(LEGACY_COMPOSE_PROJECT) -f $(CONSTITUTION_COMPOSE_FILE) down >/dev/null 2>&1 || true
