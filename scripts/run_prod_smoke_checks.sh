#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
ENV_FILE="${ENV_FILE:-.env.ci.prod}"
COMPOSE_FILE="${COMPOSE_FILE:-infra/docker-compose.yml}"
COMPOSE_PROD_FILE="${COMPOSE_PROD_FILE:-infra/docker-compose.prod.yml}"

if [[ ! -f "$ENV_FILE" ]]; then
  printf 'Env file not found: %s\n' "$ENV_FILE" >&2
  exit 1
fi

get_env() {
  local key="$1"
  local value
  value="$(grep -E "^${key}=" "$ENV_FILE" | tail -n 1 | cut -d= -f2-)"
  if [[ -z "$value" ]]; then
    printf 'Missing required env key: %s\n' "$key" >&2
    exit 1
  fi
  printf '%s' "$value"
}

status_code() {
  local output_file
  output_file="$(mktemp)"
  local http_code
  http_code="$(curl -sS -o "$output_file" -w '%{http_code}' "$@" || true)"
  rm -f "$output_file"
  printf '%s' "$http_code"
}

assert_status() {
  local label="$1"
  local expected="$2"
  local actual="$3"
  if [[ "$actual" != "$expected" ]]; then
    printf '%s expected HTTP %s but got %s\n' "$label" "$expected" "$actual" >&2
    exit 1
  fi
}

API_KEY="$(get_env BREAK_GLASS_API_AUTH_KEY)"
UI_USERNAME="$(get_env BREAK_GLASS_UI_BASIC_AUTH_USERNAME)"
UI_PASSWORD="$(get_env BREAK_GLASS_UI_BASIC_AUTH_PASSWORD)"
REDIS_PASSWORD="$(get_env REDIS_PASSWORD)"

assert_status "health" "200" "$(status_code "$BASE_URL/health")"
assert_status "admin health without break-glass key" "401" "$(status_code "$BASE_URL/api/admin/health")"
assert_status "admin health with break-glass key" "200" "$(status_code -H "X-API-Key: $API_KEY" "$BASE_URL/api/admin/health")"
assert_status "candidate health with admin break-glass key" "401" "$(status_code -H "X-API-Key: $API_KEY" "$BASE_URL/api/candidate/health")"
assert_status "admin UI with break-glass basic auth" "200" "$(status_code -u "$UI_USERNAME:$UI_PASSWORD" "$BASE_URL/ui/admin")"

candidate_ui_status="$(status_code -u "$UI_USERNAME:$UI_PASSWORD" "$BASE_URL/ui/candidate")"
if [[ "$candidate_ui_status" != "303" && "$candidate_ui_status" != "401" ]]; then
  printf 'candidate UI with admin basic auth expected HTTP 303 or 401 but got %s\n' "$candidate_ui_status" >&2
  exit 1
fi

redis_noauth_output="$(
  docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_PROD_FILE" --env-file "$ENV_FILE" \
    exec -T redis redis-cli ping 2>&1 || true
)"
if [[ "$redis_noauth_output" != *"NOAUTH"* ]]; then
  printf 'Redis unauthenticated ping did not require auth: %s\n' "$redis_noauth_output" >&2
  exit 1
fi

redis_auth_output="$(
  docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_PROD_FILE" --env-file "$ENV_FILE" \
    exec -T redis redis-cli --no-auth-warning -a "$REDIS_PASSWORD" ping
)"
if [[ "$redis_auth_output" != "PONG" ]]; then
  printf 'Redis authenticated ping failed: %s\n' "$redis_auth_output" >&2
  exit 1
fi
