"""Background tasks for screening jobs."""
from __future__ import annotations

import asyncio
import uuid
from typing import Any, Dict

from shared.schemas import Resume, ScreeningResult
from services.orchestrator.client import (
    ESCALATION_URL,
    EXPLANATION_URL,
    FAIRNESS_URL,
    JOB_REQUIREMENT_URL,
    MATCHING_URL,
    RESUME_ANALYSIS_URL,
    post_json,
)
from services.orchestrator.db import (
    get_candidate,
    get_job,
    get_screening_job,
    log_audit,
    set_screening_job_failed,
    set_screening_job_result,
    set_screening_job_running,
    update_screening_job_stage,
)


async def _run_pipeline(
    screening_id: int,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
) -> Dict[str, Any]:
    update_screening_job_stage(screening_id, "job_requirement")
    job_requirements_output = await post_json(
        JOB_REQUIREMENT_URL,
        {
            "title": job["title"],
            "description": job["description"],
            "mandatory_skills": job.get("mandatory_skills", []),
            "preferred_skills": job.get("preferred_skills", []),
        },
    )

    update_screening_job_stage(screening_id, "resume_analysis")
    resume_payload = Resume(
        candidate_id=candidate["candidate_id"],
        content=candidate["extracted_text"],
        skills=[],
        experience_years=0.0,
    ).model_dump()
    resume_analysis_output = await post_json(RESUME_ANALYSIS_URL, resume_payload)

    update_screening_job_stage(screening_id, "matching")
    matching_output = await post_json(
        MATCHING_URL,
        {
            "candidate_profile": resume_analysis_output.get("candidate_profile", {}),
            "structured_job_requirements": job_requirements_output.get(
                "structured_job_requirements", {}
            ),
        },
    )

    update_screening_job_stage(screening_id, "fairness")
    fairness_output = await post_json(
        FAIRNESS_URL,
        {"matching_score": matching_output.get("matching_score", {})},
    )

    update_screening_job_stage(screening_id, "explanation")
    explanation_output = await post_json(
        EXPLANATION_URL,
        {
            "matching_score": matching_output.get("matching_score", {}),
            "fairness_audit": fairness_output.get("fairness_audit", {}),
            "candidate_profile": resume_analysis_output.get("candidate_profile", {}),
        },
    )

    update_screening_job_stage(screening_id, "escalation")
    escalation_output = await post_json(
        ESCALATION_URL,
        {
            "matching_score": matching_output.get("matching_score", {}),
            "fairness_audit": fairness_output.get("fairness_audit", {}),
        },
    )

    decision = escalation_output.get("escalation_decision", {})
    matching_score = matching_output.get("matching_score", {}).get("score", 0)
    explanation = explanation_output.get("explanation", {}).get("summary", "")

    trace = {
        "job_requirement_interpretation": job_requirements_output,
        "resume_analysis": resume_analysis_output,
        "candidate_matching": matching_output,
        "fairness_review": fairness_output,
        "explanation": explanation_output,
        "escalation_decision": escalation_output,
        "trace_id": trace_id,
    }

    log_audit(trace_id, str(job["id"]), candidate["candidate_id"], trace)

    screening_result = ScreeningResult(
        candidate_id=candidate["candidate_id"],
        job_id=str(job["id"]),
        action=decision.get("action", "ESCALATE"),
        score=matching_score,
        explanation=explanation,
        reasoning_trace=trace,
        should_escalate=decision.get("action") == "ESCALATE",
    ).model_dump()

    return {
        "screening_result": screening_result,
        "trace": trace,
    }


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
