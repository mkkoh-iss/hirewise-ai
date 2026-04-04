#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/infra/docker-compose.yml"
COMPOSE_DEV_FILE="$ROOT_DIR/infra/docker-compose.dev.yml"
ENV_FILE="${ENV_FILE:-$ROOT_DIR/.env}"
export AXE_CORE_SOURCE_PATH="${AXE_CORE_SOURCE_PATH:-$ROOT_DIR/tests/e2e/vendor/axe.min.js}"
export BREAK_GLASS_API_AUTH_ENABLED="${BREAK_GLASS_API_AUTH_ENABLED:-true}"
export BREAK_GLASS_API_AUTH_KEY="${BREAK_GLASS_API_AUTH_KEY:-local-e2e-break-glass-api-key-0123456789abcdef}"
export API_AUTH_KEY="${API_AUTH_KEY:-local-e2e-api-key-0123456789abcdef}"
export APP_ENV="${APP_ENV:-local}"
export SECURITY_STRICT_MODE="${SECURITY_STRICT_MODE:-false}"
export CSRF_COOKIE_SECURE="${CSRF_COOKIE_SECURE:-false}"
export UI_REDESIGN_ENABLED="${UI_REDESIGN_ENABLED:-false}"
export UI_REDESIGN_SHADOW_ENABLED="${UI_REDESIGN_SHADOW_ENABLED:-true}"
export UI_REDESIGN_COHORT_PERCENT="${UI_REDESIGN_COHORT_PERCENT:-0}"

compose_env_file_args=()
if [[ -f "$ENV_FILE" ]]; then
  compose_env_file_args=(--env-file "$ENV_FILE")
fi

cleanup() {
  # Baseline command (without optional env-file):
  # docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" down -v
  docker compose "${compose_env_file_args[@]}" -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" down -v
}
trap cleanup EXIT

printf "Starting services with docker compose...\n"
# Baseline command (without optional env-file):
# docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" up -d --build
docker compose "${compose_env_file_args[@]}" -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" up -d --build

printf "Waiting for services to become healthy...\n"
start_time=$(date +%s)
timeout_secs=180
interval=3
ports=(8000)

while true; do
  ready=1
  for port in "${ports[@]}"; do
    if ! curl -fsS "http://localhost:${port}/health" >/dev/null; then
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
    exit 1
  fi
  sleep "$interval"
done

export RUN_E2E=1
export RUN_E2E_UI_PLAYWRIGHT="${RUN_E2E_UI_PLAYWRIGHT:-0}"
mkdir -p "$ROOT_DIR/tests/e2e/artifacts/ui-responsive"
PYTHON_BIN="${PYTHON_BIN:-}"
if [[ -z "$PYTHON_BIN" ]]; then
  if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
    PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
  elif [[ -x "$ROOT_DIR/.venv311/bin/python" ]]; then
    PYTHON_BIN="$ROOT_DIR/.venv311/bin/python"
  elif [[ -x "$ROOT_DIR/venv/bin/python" ]]; then
    PYTHON_BIN="$ROOT_DIR/venv/bin/python"
  elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="python"
  else
    printf "Python interpreter not found. Set PYTHON_BIN to override.\n" >&2
    exit 1
  fi
fi

pytest_targets=("$@")
if [[ "${#pytest_targets[@]}" -eq 0 ]]; then
  pytest_targets=(tests/e2e)
fi

"$PYTHON_BIN" -m pytest "${pytest_targets[@]}"

if [[ "${RUN_LIVE_OPENAI:-0}" == "1" ]]; then
  "$PYTHON_BIN" -m pytest tests/live
fi
