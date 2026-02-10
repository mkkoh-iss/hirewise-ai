"""Background tasks for screening jobs."""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Dict

from services.orchestrator.agentic import run_agentic_pipeline
from services.orchestrator.client import post_json
from services.orchestrator.db import (
    create_review_case_if_needed,
    get_candidate,
    get_job,
    get_screening_job,
    log_audit,
    set_screening_job_failed,
    set_screening_job_result,
    set_screening_job_running,
    update_screening_job_stage,
)

logger = logging.getLogger(__name__)


async def _run_pipeline(
    screening_id: int,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
) -> Dict[str, Any]:
    def _stage_callback(stage: str) -> None:
        update_screening_job_stage(screening_id, stage)

    result = await run_agentic_pipeline(
        job=job,
        candidate=candidate,
        trace_id=trace_id,
        job_id=str(job["id"]),
        post_json=post_json,
        stage_callback=_stage_callback,
    )

    log_audit(trace_id, str(job["id"]), candidate["candidate_id"], result["trace"])

    return result


def run_screening_job(screening_id: int) -> None:
    job_record = get_screening_job(screening_id)
    if not job_record:
        return

    job = get_job(job_record["job_id"])
    candidate = get_candidate(job_record["candidate_id"])
    if not job or not candidate:
        set_screening_job_failed(
            screening_id,
            "Job or candidate not found.",
        )
        return

    trace_id = str(uuid.uuid4())
    set_screening_job_running(screening_id, trace_id)

    try:
        result = asyncio.run(_run_pipeline(screening_id, job, candidate, trace_id))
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
