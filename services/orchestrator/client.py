"""HTTP client for agent services."""
from __future__ import annotations

import asyncio
import os
import socket
import threading
import time
from typing import Dict, Any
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
LOCALIZATION_URL = _service_url("LOCALIZATION_URL", "http://localhost:8007/run")
SKILL_NORMALIZATION_URL = _service_url("SKILL_NORMALIZATION_URL", "http://localhost:8008/run")


_FAILURE_COUNTS: Dict[str, int] = {}
_OPEN_UNTIL: Dict[str, float] = {}
_CLIENTS: Dict[int, httpx.AsyncClient] = {}
_CLIENTS_LOCK = threading.Lock()
_DOCKER_SERVICE_HOSTS = frozenset(
    {
        "job-requirement",
        "resume-analysis",
        "matching",
        "fairness",
        "explanation",
        "escalation",
        "localization",
        "skill-normalization",
    }
)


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


def _get_client() -> httpx.AsyncClient:
    loop_key = id(asyncio.get_running_loop())
    with _CLIENTS_LOCK:
        client = _CLIENTS.get(loop_key)
        if client is not None and not client.is_closed:
            return client
        client = httpx.AsyncClient()
        _CLIENTS[loop_key] = client
        return client


async def close_http_clients() -> None:
    with _CLIENTS_LOCK:
        clients = list(_CLIENTS.values())
        _CLIENTS.clear()
    if not clients:
        return
    await asyncio.gather(*(client.aclose() for client in clients), return_exceptions=True)


async def post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if _is_circuit_open(url):
        raise RuntimeError(f"Downstream circuit open for {url}")

    timeout = _get_timeout()
    retries = _get_max_retries()
    backoff = 0.5
    client = _get_client()

    for attempt in range(retries + 1):
        last_exc: Exception | None = None
        try:
            response = await client.post(
                url,
                json=payload,
                timeout=timeout,
                headers=build_internal_service_auth_headers(),
            )
            response.raise_for_status()
            _record_success(url)
            return response.json()
        except Exception as exc:
            last_exc = exc
            fallback_url = _localhost_fallback_url(url, exc)
            if fallback_url:
                try:
                    response = await client.post(
                        fallback_url,
                        json=payload,
                        timeout=timeout,
                        headers=build_internal_service_auth_headers(),
                    )
                    response.raise_for_status()
                    _record_success(url)
                    return response.json()
                except Exception as fallback_exc:  # noqa: PERF203 - keep explicit final-exception context
                    last_exc = fallback_exc
            if attempt >= retries:
                _record_failure(url)
                if _is_dns_resolution_error(last_exc):
                    raise RuntimeError(_dns_failure_message(url)) from last_exc
                raise last_exc
            await asyncio.sleep(backoff)
            backoff *= 2

    raise RuntimeError("Unreachable downstream retry state")
