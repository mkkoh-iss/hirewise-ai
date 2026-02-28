#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export AXE_CORE_SOURCE_PATH="${AXE_CORE_SOURCE_PATH:-$ROOT_DIR/tests/e2e/vendor/axe.min.js}"
export RUN_E2E_UI_PLAYWRIGHT="${RUN_E2E_UI_PLAYWRIGHT:-1}"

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

if [[ "$RUN_E2E_UI_PLAYWRIGHT" != "1" ]]; then
  printf "RUN_E2E_UI_PLAYWRIGHT must be 1 for cutover preflight.\n" >&2
  exit 1
fi

printf "[1/3] Running targeted UI contract + regression suites...\n"
"$PYTHON_BIN" -m pytest -q \
  tests/test_ui_contract_manifest.py \
  tests/test_ui_pipeline.py \
  tests/test_ui_pagination.py \
  tests/test_ui_telemetry.py \
  tests/test_ui_constitution_workflows.py \
  tests/test_ui_telemetry_step_registry.py \
  tests/test_ui_axe_source_loading.py

printf "[2/3] Running mandatory browser UI gates (axe + keyboard + responsive)...\n"
"$PYTHON_BIN" -m pytest -q \
  tests/e2e/test_ui_playwright_flows.py \
  tests/e2e/test_ui_accessibility_playwright.py \
  tests/e2e/test_ui_keyboard_playwright.py \
  tests/e2e/test_ui_responsive_playwright.py

printf "[3/3] Running full repository regression...\n"
"$PYTHON_BIN" -m pytest -q

cat <<'RUNBOOK'
Cutover toggle values:
  UI_REDESIGN_ENABLED=true
  UI_REDESIGN_SHADOW_ENABLED=true
  UI_REDESIGN_COHORT_PERCENT=100

Immediate rollback toggle values:
  UI_REDESIGN_ENABLED=false
  UI_REDESIGN_SHADOW_ENABLED=false
  UI_REDESIGN_COHORT_PERCENT=0
RUNBOOK
