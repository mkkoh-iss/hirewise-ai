"""LangSmith observability helpers with redaction-first defaults."""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Mapping

TRUTHY = {"1", "true", "yes", "on"}
_ALLOWED_METADATA_KEYS = {
    "trace_id",
    "screening_id",
    "job_id",
    "candidate_id_hash",
    "engine",
    "stage",
    "status",
    "latency_ms",
    "attempt",
    "policy_key",
    "artifact_class",
    "action",
    "affected_count",
}

_CLIENT_LOCK = threading.Lock()
_LANGSMITH_CLIENT: Any = None


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in TRUTHY


def _read_tracing_requested() -> bool:
    if _env_bool("LANGSMITH_TRACING", False):
        return True
    return _env_bool("LANGCHAIN_TRACING_V2", False)


def _read_langsmith_project() -> str:
    return os.getenv("LANGSMITH_PROJECT", "hirewise-orchestrator").strip() or "hirewise-orchestrator"


def _safe_metadata(raw_metadata: Mapping[str, Any] | None) -> Dict[str, Any]:
    if not raw_metadata:
        return {}
    sanitized: Dict[str, Any] = {}
    for key, value in raw_metadata.items():
        if key not in _ALLOWED_METADATA_KEYS:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            sanitized[key] = value
        else:
            sanitized[key] = str(value)
    return sanitized


def hash_identifier(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def tracing_enabled() -> bool:
    return _read_tracing_requested() and bool(os.getenv("LANGSMITH_API_KEY", "").strip())


def validate_observability_runtime_config() -> None:
    # Enforce redaction-first defaults whenever tracing is configured.
    os.environ.setdefault("LANGSMITH_HIDE_INPUTS", "true")
    os.environ.setdefault("LANGSMITH_HIDE_OUTPUTS", "true")
    os.environ.setdefault("LANGSMITH_HIDE_METADATA", "false")

    tracing_requested = _read_tracing_requested()

    hide_inputs = _env_bool("LANGSMITH_HIDE_INPUTS", True)
    hide_outputs = _env_bool("LANGSMITH_HIDE_OUTPUTS", True)
    hide_metadata = _env_bool("LANGSMITH_HIDE_METADATA", False)

    if tracing_requested and not hide_inputs:
        raise RuntimeError("LANGSMITH_HIDE_INPUTS must be true for redacted tracing mode.")
    if tracing_requested and not hide_outputs:
        raise RuntimeError("LANGSMITH_HIDE_OUTPUTS must be true for redacted tracing mode.")
    if tracing_requested and hide_metadata:
        raise RuntimeError("LANGSMITH_HIDE_METADATA must be false to retain safe metadata-only traces.")


def _build_langsmith_client(logger: logging.Logger | None = None) -> Any:
    global _LANGSMITH_CLIENT
    with _CLIENT_LOCK:
        if _LANGSMITH_CLIENT is not None:
            return _LANGSMITH_CLIENT

        api_key = os.getenv("LANGSMITH_API_KEY", "").strip()
        if not api_key:
            return None

        try:
            from langsmith import Client
        except Exception as exc:  # noqa: BLE001 - optional dependency fallback
            if logger:
                logger.warning("LangSmith client unavailable: %s", exc)
            return None

        endpoint = os.getenv("LANGSMITH_ENDPOINT", "").strip() or None
        workspace_id = os.getenv("LANGSMITH_WORKSPACE_ID", "").strip() or None

        _LANGSMITH_CLIENT = Client(
            api_key=api_key,
            api_url=endpoint,
            workspace_id=workspace_id,
            hide_inputs=True,
            hide_outputs=True,
            hide_metadata=False,
        )
        return _LANGSMITH_CLIENT


@contextmanager
def maybe_trace_orchestration(
    *,
    logger: logging.Logger,
    tags: list[str],
    metadata: Mapping[str, Any] | None,
) -> Iterator[None]:
    if not tracing_enabled():
        if _read_tracing_requested() and not os.getenv("LANGSMITH_API_KEY", "").strip():
            logger.warning("LANGSMITH_TRACING is enabled but LANGSMITH_API_KEY is missing; tracing disabled.")
        yield
        return

    try:
        from langsmith import tracing_context
    except Exception as exc:  # noqa: BLE001 - optional dependency fallback
        logger.warning("LangSmith tracing context unavailable: %s", exc)
        yield
        return

    client = _build_langsmith_client(logger=logger)
    if client is None:
        yield
        return

    safe_metadata = _safe_metadata(metadata)

    with tracing_context(
        project_name=_read_langsmith_project(),
        tags=tags,
        metadata=safe_metadata,
        enabled=True,
        client=client,
    ):
        yield
