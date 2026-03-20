#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/infra/docker-compose.yml"
COMPOSE_DEV_FILE="$ROOT_DIR/infra/docker-compose.dev.yml"
export AXE_CORE_SOURCE_PATH="${AXE_CORE_SOURCE_PATH:-$ROOT_DIR/tests/e2e/vendor/axe.min.js}"
export BREAK_GLASS_API_AUTH_ENABLED="${BREAK_GLASS_API_AUTH_ENABLED:-true}"
export BREAK_GLASS_API_AUTH_KEY="${BREAK_GLASS_API_AUTH_KEY:-local-e2e-break-glass-api-key-0123456789abcdef}"
export INTERNAL_SERVICE_AUTH_TOKEN="${INTERNAL_SERVICE_AUTH_TOKEN:-ci-internal-auth-token}"
export ORCHESTRATOR_URL="${ORCHESTRATOR_URL:-http://localhost:8000}"
export RUN_E2E_UI_PLAYWRIGHT=1
export APP_ENV="${APP_ENV:-local}"
export SECURITY_STRICT_MODE="${SECURITY_STRICT_MODE:-false}"
export OPENAI_ANALYSIS_STRICT="${OPENAI_ANALYSIS_STRICT:-false}"
export OPENAI_EXACT_MODEL_REQUIRED="${OPENAI_EXACT_MODEL_REQUIRED:-false}"
export CSRF_COOKIE_SECURE="${CSRF_COOKIE_SECURE:-false}"
export UI_REDESIGN_ENABLED="${UI_REDESIGN_ENABLED:-false}"
export UI_REDESIGN_SHADOW_ENABLED="${UI_REDESIGN_SHADOW_ENABLED:-true}"
export UI_REDESIGN_COHORT_PERCENT="${UI_REDESIGN_COHORT_PERCENT:-0}"
export PLAYWRIGHT_SKIP_BROWSER_INSTALL="${PLAYWRIGHT_SKIP_BROWSER_INSTALL:-false}"

cleanup() {
  docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" down -v
}
trap cleanup EXIT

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

printf "Running UI contract/unit regression suites...\n"
"$PYTHON_BIN" -m pytest -q \
  tests/test_ui_contract_manifest.py \
  tests/test_ui_pipeline.py \
  tests/test_ui_pagination.py \
  tests/test_ui_telemetry.py \
  tests/test_ui_telemetry_step_registry.py \
  tests/test_ui_axe_source_loading.py

printf "Starting services with docker compose for browser gates...\n"
docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" up -d --build

printf "Waiting for orchestrator health endpoint...\n"
start_time=$(date +%s)
timeout_secs=240
interval=3
while true; do
  if curl -fsS "$ORCHESTRATOR_URL/health" >/dev/null; then
    break
  fi
  now=$(date +%s)
  if (( now - start_time > timeout_secs )); then
    printf "Timed out waiting for orchestrator readiness.\n" >&2
    exit 1
  fi
  sleep "$interval"
done

mkdir -p "$ROOT_DIR/tests/e2e/artifacts/ui-responsive"

if [[ "$PLAYWRIGHT_SKIP_BROWSER_INSTALL" != "true" ]]; then
  printf "Ensuring Playwright Chromium is installed...\n"
  "$PYTHON_BIN" -m playwright install chromium
fi

printf "Running Playwright keyboard/accessibility/responsive quality gates...\n"
"$PYTHON_BIN" -m pytest -q \
  tests/e2e/test_ui_playwright_flows.py \
  tests/e2e/test_ui_accessibility_playwright.py \
  tests/e2e/test_ui_keyboard_playwright.py \
  tests/e2e/test_ui_responsive_playwright.py
