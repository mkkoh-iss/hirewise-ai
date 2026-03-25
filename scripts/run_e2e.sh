#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/infra/docker-compose.yml"
COMPOSE_DEV_FILE="$ROOT_DIR/infra/docker-compose.dev.yml"
export AXE_CORE_SOURCE_PATH="${AXE_CORE_SOURCE_PATH:-$ROOT_DIR/tests/e2e/vendor/axe.min.js}"
export BREAK_GLASS_API_AUTH_ENABLED="${BREAK_GLASS_API_AUTH_ENABLED:-true}"
export BREAK_GLASS_API_AUTH_KEY="${BREAK_GLASS_API_AUTH_KEY:-local-e2e-break-glass-api-key-0123456789abcdef}"
export INTERNAL_SERVICE_AUTH_TOKEN="${INTERNAL_SERVICE_AUTH_TOKEN:-default-internal-token}"
export OPENAI_API_KEY="${OPENAI_API_KEY:-}"
export APP_ENV="${APP_ENV:-local}"
export SECURITY_STRICT_MODE="${SECURITY_STRICT_MODE:-false}"
export CSRF_COOKIE_SECURE="${CSRF_COOKIE_SECURE:-false}"
export UI_REDESIGN_ENABLED="${UI_REDESIGN_ENABLED:-false}"
export UI_REDESIGN_SHADOW_ENABLED="${UI_REDESIGN_SHADOW_ENABLED:-true}"
export UI_REDESIGN_COHORT_PERCENT="${UI_REDESIGN_COHORT_PERCENT:-0}"

cleanup() {
  docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" down -v 2>/dev/null || true
}
trap cleanup EXIT

printf "Starting services with docker compose...\n"
docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" up -d --build

printf "Waiting for services to become healthy...\n"
start_time=$(date +%s)
timeout_secs=180
interval=3
ports=(8000)

while true; do
  ready=1
  for port in "${ports[@]}"; do
    if ! curl -fsS "http://localhost:${port}/health" >/dev/null 2>&1; then
      ready=0
      break
    fi
  done
  if [[ "$ready" -eq 1 ]]; then
    printf "All services are healthy.\n"
    break
  fi

  now=$(date +%s)
  if (( now - start_time > timeout_secs )); then
    printf "Timed out waiting for services.\n" >&2
    docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" logs --tail=50
    exit 1
  fi
  sleep "$interval"
done

export RUN_E2E=1
export RUN_E2E_UI_PLAYWRIGHT="${RUN_E2E_UI_PLAYWRIGHT:-0}"
mkdir -p "$ROOT_DIR/tests/e2e/artifacts/ui-responsive"

# ---------------------------------------------------------------------------
# Resolve Python – prefer uv, fall back to venv / system
# ---------------------------------------------------------------------------
if command -v uv >/dev/null 2>&1; then
  PYTEST="uv run --frozen pytest"
else
  PYTHON_BIN="${PYTHON_BIN:-}"
  if [[ -z "$PYTHON_BIN" ]]; then
    for candidate in "$ROOT_DIR/.venv/bin/python" "$ROOT_DIR/.venv311/bin/python" "$ROOT_DIR/venv/bin/python"; do
      if [[ -x "$candidate" ]]; then PYTHON_BIN="$candidate"; break; fi
    done
    if [[ -z "$PYTHON_BIN" ]]; then
      PYTHON_BIN="$(command -v python3 || command -v python || { printf "Python not found.\n" >&2; exit 1; })"
    fi
  fi
  PYTEST="$PYTHON_BIN -m pytest"
fi

$PYTEST tests/e2e

if [[ "${RUN_LIVE_OPENAI:-0}" == "1" ]]; then
  $PYTEST tests/live
fi
