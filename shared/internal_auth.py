"""Shared helpers for service-to-service authentication."""
from __future__ import annotations

import hmac
import os
from typing import Dict, Tuple

INTERNAL_SERVICE_AUTH_HEADER = "X-Internal-Service-Token"

_KNOWN_PLACEHOLDER_VALUES = frozenset({
    "replace-with-32-char-internal-service-token",
    #"local-dev-internal-token-0123456789",
    "changeme",
    "replace-me",
    "your-token-here",
})


def _is_placeholder_token(token: str) -> bool:
    return token.lower() in _KNOWN_PLACEHOLDER_VALUES


def get_internal_service_auth_token() -> str:
    return os.getenv("INTERNAL_SERVICE_AUTH_TOKEN", "").strip()


def build_internal_service_auth_headers() -> Dict[str, str]:
    token = get_internal_service_auth_token()
    if not token:
        return {}
    return {INTERNAL_SERVICE_AUTH_HEADER: token}


def verify_internal_service_token(provided_token: str | None) -> Tuple[bool, str]:
    expected_token = get_internal_service_auth_token()
    if not expected_token:
        return False, "INTERNAL_AUTH_MISCONFIGURED"
    if _is_placeholder_token(expected_token):
        return False, "INTERNAL_AUTH_MISCONFIGURED_PLACEHOLDER"
    if not provided_token:
        return False, "INTERNAL_AUTH_FAILED"
    if _is_placeholder_token(provided_token.strip()):
        return False, "INTERNAL_AUTH_FAILED"
    if not hmac.compare_digest(provided_token.strip(), expected_token):
        return False, "INTERNAL_AUTH_FAILED"
    return True, ""


def validate_auth_config_at_startup() -> None:
    """Raise if the internal service token is a known placeholder.

    Call during application startup to fail fast.
    """
    token = get_internal_service_auth_token()
    if token and _is_placeholder_token(token):
        raise RuntimeError(
            "INTERNAL_SERVICE_AUTH_TOKEN is set to a known placeholder value. "
            "Generate a secure token before starting."
        )
