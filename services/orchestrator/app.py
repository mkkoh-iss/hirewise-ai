"""Orchestrator FastAPI service for HireWise-AI."""
from __future__ import annotations

import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from shared.schemas import JobDescription, MatchingRequest, Resume, ScreeningResult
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
    create_candidate,
    create_job,
    create_match,
    get_candidate,
    get_job,
    get_match,
    init_db,
    list_candidates,
    list_jobs,
    list_matches,
    log_audit,
)
from services.orchestrator.resume_parser import ResumeParseError, extract_text_from_upload, validate_text_input

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))

@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="HireWise Orchestrator Service", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


class MatchCreateRequest(BaseModel):
    job_id: int = Field(..., ge=1)
    candidate_id: str = Field(..., min_length=1, max_length=100)


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "orchestrator"}


@app.get("/ui", response_class=HTMLResponse)
async def ui_home(request: Request, match_id: Optional[int] = None):
    match = get_match(match_id) if match_id else None
    return _render_ui(request, match=match)


@app.post("/ui/jobs", response_class=HTMLResponse)
async def ui_create_job(
    request: Request,
    title: str = Form(...),
    description: str = Form(...),
    mandatory_skills: str = Form(""),
    preferred_skills: str = Form(""),
):
    try:
        job_desc = JobDescription(
            title=title.strip(),
            description=description.strip(),
            mandatory_skills=_parse_skills(mandatory_skills),
            preferred_skills=_parse_skills(preferred_skills),
        )
        created = await _create_job(job_desc)
        return _render_ui(request, message=f"Created job #{created['id']}")
    except HTTPException as exc:
        return _render_ui(request, error=str(exc.detail))


@app.post("/ui/candidates", response_class=HTMLResponse)
async def ui_create_candidate(
    request: Request,
    candidate_id: str = Form(...),
    resume_text: str = Form(""),
    resume_file: UploadFile | None = File(None),
):
    try:
        created = await _create_candidate(candidate_id, resume_text, resume_file)
        return _render_ui(request, message=f"Created candidate {created['candidate_id']}")
    except HTTPException as exc:
        return _render_ui(request, error=str(exc.detail))


@app.post("/ui/matches", response_class=HTMLResponse)
async def ui_create_match(
    request: Request,
    job_id: int = Form(...),
    candidate_id: str = Form(...),
):
    try:
        match = await _create_match(job_id, candidate_id)
        return _render_ui(request, match=match, message=f"Match #{match['id']} created")
    except HTTPException as exc:
        return _render_ui(request, error=str(exc.detail))


@app.post("/api/jobs")
async def api_create_job(job_desc: JobDescription):
    created = await _create_job(job_desc)
    return created


@app.get("/api/jobs")
async def api_list_jobs():
    return list_jobs()


@app.post("/api/candidates")
async def api_create_candidate(
    candidate_id: str = Form(...),
    resume_text: str = Form(""),
    resume_file: UploadFile | None = File(None),
):
    created = await _create_candidate(candidate_id, resume_text, resume_file)
    return {
        "id": created["id"],
        "candidate_id": created["candidate_id"],
        "source_type": created["source_type"],
        "created_at": created["created_at"],
    }


@app.get("/api/candidates")
async def api_list_candidates():
    candidates = list_candidates()
    return [
        {
            "id": candidate["id"],
            "candidate_id": candidate["candidate_id"],
            "source_type": candidate["source_type"],
            "created_at": candidate["created_at"],
        }
        for candidate in candidates
    ]


@app.post("/api/matches")
async def api_create_match(request: MatchCreateRequest):
    match = await _create_match(request.job_id, request.candidate_id)
    return match


@app.get("/api/matches")
async def api_list_matches():
    return list_matches()


@app.get("/api/matches/{match_id}")
async def api_get_match(match_id: int):
    match = get_match(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    return match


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


def _render_ui(
    request: Request,
    message: str | None = None,
    error: str | None = None,
    match: Dict[str, Any] | None = None,
) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(
        "index.html",
        {
            "request": request,
            "jobs": list_jobs(),
            "candidates": list_candidates(),
            "match": match,
            "message": message,
            "error": error,
        },
    )


def _parse_skills(raw: str) -> list[str]:
    if not raw:
        return []
    return [skill.strip() for skill in raw.split(",") if skill.strip()]


async def _create_job(job_desc: JobDescription) -> Dict[str, Any]:
    if not job_desc.title.strip() or not job_desc.description.strip():
        raise HTTPException(status_code=400, detail="Job title and description are required")

    try:
        job_requirements_output = await post_json(
            JOB_REQUIREMENT_URL,
            job_desc.model_dump(),
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Job requirement service failed: {exc}") from exc
    structured_requirements = job_requirements_output.get("structured_job_requirements", {})
    created = create_job(
        title=job_desc.title,
        description=job_desc.description,
        mandatory_skills=job_desc.mandatory_skills,
        preferred_skills=job_desc.preferred_skills,
        structured_requirements=structured_requirements,
    )
    return created


async def _create_candidate(
    candidate_id: str,
    resume_text: str,
    resume_file: UploadFile | None,
) -> Dict[str, Any]:
    candidate_id = candidate_id.strip()
    if not candidate_id:
        raise HTTPException(status_code=400, detail="candidate_id is required")
    if len(candidate_id) > 100:
        raise HTTPException(status_code=400, detail="candidate_id exceeds 100 characters")

    if resume_text and resume_file:
        raise HTTPException(status_code=400, detail="Provide either resume_text or resume_file, not both")

    try:
        if resume_file:
            extracted_text = extract_text_from_upload(resume_file)
            source_type = "file"
        elif resume_text:
            extracted_text = validate_text_input(resume_text)
            source_type = "text"
        else:
            raise ResumeParseError("Resume text or file is required.")
    except ResumeParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        return create_candidate(candidate_id, source_type, extracted_text)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="Candidate already exists") from exc


async def _create_match(job_id: int, candidate_id: str) -> Dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    candidate = get_candidate(candidate_id)
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found")

    trace_id = str(uuid.uuid4())

    resume_payload = Resume(
        candidate_id=candidate["candidate_id"],
        content=candidate["extracted_text"],
        skills=[],
        experience_years=0.0,
    ).model_dump()

    try:
        resume_analysis_output = await post_json(RESUME_ANALYSIS_URL, resume_payload)
        matching_output = await post_json(
            MATCHING_URL,
            {
                "candidate_profile": resume_analysis_output.get("candidate_profile", {}),
                "structured_job_requirements": job.get("structured_requirements", {}),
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
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Downstream service failed: {exc}") from exc

    decision = escalation_output.get("escalation_decision", {})
    matching_score = matching_output.get("matching_score", {}).get("score", 0)
    explanation = explanation_output.get("explanation", {}).get("summary", "")

    trace = {
        "job_requirement_interpretation": job.get("structured_requirements", {}),
        "resume_analysis": resume_analysis_output,
        "candidate_matching": matching_output,
        "fairness_review": fairness_output,
        "explanation": explanation_output,
        "escalation_decision": escalation_output,
        "trace_id": trace_id,
    }

    log_audit(trace_id, str(job_id), candidate_id, trace)

    screening_result = ScreeningResult(
        candidate_id=candidate_id,
        job_id=str(job_id),
        action=decision.get("action", "ESCALATE"),
        score=matching_score,
        explanation=explanation,
        reasoning_trace=trace,
        should_escalate=decision.get("action") == "ESCALATE",
    ).model_dump()

    return create_match(job_id, candidate_id, screening_result)
