"""Helpers for consistent per-stage analysis runtime metadata."""
from __future__ import annotations

import time
from typing import Any, Dict

from shared.openai_client import OpenAIError, OpenAIRuntimeError

ALLOWED_STATUS = {"ok", "degraded"}
ERROR_MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
ERROR_MODEL_TIMEOUT = "MODEL_TIMEOUT"
ERROR_MODEL_SCHEMA_INVALID = "MODEL_SCHEMA_INVALID"
ERROR_MODEL_RUNTIME_MISCONFIG = "MODEL_RUNTIME_MISCONFIG"
_ALLOWED_RECOMMENDATIONS = {"ACCEPT", "REJECT", "ESCALATE"}


def monotonic_now() -> float:
    return time.perf_counter()


def elapsed_ms(started: float) -> int:
    return max(0, int(round((time.perf_counter() - started) * 1000)))


def normalize_recommendation(raw: Any, *, default: str = "ESCALATE") -> str:
    normalized = str(raw or "").strip().upper()
    return normalized if normalized in _ALLOWED_RECOMMENDATIONS else default


def map_error_code(exc: Exception) -> str:
    if isinstance(exc, OpenAIRuntimeError):
        return str(exc.code or ERROR_MODEL_RUNTIME_MISCONFIG)
    if isinstance(exc, TimeoutError):
        return ERROR_MODEL_TIMEOUT
    if isinstance(exc, ValueError):
        return ERROR_MODEL_SCHEMA_INVALID
    if isinstance(exc, OpenAIError):
        text = str(exc).lower()
        if (
            "invalid_json_schema" in text
            or ("invalid schema" in text and "response_format" in text)
            or "text.format.schema" in text
        ):
            return ERROR_MODEL_SCHEMA_INVALID
        if "timeout" in text:
            return ERROR_MODEL_TIMEOUT
        return ERROR_MODEL_UNAVAILABLE
    return ERROR_MODEL_UNAVAILABLE


def build_analysis_runtime(
    *,
    model: str,
    reasoning_effort: str,
    latency_ms: int,
    status: str,
    provider: str = "openai",
    error_code: str = "",
) -> Dict[str, Any]:
    normalized_status = str(status or "").strip().lower()
    if normalized_status not in ALLOWED_STATUS:
        normalized_status = "degraded"
    payload: Dict[str, Any] = {
        "model": str(model or "").strip(),
        "reasoning_effort": str(reasoning_effort or "").strip().lower(),
        "provider": str(provider or "openai").strip().lower(),
        "latency_ms": int(max(0, latency_ms)),
        "status": normalized_status,
    }
    if error_code:
        payload["error_code"] = str(error_code).strip().upper()
    return payload
