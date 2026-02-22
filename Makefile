SHELL := /bin/bash

COMPOSE_FILE := infra/docker-compose.yml
COMPOSE_DEV_FILE := infra/docker-compose.dev.yml
CONSTITUTION_DIR ?= ../hirewise-constitution
CONSTITUTION_COMPOSE_FILE := $(CONSTITUTION_DIR)/infra/docker-compose.yml
PYTHON_BIN ?= $(shell if [ -x .venv311/bin/python ]; then echo .venv311/bin/python; elif [ -x .venv/bin/python ]; then echo .venv/bin/python; elif [ -x venv/bin/python ]; then echo venv/bin/python; elif command -v python3 >/dev/null 2>&1; then echo python3; else echo python; fi)

.PHONY: help up up-dev test e2e down

help:
	@printf "Available targets:\n"
	@printf "  make up    - Start constitution + HireWise services with Docker Compose\n"
	@printf "  make up-dev - Start constitution + HireWise services with local dev overrides\n"
	@printf "  make test  - Run unit/integration tests\n"
	@printf "  make e2e   - Run Docker-backed E2E tests\n"
	@printf "  make down  - Stop constitution + HireWise services\n"

up:
	@if [ ! -f "$(CONSTITUTION_COMPOSE_FILE)" ]; then \
		echo "Missing constitution compose file: $(CONSTITUTION_COMPOSE_FILE)"; \
		echo "Set CONSTITUTION_DIR to your constitution repo path and retry."; \
		exit 1; \
	fi
	docker compose -f $(CONSTITUTION_COMPOSE_FILE) up --build -d
	docker compose -f $(COMPOSE_FILE) up --build -d

up-dev:
	@if [ ! -f "$(CONSTITUTION_COMPOSE_FILE)" ]; then \
		echo "Missing constitution compose file: $(CONSTITUTION_COMPOSE_FILE)"; \
		echo "Set CONSTITUTION_DIR to your constitution repo path and retry."; \
		exit 1; \
	fi
	docker compose -f $(CONSTITUTION_COMPOSE_FILE) up --build -d
	docker compose -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) up --build -d

test:
	$(PYTHON_BIN) -m pytest tests/

e2e:
	PYTHON_BIN="$(PYTHON_BIN)" ./scripts/run_e2e.sh

down:
	docker compose -f $(COMPOSE_FILE) down
	@if [ -f "$(CONSTITUTION_COMPOSE_FILE)" ]; then \
		docker compose -f $(CONSTITUTION_COMPOSE_FILE) down; \
	else \
		echo "Skipping constitution shutdown (file not found): $(CONSTITUTION_COMPOSE_FILE)"; \
	fi
