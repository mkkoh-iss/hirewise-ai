SHELL := /bin/bash

COMPOSE_FILE := infra/docker-compose.yml
COMPOSE_DEV_FILE := infra/docker-compose.dev.yml
COMPOSE_PROD_FILE := infra/docker-compose.prod.yml
PYTHON_BIN ?= $(shell if [ -x .venv311/bin/python ]; then echo .venv311/bin/python; elif [ -x .venv/bin/python ]; then echo .venv/bin/python; elif [ -x venv/bin/python ]; then echo venv/bin/python; elif command -v python3 >/dev/null 2>&1; then echo python3; else echo python; fi)

.PHONY: help up up-dev up-prod test e2e down down-dev down-prod logs ps

help:
	@printf "Available targets:\n"
	@printf "  make up        - Start all services (base config only)\n"
	@printf "  make up-dev    - Start services with development overrides\n"
	@printf "  make up-prod   - Start services with production overrides\n"
	@printf "  make test      - Run unit/integration tests\n"
	@printf "  make e2e       - Run Docker-backed E2E tests\n"
	@printf "  make down      - Stop services (base config)\n"
	@printf "  make down-dev  - Stop services (dev config)\n"
	@printf "  make down-prod - Stop services (prod config)\n"
	@printf "  make logs      - Show service logs\n"
	@printf "  make ps        - Show running services\n"

up:
	docker compose --env-file .env -f $(COMPOSE_FILE) up --build -d

up-dev:
	docker compose --env-file .env -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) up --build -d

up-prod:
	docker compose --env-file .env -f $(COMPOSE_FILE) -f $(COMPOSE_PROD_FILE) up --build -d

test:
	$(PYTHON_BIN) -m pytest tests/

e2e:
	PYTHON_BIN="$(PYTHON_BIN)" ./scripts/run_e2e.sh

down:
	docker compose --env-file .env -f $(COMPOSE_FILE) down

down-dev:
	docker compose --env-file .env -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) down

down-prod:
	docker compose --env-file .env -f $(COMPOSE_FILE) -f $(COMPOSE_PROD_FILE) down

logs:
	docker compose --env-file .env -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) logs -f

ps:
	docker compose --env-file .env -f $(COMPOSE_FILE) -f $(COMPOSE_DEV_FILE) ps
