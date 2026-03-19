"""Helpers for consistent per-stage analysis runtime metadata."""
from __future__ import annotations

from datetime import datetime, timezone
import re
import time
from typing import Any, Dict

from shared.openai_client import OpenAIError, OpenAIRuntimeError, is_invalid_request_schema_error_text

ALLOWED_STATUS = {"ok", "degraded", "fallback"}
ALLOWED_PROVIDER_STATUS = {"ok", "failed"}
ERROR_MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
ERROR_MODEL_TIMEOUT = "MODEL_TIMEOUT"
ERROR_MODEL_SCHEMA_INVALID = "MODEL_SCHEMA_INVALID"
ERROR_MODEL_RUNTIME_MISCONFIG = "MODEL_RUNTIME_MISCONFIG"
FAILURE_BUCKET_INVALID_REQUEST_SCHEMA = "invalid_request_schema"
FAILURE_BUCKET_ACCEPTED_UNPARSEABLE_OUTPUT = "accepted_unparseable_output"
FAILURE_BUCKET_INCOMPLETE_RESPONSE = "incomplete_response"
_ALLOWED_RECOMMENDATIONS = {"ACCEPT", "REJECT", "ESCALATE"}
_ALLOWED_FAILURE_BUCKETS = {
    FAILURE_BUCKET_INVALID_REQUEST_SCHEMA,
    FAILURE_BUCKET_ACCEPTED_UNPARSEABLE_OUTPUT,
    FAILURE_BUCKET_INCOMPLETE_RESPONSE,
}
_MAX_ERROR_DETAIL_LENGTH = 500


def monotonic_now() -> float:
    return time.perf_counter()


def elapsed_ms(started: float) -> int:
    return max(0, int(round((time.perf_counter() - started) * 1000)))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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
        if is_invalid_request_schema_error_text(exc):
            return ERROR_MODEL_SCHEMA_INVALID
        text = str(exc).lower()
        if "timeout" in text:
            return ERROR_MODEL_TIMEOUT
        return ERROR_MODEL_UNAVAILABLE
    return ERROR_MODEL_UNAVAILABLE


def normalize_error_detail(detail: Any) -> str:
    text = " ".join(str(detail or "").split())
    if not text:
        return ""
    if len(text) <= _MAX_ERROR_DETAIL_LENGTH:
        return text
    return text[: _MAX_ERROR_DETAIL_LENGTH - 3].rstrip() + "..."


def _extract_detail_token(detail: str, key: str) -> str:
    match = re.search(rf"\b{re.escape(key)}=([a-z0-9_\-]+)", detail)
    return str(match.group(1) if match else "").strip().lower()


def classify_failure_bucket(
    *,
    error_code: str = "",
    error_detail: str = "",
    response_status: str = "",
    incomplete_reason: str = "",
) -> str:
    normalized_error_detail = normalize_error_detail(error_detail)
    detail_bucket = _extract_detail_token(normalized_error_detail, "failure_bucket")
    if detail_bucket in _ALLOWED_FAILURE_BUCKETS:
        return detail_bucket

    normalized_response_status = str(response_status or "").strip().lower()
    normalized_incomplete_reason = str(incomplete_reason or "").strip().lower()
    if normalized_response_status == "incomplete" or normalized_incomplete_reason:
        return FAILURE_BUCKET_INCOMPLETE_RESPONSE

    normalized_error_code = str(error_code or "").strip().upper()
    if normalized_error_code != ERROR_MODEL_SCHEMA_INVALID:
        return ""
    if is_invalid_request_schema_error_text(normalized_error_detail):
        return FAILURE_BUCKET_INVALID_REQUEST_SCHEMA
    if "raw_output=" in normalized_error_detail.lower() or normalized_response_status == "completed":
        return FAILURE_BUCKET_ACCEPTED_UNPARSEABLE_OUTPUT
    return ""


def build_analysis_runtime(
    *,
    model: str,
    reasoning_effort: str,
    latency_ms: int,
    status: str,
    provider: str = "openai",
    error_code: str = "",
    output_source: str = "openai",
    fallback_used: bool = False,
    provider_status: str = "ok",
    error_detail: str = "",
    response_status: str = "",
    incomplete_reason: str = "",
    failure_bucket: str = "",
    model_version: str = "",
    started_at: str = "",
    completed_at: str = "",
) -> Dict[str, Any]:
    normalized_status = str(status or "").strip().lower()
    if normalized_status not in ALLOWED_STATUS:
        normalized_status = "degraded"
    normalized_provider_status = str(provider_status or "").strip().lower()
    if normalized_provider_status not in ALLOWED_PROVIDER_STATUS:
        normalized_provider_status = "failed" if error_code else "ok"
    normalized_model = str(model or "").strip()
    normalized_model_version = str(model_version or normalized_model).strip()
    payload: Dict[str, Any] = {
        "model": normalized_model,
        "model_version": normalized_model_version,
        "reasoning_effort": str(reasoning_effort or "").strip().lower(),
        "provider": str(provider or "openai").strip().lower(),
        "latency_ms": int(max(0, latency_ms)),
        "status": normalized_status,
        "output_source": str(output_source or "openai").strip().lower() or "openai",
        "fallback_used": bool(fallback_used),
        "provider_status": normalized_provider_status,
    }
    normalized_started_at = str(started_at or "").strip()
    if normalized_started_at:
        payload["started_at"] = normalized_started_at
    normalized_completed_at = str(completed_at or "").strip()
    if normalized_completed_at:
        payload["completed_at"] = normalized_completed_at
    if error_code:
        payload["error_code"] = str(error_code).strip().upper()
    normalized_error_detail = normalize_error_detail(error_detail)
    if normalized_error_detail:
        payload["error_detail"] = normalized_error_detail
    normalized_response_status = str(response_status or "").strip().lower()
    if not normalized_response_status:
        normalized_response_status = _extract_detail_token(normalized_error_detail, "status")
    if not normalized_response_status and "response was incomplete" in normalized_error_detail.lower():
        normalized_response_status = "incomplete"
    if normalized_response_status:
        payload["response_status"] = normalized_response_status
    normalized_incomplete_reason = str(incomplete_reason or "").strip().lower()
    if not normalized_incomplete_reason:
        normalized_incomplete_reason = _extract_detail_token(normalized_error_detail, "incomplete_reason")
    if not normalized_incomplete_reason and "max_output_tokens" in normalized_error_detail.lower():
        normalized_incomplete_reason = "max_output_tokens"
    if normalized_incomplete_reason:
        payload["incomplete_reason"] = normalized_incomplete_reason
    normalized_failure_bucket = str(failure_bucket or "").strip().lower()
    if normalized_failure_bucket not in _ALLOWED_FAILURE_BUCKETS:
        normalized_failure_bucket = classify_failure_bucket(
            error_code=str(payload.get("error_code", "")),
            error_detail=normalized_error_detail,
            response_status=normalized_response_status,
            incomplete_reason=normalized_incomplete_reason,
        )
    if normalized_failure_bucket:
        payload["failure_bucket"] = normalized_failure_bucket
    return payload
