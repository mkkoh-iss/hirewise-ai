"""Background tasks for screening jobs."""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Dict

from services.orchestrator.client import post_json
from services.orchestrator.db import (
    create_review_case_if_needed,
    get_screening_execution_context,
    log_audit,
    set_screening_job_failed,
    set_screening_job_result,
    set_screening_job_running,
    update_screening_job_stage,
)
from services.orchestrator.engine import run_orchestration_pipeline

logger = logging.getLogger(__name__)


async def _flush_pending_stage_updates(
    pending_updates: list[tuple[str, asyncio.Task[None]]],
) -> None:
    if not pending_updates:
        return

    results = await asyncio.gather(*(task for _, task in pending_updates), return_exceptions=True)
    for (stage, _), result in zip(pending_updates, results):
        if isinstance(result, Exception):
            logger.warning(
                "Failed to persist screening stage update for stage=%s: %s",
                stage,
                result,
            )


async def _run_pipeline(
    screening_id: int,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
    log_id: str | None = None
    
) -> Dict[str, Any]:
    pending_stage_updates: list[tuple[str, asyncio.Task[None]]] = []

    def _stage_callback(stage: str) -> None:
        update_task = asyncio.create_task(asyncio.to_thread(update_screening_job_stage, screening_id, stage))
        pending_stage_updates.append((stage, update_task))

    try:
        result = await run_orchestration_pipeline(
            job=job,
            candidate=candidate,
            trace_id=trace_id,
            job_id=str(job["id"]),
            post_json=post_json,
            stage_callback=_stage_callback,
            screening_id=screening_id,
            mode="async",
            log_id=log_id,
        )
    finally:
        await _flush_pending_stage_updates(pending_stage_updates)

    log_audit(trace_id, str(job["id"]), candidate["candidate_id"], result["trace"])

    return result


def run_screening_job(screening_id: int, log_id: str | None = None) -> None:
    execution_context = get_screening_execution_context(screening_id)
    if not execution_context:
        return

    job = execution_context["job"]
    candidate = execution_context["candidate"]
    if not job or not candidate:
        set_screening_job_failed(
            screening_id,
            "Job or candidate not found.",
        )
        return

    trace_id = str(uuid.uuid4())
    set_screening_job_running(screening_id, trace_id)

    try:
        result = asyncio.run(_run_pipeline(screening_id, job, candidate, trace_id, log_id))
    except Exception as exc:  # noqa: BLE001 - preserve error for audit
        set_screening_job_failed(screening_id, str(exc))
        return

    set_screening_job_result(
        screening_id,
        result,
        trace_id=trace_id,
    )

    try:
        create_review_case_if_needed(screening_id, result.get("screening_result", {}))
    except Exception:
        logger.exception("Failed to create review case for screening_id=%s", screening_id)
        # Preserve completed screening state even if review queue persistence is unavailable.
        return
