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
export ORCHESTRATOR_URL="${ORCHESTRATOR_URL:-http://localhost:8000}"
export RUN_E2E_UI_PLAYWRIGHT=1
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

# ---------------------------------------------------------------------------
# Resolve Python – prefer uv (CI provides it), fall back to venv / system
# ---------------------------------------------------------------------------
if command -v uv >/dev/null 2>&1; then
  PY="uv run --frozen python"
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
  PY="$PYTHON_BIN"
  PYTEST="$PYTHON_BIN -m pytest"
fi

# ---------------------------------------------------------------------------
# Phase 1 – Unit / contract UI tests (no docker needed)
# ---------------------------------------------------------------------------
printf "=== Phase 1: UI unit & contract tests ===\n"
$PYTEST -q \
  tests/test_ui_contract_manifest.py \
  tests/test_ui_pipeline.py \
  tests/test_ui_pagination.py \
  tests/test_ui_telemetry.py

# ---------------------------------------------------------------------------
# Phase 2 – Spin up stack and run Playwright browser tests
# ---------------------------------------------------------------------------
printf "\n=== Phase 2: Docker compose + Playwright E2E ===\n"
docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" up -d --build

printf "Waiting for orchestrator health endpoint...\n"
start_time=$(date +%s)
timeout_secs=240
interval=3
while true; do
  if curl -fsS "$ORCHESTRATOR_URL/health" >/dev/null 2>&1; then
    break
  fi
  now=$(date +%s)
  if (( now - start_time > timeout_secs )); then
    printf "Timed out waiting for orchestrator readiness.\n" >&2
    docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" logs --tail=50
    exit 1
  fi
  sleep "$interval"
done

mkdir -p "$ROOT_DIR/tests/e2e/artifacts/ui-responsive"

printf "Running Playwright keyboard/accessibility/responsive quality gates...\n"
$PYTEST -q \
  tests/e2e/test_ui_playwright_flows.py \
  tests/e2e/test_ui_accessibility_playwright.py \
  tests/e2e/test_ui_keyboard_playwright.py \
  tests/e2e/test_ui_responsive_playwright.py
