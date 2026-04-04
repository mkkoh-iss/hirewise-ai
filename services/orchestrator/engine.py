"""Orchestration engine facade for legacy and LangGraph pipelines."""
from __future__ import annotations

import os
from typing import Any, Awaitable, Callable, Dict, Literal, Optional

from services.orchestrator.agentic import run_agentic_pipeline

PostJson = Callable[..., Awaitable[Dict[str, Any]]]
OrchestrationMode = Literal["sync", "async"]

_ALLOWED_ENGINES = {"legacy", "langgraph"}
_DEFAULT_ENGINE = "legacy"


def _read_engine() -> str:
    raw = os.getenv("ORCHESTRATION_ENGINE", _DEFAULT_ENGINE).strip().lower()
    return raw or _DEFAULT_ENGINE


def get_orchestration_engine() -> str:
    """Return the configured orchestration engine identifier."""
    return _read_engine()


def _validate_engine_value(engine: str) -> None:
    if engine not in _ALLOWED_ENGINES:
        allowed = ", ".join(sorted(_ALLOWED_ENGINES))
        raise RuntimeError(f"ORCHESTRATION_ENGINE must be one of: {allowed}.")


def build_orchestration_thread_id(*, trace_id: str, screening_id: int | None) -> str:
    if screening_id is not None:
        return f"screening:{int(screening_id)}"
    return f"sync:{trace_id}"


def _inject_orchestration_metadata(result: Dict[str, Any], metadata: Dict[str, Any]) -> Dict[str, Any]:
    trace = result.get("trace")
    if isinstance(trace, dict):
        trace["orchestration"] = metadata

    screening_result = result.get("screening_result")
    if isinstance(screening_result, dict):
        reasoning_trace = screening_result.get("reasoning_trace")
        if isinstance(reasoning_trace, dict):
            reasoning_trace["orchestration"] = metadata

    result["orchestration"] = metadata
    return result


def validate_orchestration_runtime_config() -> None:
    engine = _read_engine()
    _validate_engine_value(engine)

    from services.orchestrator.observability import validate_observability_runtime_config

    validate_observability_runtime_config()

    if engine == "langgraph":
        from services.orchestrator.langgraph_engine import validate_langgraph_runtime_config

        validate_langgraph_runtime_config()


async def run_orchestration_pipeline(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
    job_id: str,
    post_json: PostJson,
    stage_callback: Optional[Callable[[str], None]] = None,
    retry_event_callback: Optional[Callable[[str, Dict[str, Any]], Awaitable[None] | None]] = None,
    degraded_event_callback: Optional[Callable[[str, Dict[str, Any]], Awaitable[None] | None]] = None,
    failure_event_callback: Optional[Callable[[str, Dict[str, Any]], Awaitable[None] | None]] = None,
    recovered_event_callback: Optional[Callable[[str, Dict[str, Any]], Awaitable[None] | None]] = None,
    completed_event_callback: Optional[Callable[[str, Dict[str, Any]], Awaitable[None] | None]] = None,
    screening_id: int | None = None,
    mode: OrchestrationMode = "sync",
    log_id: str | None = None,
) -> Dict[str, Any]:
    engine = _read_engine()
    _validate_engine_value(engine)

    thread_id = build_orchestration_thread_id(trace_id=trace_id, screening_id=screening_id)

    if engine == "legacy":
        result = await run_agentic_pipeline(
            job=job,
            candidate=candidate,
            trace_id=trace_id,
            job_id=job_id,
            post_json=post_json,
            stage_callback=stage_callback,
            retry_event_callback=retry_event_callback,
            degraded_event_callback=degraded_event_callback,
            failure_event_callback=failure_event_callback,
            recovered_event_callback=recovered_event_callback,
            completed_event_callback=completed_event_callback,
            log_id=log_id
        )
        metadata = {
            "engine": "legacy",
            "thread_id": thread_id,
            "resumed_from_checkpoint": False,
            "checkpoint_namespace": "legacy",
            "durability_mode": "none",
        }
        return _inject_orchestration_metadata(result, metadata)

    from services.orchestrator.langgraph_engine import run_langgraph_pipeline

    result = await run_langgraph_pipeline(
        job=job,
        candidate=candidate,
        trace_id=trace_id,
        job_id=job_id,
        post_json=post_json,
        stage_callback=stage_callback,
        retry_event_callback=retry_event_callback,
        degraded_event_callback=degraded_event_callback,
        failure_event_callback=failure_event_callback,
        recovered_event_callback=recovered_event_callback,
        completed_event_callback=completed_event_callback,
        screening_id=screening_id,
        mode=mode,
        log_id=log_id
    )
    metadata = result.get("orchestration")
    if not isinstance(metadata, dict):
        metadata = {
            "engine": "langgraph",
            "thread_id": thread_id,
            "resumed_from_checkpoint": False,
            "checkpoint_namespace": "default",
            "durability_mode": "async",
        }
    return _inject_orchestration_metadata(result, metadata)
