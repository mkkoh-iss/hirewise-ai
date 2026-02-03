"""Orchestrator FastAPI service for HireWise-AI."""
from __future__ import annotations

import uuid
from typing import Dict, Any

from fastapi import FastAPI, HTTPException
from shared.schemas import MatchingRequest, ScreeningResult
from services.orchestrator.client import (
    JOB_REQUIREMENT_URL,
    RESUME_ANALYSIS_URL,
    MATCHING_URL,
    FAIRNESS_URL,
    EXPLANATION_URL,
    ESCALATION_URL,
    post_json,
)
from services.orchestrator.db import init_db, log_audit

app = FastAPI(title="HireWise Orchestrator Service")


@app.on_event("startup")
async def startup():
    init_db()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "orchestrator"}


@app.post("/api/match", response_model=ScreeningResult)
async def match_candidate(request: MatchingRequest):
    trace_id = str(uuid.uuid4())
    job_id = "job_001"
    candidate_id = request.resume.candidate_id

    try:
        job_requirements_output = await post_json(
            JOB_REQUIREMENT_URL,
            request.job_description.model_dump(),
        )

        resume_analysis_output = await post_json(
            RESUME_ANALYSIS_URL,
            request.resume.model_dump(),
        )

        matching_output = await post_json(
            MATCHING_URL,
            {
                "candidate_profile": resume_analysis_output.get("candidate_profile", {}),
                "structured_job_requirements": job_requirements_output.get(
                    "structured_job_requirements", {}
                ),
            },
        )

        fairness_output = await post_json(
            FAIRNESS_URL,
            {"matching_score": matching_output.get("matching_score", {})},
        )

        explanation_output = await post_json(
            EXPLANATION_URL,
            {
                "matching_score": matching_output.get("matching_score", {}),
                "fairness_audit": fairness_output.get("fairness_audit", {}),
                "candidate_profile": resume_analysis_output.get("candidate_profile", {}),
            },
        )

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

        log_audit(trace_id, job_id, candidate_id, trace)

        return ScreeningResult(
            candidate_id=candidate_id,
            job_id=job_id,
            action=decision.get("action", "ESCALATE"),
            score=matching_score,
            explanation=explanation,
            reasoning_trace=trace,
            should_escalate=decision.get("action") == "ESCALATE",
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Matching failed: {exc}") from exc
