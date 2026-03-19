"""HTTP client for agent services."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import time
from dataclasses import dataclass
from typing import Dict, Any, Awaitable, Callable
from urllib.parse import urlsplit, urlunsplit

import httpx

from shared.internal_auth import build_internal_service_auth_headers


def _service_url(env_key: str, default: str) -> str:
    return os.getenv(env_key, default)


JOB_REQUIREMENT_URL = _service_url("JOB_REQUIREMENT_URL", "http://localhost:8001/run")
RESUME_ANALYSIS_URL = _service_url("RESUME_ANALYSIS_URL", "http://localhost:8002/run")
MATCHING_URL = _service_url("MATCHING_URL", "http://localhost:8003/run")
FAIRNESS_URL = _service_url("FAIRNESS_URL", "http://localhost:8004/run")
EXPLANATION_URL = _service_url("EXPLANATION_URL", "http://localhost:8005/run")
ESCALATION_URL = _service_url("ESCALATION_URL", "http://localhost:8006/run")
SSE_EVALUATE_URL = _service_url("SSE_EVALUATE_URL", "http://localhost:8102/sse/evaluate")
SSE_EVALUATE_V2_URL = _service_url("SSE_EVALUATE_V2_URL", "http://localhost:8102/sse/evaluate-v2")
SSE_EVALUATE_V2_STREAM_URL = _service_url(
    "SSE_EVALUATE_V2_STREAM_URL",
    "http://localhost:8102/sse/evaluate-v2-stream",
)
SSE_REPLAY_URL = _service_url("SSE_REPLAY_URL", "http://localhost:8102/sse/replay")
SSE_VERIFY_CLAIMS_URL = _service_url("SSE_VERIFY_CLAIMS_URL", "http://localhost:8102/sse/verify-claims")
SSE_VALIDATE_LINKS_URL = _service_url("SSE_VALIDATE_LINKS_URL", "http://localhost:8102/sse/validate-links")


_FAILURE_COUNTS: Dict[str, int] = {}
_OPEN_UNTIL: Dict[str, float] = {}
_CLIENTS: Dict[int, httpx.AsyncClient] = {}
_DOCKER_SERVICE_HOSTS = frozenset(
    {
        "job-requirement",
        "resume-analysis",
        "matching",
        "fairness",
        "explanation",
        "escalation",
        "sse",
    }
)
SseEventCallback = Callable[[Dict[str, Any]], Awaitable[None]]
RetryEventCallback = Callable[[Dict[str, Any]], Awaitable[None]]

_RETRYABLE_HTTP_STATUS_CODES = {408, 409, 425, 429, 500, 502, 503, 504}


@dataclass(frozen=True, slots=True)
class DownstreamFailureClassification:
    retryable: bool
    reason_code: str
    boundary: str = "downstream_http"
    http_status: int | None = None


class DownstreamServiceError(RuntimeError):
    """Typed downstream failure after orchestrator-side retry handling."""

    def __init__(
        self,
        message: str,
        *,
        url: str,
        reason_code: str,
        retryable: bool,
        boundary: str = "downstream_http",
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.url = str(url)
        self.reason_code = str(reason_code or "DOWNSTREAM_REQUEST_FAILED")
        self.retryable = bool(retryable)
        self.boundary = str(boundary or "downstream_http")
        self.http_status = int(http_status) if isinstance(http_status, int) else None


def _as_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    return value not in {"0", "false", "off", "no", ""}


def _running_in_container() -> bool:
    return os.path.exists("/.dockerenv")


def _is_dns_resolution_error(exc: Exception) -> bool:
    cursor: Exception | None = exc
    while cursor is not None:
        if isinstance(cursor, socket.gaierror):
            return True
        text = str(cursor).lower()
        if "name or service not known" in text:
            return True
        if "temporary failure in name resolution" in text:
            return True
        if "nodename nor servname provided" in text:
            return True
        if "getaddrinfo failed" in text:
            return True
        next_cursor = getattr(cursor, "__cause__", None)
        if isinstance(next_cursor, Exception):
            cursor = next_cursor
            continue
        break
    return False


def _localhost_fallback_url(url: str, exc: Exception) -> str | None:
    if not _is_dns_resolution_error(exc):
        return None
    if _running_in_container():
        return None
    if not _as_bool_env("ORCHESTRATOR_HTTP_LOCALHOST_FALLBACK", True):
        return None

    parsed = urlsplit(url)
    if parsed.scheme != "http":
        return None
    hostname = (parsed.hostname or "").strip().lower()
    if hostname not in _DOCKER_SERVICE_HOSTS:
        return None
    if parsed.port is None:
        return None
    fallback_netloc = f"localhost:{parsed.port}"
    return urlunsplit((parsed.scheme, fallback_netloc, parsed.path, parsed.query, parsed.fragment))


def _dns_failure_message(url: str) -> str:
    parsed = urlsplit(url)
    hostname = parsed.hostname or "unknown-host"
    return (
        f"Could not resolve downstream host '{hostname}' for {url}. "
        "If orchestrator runs on your host machine, use localhost service URLs "
        "(or run the full stack with make up)."
    )


def _get_timeout() -> float:
    return float(os.getenv("ORCHESTRATOR_HTTP_TIMEOUT_SECS", "30"))


def _get_max_retries() -> int:
    return int(os.getenv("ORCHESTRATOR_HTTP_MAX_RETRIES", "2"))


def _get_max_failures() -> int:
    return int(os.getenv("ORCHESTRATOR_HTTP_MAX_FAILURES", "3"))


def _get_cooldown_secs() -> int:
    return int(os.getenv("ORCHESTRATOR_HTTP_COOLDOWN_SECS", "30"))


def _http_status_reason_code(status_code: int) -> str:
    return f"DOWNSTREAM_HTTP_{int(status_code)}"


def classify_downstream_failure(exc: Exception) -> DownstreamFailureClassification:
    if isinstance(exc, DownstreamServiceError):
        return DownstreamFailureClassification(
            retryable=exc.retryable,
            reason_code=exc.reason_code,
            boundary=exc.boundary,
            http_status=exc.http_status,
        )

    if isinstance(exc, httpx.HTTPStatusError):
        status_code = int(exc.response.status_code)
        return DownstreamFailureClassification(
            retryable=status_code in _RETRYABLE_HTTP_STATUS_CODES,
            reason_code=_http_status_reason_code(status_code),
            http_status=status_code,
        )

    if isinstance(exc, httpx.TimeoutException):
        return DownstreamFailureClassification(
            retryable=True,
            reason_code="DOWNSTREAM_TIMEOUT",
        )

    if isinstance(exc, httpx.TransportError):
        if _is_dns_resolution_error(exc):
            return DownstreamFailureClassification(
                retryable=True,
                reason_code="DOWNSTREAM_DNS_UNRESOLVED",
            )
        return DownstreamFailureClassification(
            retryable=True,
            reason_code="DOWNSTREAM_TRANSPORT_ERROR",
        )

    if _is_dns_resolution_error(exc):
        return DownstreamFailureClassification(
            retryable=True,
            reason_code="DOWNSTREAM_DNS_UNRESOLVED",
        )

    message = str(exc).lower()
    if "circuit open" in message:
        return DownstreamFailureClassification(
            retryable=False,
            reason_code="DOWNSTREAM_CIRCUIT_OPEN",
        )
    if "sse stream" in message:
        return DownstreamFailureClassification(
            retryable=False,
            reason_code="DOWNSTREAM_SSE_PROTOCOL_ERROR",
            boundary="downstream_sse",
        )

    return DownstreamFailureClassification(
        retryable=False,
        reason_code="DOWNSTREAM_REQUEST_FAILED",
    )


def _raise_downstream_service_error(url: str, exc: Exception) -> None:
    classification = classify_downstream_failure(exc)
    message = str(exc).strip() or "Downstream request failed"
    if _is_dns_resolution_error(exc):
        message = _dns_failure_message(url)
    raise DownstreamServiceError(
        message,
        url=url,
        reason_code=classification.reason_code,
        retryable=classification.retryable,
        boundary=classification.boundary,
        http_status=classification.http_status,
    ) from exc


async def _emit_retry_event(
    on_retry: RetryEventCallback | None,
    *,
    attempt_number: int,
    next_attempt_number: int,
    max_attempts: int,
    backoff_seconds: float,
    url: str,
    classification: DownstreamFailureClassification,
) -> None:
    if on_retry is None:
        return
    await on_retry(
        {
            "attempt_number": int(attempt_number),
            "next_attempt_number": int(next_attempt_number),
            "max_attempts": int(max_attempts),
            "backoff_seconds": float(backoff_seconds),
            "url": str(url),
            "retryable": bool(classification.retryable),
            "reason_code": classification.reason_code,
            "boundary": classification.boundary,
            "http_status": classification.http_status,
        }
    )


def _is_circuit_open(url: str) -> bool:
    until = _OPEN_UNTIL.get(url)
    if until is None:
        return False
    if time.time() >= until:
        _OPEN_UNTIL.pop(url, None)
        _FAILURE_COUNTS[url] = 0
        return False
    return True


def _record_failure(url: str) -> None:
    failures = _FAILURE_COUNTS.get(url, 0) + 1
    _FAILURE_COUNTS[url] = failures
    if failures >= _get_max_failures():
        _OPEN_UNTIL[url] = time.time() + _get_cooldown_secs()


def _record_success(url: str) -> None:
    _FAILURE_COUNTS[url] = 0
    _OPEN_UNTIL.pop(url, None)


def _new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient()


def _client_key_for_running_loop() -> int:
    return id(asyncio.get_running_loop())


def _get_or_create_client() -> httpx.AsyncClient:
    key = _client_key_for_running_loop()
    existing = _CLIENTS.get(key)
    if existing is not None and not getattr(existing, "is_closed", False):
        return existing
    client = _new_client()
    _CLIENTS[key] = client
    return client


async def close_http_clients() -> None:
    for key, client in list(_CLIENTS.items()):
        try:
            if not getattr(client, "is_closed", False):
                await client.aclose()
        finally:
            _CLIENTS.pop(key, None)


async def _request_json(
    method: str,
    url: str,
    payload: Dict[str, Any] | None = None,
    *,
    include_internal_auth: bool = True,
    on_retry: RetryEventCallback | None = None,
) -> Dict[str, Any]:
    if _is_circuit_open(url):
        raise DownstreamServiceError(
            f"Downstream circuit open for {url}",
            url=url,
            reason_code="DOWNSTREAM_CIRCUIT_OPEN",
            retryable=False,
        )

    timeout = _get_timeout()
    retries = _get_max_retries()
    backoff = 0.5
    headers = build_internal_service_auth_headers() if include_internal_auth else {}
    method_upper = method.upper()
    client = _get_or_create_client()
    for attempt in range(retries + 1):
        last_exc: Exception | None = None
        try:
            if method_upper == "GET":
                response = await client.get(url, timeout=timeout, headers=headers)
            elif method_upper == "POST":
                response = await client.post(url, json=payload, timeout=timeout, headers=headers)
            else:
                raise RuntimeError(f"Unsupported method: {method_upper}")
            response.raise_for_status()
            _record_success(url)
            return response.json()
        except Exception as exc:
            last_exc = exc
            fallback_url = _localhost_fallback_url(url, exc)
            if fallback_url:
                try:
                    if method_upper == "GET":
                        response = await client.get(fallback_url, timeout=timeout, headers=headers)
                    elif method_upper == "POST":
                        response = await client.post(
                            fallback_url,
                            json=payload,
                            timeout=timeout,
                            headers=headers,
                        )
                    else:
                        raise RuntimeError(f"Unsupported method: {method_upper}")
                    response.raise_for_status()
                    _record_success(url)
                    return response.json()
                except Exception as fallback_exc:  # noqa: PERF203 - keep explicit final-exception context
                    last_exc = fallback_exc
            classification = classify_downstream_failure(last_exc)
            can_retry = classification.retryable and attempt < retries
            if can_retry:
                await _emit_retry_event(
                    on_retry,
                    attempt_number=attempt + 1,
                    next_attempt_number=attempt + 2,
                    max_attempts=retries + 1,
                    backoff_seconds=backoff,
                    url=url,
                    classification=classification,
                )
                await asyncio.sleep(backoff)
                backoff *= 2
                continue
            if classification.retryable:
                _record_failure(url)
            _raise_downstream_service_error(url, last_exc)

    raise RuntimeError("Unreachable downstream retry state")


async def post_json(
    url: str,
    payload: Dict[str, Any],
    *,
    include_internal_auth: bool = True,
    on_retry: RetryEventCallback | None = None,
) -> Dict[str, Any]:
    return await _request_json(
        "POST",
        url,
        payload,
        include_internal_auth=include_internal_auth,
        on_retry=on_retry,
    )


async def _consume_sse_stream(
    response: httpx.Response,
    *,
    on_event: SseEventCallback,
) -> Dict[str, Any]:
    event_name = "message"
    event_id = ""
    data_lines: list[str] = []

    async def _flush_event() -> Dict[str, Any] | None:
        nonlocal event_name, event_id, data_lines
        if not data_lines:
            event_name = "message"
            event_id = ""
            return None
        raw_payload = "\n".join(data_lines)
        data_lines = []
        event_payload: Dict[str, Any]
        try:
            parsed = json.loads(raw_payload)
            if isinstance(parsed, dict):
                event_payload = parsed
            else:
                event_payload = {"value": parsed}
        except json.JSONDecodeError:
            event_payload = {"raw": raw_payload}
        if "event_type" not in event_payload:
            event_payload["event_type"] = event_name
        if event_id and "event_id" not in event_payload:
            event_payload["event_id"] = event_id

        resolved_event = str(event_payload.get("event_type") or event_name).strip().lower()
        if resolved_event == "heartbeat":
            event_name = "message"
            event_id = ""
            return None
        if resolved_event == "error":
            detail = event_payload.get("payload")
            raise RuntimeError(f"sse stream returned error event: {detail}")
        if resolved_event == "final_result":
            final_payload = event_payload.get("payload")
            if isinstance(final_payload, dict):
                return final_payload
            raise RuntimeError("sse stream final_result payload is missing")

        await on_event(event_payload)
        event_name = "message"
        event_id = ""
        return None

    async for line in response.aiter_lines():
        if line == "":
            final_payload = await _flush_event()
            if final_payload is not None:
                return final_payload
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip() or "message"
            continue
        if line.startswith("id:"):
            event_id = line[3:].strip()
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
            continue
    final_payload = await _flush_event()
    if final_payload is not None:
        return final_payload
    raise RuntimeError("sse stream ended before final_result event")


async def post_sse_json_stream(
    url: str,
    payload: Dict[str, Any],
    *,
    on_event: SseEventCallback,
    include_internal_auth: bool = True,
    on_retry: RetryEventCallback | None = None,
) -> Dict[str, Any]:
    if _is_circuit_open(url):
        raise DownstreamServiceError(
            f"Downstream circuit open for {url}",
            url=url,
            reason_code="DOWNSTREAM_CIRCUIT_OPEN",
            retryable=False,
            boundary="downstream_sse",
        )

    retries = _get_max_retries()
    stream_timeout = max(1.0, float(os.getenv("DELIBERATION_V2_TIMEOUT_SECS", str(_get_timeout()))))
    backoff = 0.5
    headers = build_internal_service_auth_headers() if include_internal_auth else {}
    headers = {**headers, "Accept": "text/event-stream", "Cache-Control": "no-cache"}
    client = _get_or_create_client()

    async def _stream_once(target_url: str) -> Dict[str, Any]:
        async with client.stream(
            "POST",
            target_url,
            json=payload,
            timeout=stream_timeout,
            headers=headers,
        ) as response:
            response.raise_for_status()
            return await _consume_sse_stream(response, on_event=on_event)

    for attempt in range(retries + 1):
        last_exc: Exception | None = None
        try:
            result = await _stream_once(url)
            _record_success(url)
            return result
        except Exception as exc:
            last_exc = exc
            fallback_url = _localhost_fallback_url(url, exc)
            if fallback_url:
                try:
                    result = await _stream_once(fallback_url)
                    _record_success(url)
                    return result
                except Exception as fallback_exc:  # noqa: PERF203 - preserve final fallback exception context.
                    last_exc = fallback_exc
            classification = classify_downstream_failure(last_exc)
            can_retry = classification.retryable and attempt < retries
            if can_retry:
                await _emit_retry_event(
                    on_retry,
                    attempt_number=attempt + 1,
                    next_attempt_number=attempt + 2,
                    max_attempts=retries + 1,
                    backoff_seconds=backoff,
                    url=url,
                    classification=classification,
                )
                await asyncio.sleep(backoff)
                backoff *= 2.0
                continue
            if classification.retryable:
                _record_failure(url)
            _raise_downstream_service_error(url, last_exc)

    raise RuntimeError("Unreachable downstream SSE stream retry state")


async def get_json(
    url: str,
    *,
    include_internal_auth: bool = True,
) -> Dict[str, Any]:
    return await _request_json(
        "GET",
        url,
        None,
        include_internal_auth=include_internal_auth,
    )
