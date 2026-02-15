SHELL := /bin/bash

COMPOSE_FILE := infra/docker-compose.yml
COMPOSE_DEV_FILE := infra/docker-compose.dev.yml
PYTHON_BIN ?= $(shell if [ -x .venv311/bin/python ]; then echo .venv311/bin/python; elif [ -x .venv/bin/python ]; then echo .venv/bin/python; elif [ -x venv/bin/python ]; then echo venv/bin/python; elif command -v python3 >/dev/null 2>&1; then echo python3; else echo python; fi)

.PHONY: help up up-dev test e2e down

help:
	@printf "Available targets:\n"
	@printf "  make up    - Start all services with Docker Compose\n"
	@printf "  make up-dev - Start services with local insecure dev overrides\n"
	@printf "  make test  - Run unit/integration tests\n"
	@printf "  make e2e   - Run Docker-backed E2E tests\n"
	@printf "  make down  - Stop services\n"

up:
	docker compose -f $(COMPOSE_FILE) up --build -d

up-dev:
	docker compose -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) up --build -d

test:
	$(PYTHON_BIN) -m pytest tests/

e2e:
	PYTHON_BIN="$(PYTHON_BIN)" ./scripts/run_e2e.sh

down:
	docker compose -f $(COMPOSE_FILE) down
