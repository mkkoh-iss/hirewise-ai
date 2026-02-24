#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONSTITUTION_DIR="${CONSTITUTION_DIR:-$ROOT_DIR/../hirewise-constitution}"

if [[ ! -d "$CONSTITUTION_DIR" ]]; then
  echo "Constitution repo not found at: $CONSTITUTION_DIR" >&2
  echo "Set CONSTITUTION_DIR to the hirewise-constitution path and retry." >&2
  exit 1
fi

resolve_python_bin() {
  if [[ -n "${PYTHON_BIN:-}" ]]; then
    if [[ "$PYTHON_BIN" = */* ]]; then
      if [[ "$PYTHON_BIN" = /* ]]; then
        printf "%s" "$PYTHON_BIN"
      else
        printf "%s" "$ROOT_DIR/$PYTHON_BIN"
      fi
    else
      printf "%s" "$PYTHON_BIN"
    fi
    return
  fi
  if [[ -x "$CONSTITUTION_DIR/.venv/bin/python" ]]; then
    printf "%s" "$CONSTITUTION_DIR/.venv/bin/python"
    return
  fi
  if [[ -x "$ROOT_DIR/.venv311/bin/python" ]]; then
    printf "%s" "$ROOT_DIR/.venv311/bin/python"
    return
  fi
  if command -v python3 >/dev/null 2>&1; then
    printf "%s" "python3"
    return
  fi
  if command -v python >/dev/null 2>&1; then
    printf "%s" "python"
    return
  fi
  echo "Python interpreter not found. Set PYTHON_BIN and retry." >&2
  exit 1
}

resolve_db_path() {
  local raw_path="${1:-${CONSTITUTION_DB_PATH:-$CONSTITUTION_DIR/data/constitution.db}}"
  if [[ "$raw_path" = /* ]]; then
    printf "%s" "$raw_path"
    return
  fi
  printf "%s" "$CONSTITUTION_DIR/$raw_path"
}

DB_PATH="$(resolve_db_path "${1:-}")"
PY_BIN="$(resolve_python_bin)"

mkdir -p "$(dirname "$DB_PATH")"
rm -f "$DB_PATH" "$DB_PATH-wal" "$DB_PATH-shm"

(
  cd "$CONSTITUTION_DIR"
  CONSTITUTION_DB_PATH="$DB_PATH" "$PY_BIN" - <<'PY'
import os

from shared.crypto import ensure_keypair
from shared.db import init_db
from services.constitution_api.storage import PRIVATE_KEY_PATH, PUBLIC_KEY_PATH, ensure_db_projection

init_db()
ensure_db_projection()
ensure_keypair(PRIVATE_KEY_PATH, PUBLIC_KEY_PATH)
print(f"Initialized constitution DB at {os.environ['CONSTITUTION_DB_PATH']}")
PY
)

echo "Reset complete: $DB_PATH"
