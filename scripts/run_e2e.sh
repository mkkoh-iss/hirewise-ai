#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/infra/docker-compose.yml"
COMPOSE_DEV_FILE="$ROOT_DIR/infra/docker-compose.dev.yml"
export API_AUTH_KEY="${API_AUTH_KEY:-local-e2e-api-key-0123456789abcdef}"

cleanup() {
  docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" down -v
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
PYTHON_BIN="${PYTHON_BIN:-}"
if [[ -z "$PYTHON_BIN" ]]; then
  if [[ -x "$ROOT_DIR/.venv311/bin/python" ]]; then
    PYTHON_BIN="$ROOT_DIR/.venv311/bin/python"
  elif [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
    PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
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

"$PYTHON_BIN" -m pytest tests/e2e

if [[ "${RUN_LIVE_OPENAI:-0}" == "1" ]]; then
  "$PYTHON_BIN" -m pytest tests/live
fi
