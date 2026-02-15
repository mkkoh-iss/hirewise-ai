"""Shared helpers for service-to-service authentication."""
from __future__ import annotations

import hmac
import os
from typing import Dict, Tuple

INTERNAL_SERVICE_AUTH_HEADER = "X-Internal-Service-Token"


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
    if not provided_token:
        return False, "INTERNAL_AUTH_FAILED"
    if not hmac.compare_digest(provided_token.strip(), expected_token):
        return False, "INTERNAL_AUTH_FAILED"
    return True, ""
