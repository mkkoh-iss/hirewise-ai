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
    Header,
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
    create_screening_job,
    find_screening_by_idempotency_key,
    get_candidate,
    get_job,
    get_match,
    get_screening_job,
    init_db,
    list_candidates,
    list_jobs,
    list_matches,
    list_screening_jobs,
    log_audit,
    set_screening_job_failed,
)
from services.orchestrator.resume_parser import ResumeParseError, extract_text_from_upload, validate_text_input
from services.orchestrator.queue import get_queue, get_queue_length, get_queue_name
from services.orchestrator.tasks import run_screening_job

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))

@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="HireWise Orchestrator Service", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def _http_error(status: int, code: str, message: str) -> None:
    raise HTTPException(status_code=status, detail={"error_code": code, "message": message})


class MatchCreateRequest(BaseModel):
    job_id: int = Field(..., ge=1)
    candidate_id: str = Field(..., min_length=1, max_length=100)


class ScreeningCreateRequest(BaseModel):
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
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui(request, error=detail.get("message"))
        return _render_ui(request, error=str(detail))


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
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui(request, error=detail.get("message"))
        return _render_ui(request, error=str(detail))


@app.post("/ui/matches", response_class=HTMLResponse)
async def ui_create_match(
    request: Request,
    job_id: int = Form(...),
    candidate_id: str = Form(...),
):
    try:
        screening = await _create_screening(job_id, candidate_id, None)
        return _render_ui(
            request,
            screening=screening,
            message=f"Screening job #{screening['id']} queued",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui(request, error=detail.get("message"))
        return _render_ui(request, error=str(detail))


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
        _http_error(404, "MATCH_NOT_FOUND", "Match not found")
    return match


@app.post("/api/screenings")
async def api_create_screening(
    request: ScreeningCreateRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    screening = await _create_screening(request.job_id, request.candidate_id, idempotency_key)
    return screening


@app.get("/api/screenings")
async def api_list_screenings():
    return list_screening_jobs()


@app.get("/api/screenings/{screening_id}")
async def api_get_screening(screening_id: int):
    screening = get_screening_job(screening_id)
    if not screening:
        _http_error(404, "SCREENING_NOT_FOUND", "Screening job not found")
    return screening


@app.get("/api/queue")
async def api_get_queue_status():
    backlog = get_queue_length()
    return {
        "queue_name": get_queue_name(),
        "backlog": backlog,
        "available": backlog is not None,
    }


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
    screening: Dict[str, Any] | None = None,
) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(
        "index.html",
        {
            "request": request,
            "jobs": list_jobs(),
            "candidates": list_candidates(),
            "match": match,
            "screening": screening,
            "screenings": list_screening_jobs(),
            "queue_length": get_queue_length(),
            "queue_name": get_queue_name(),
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
        _http_error(400, "JOB_INVALID", "Job title and description are required")

    try:
        job_requirements_output = await post_json(
            JOB_REQUIREMENT_URL,
            job_desc.model_dump(),
        )
    except Exception as exc:
        _http_error(502, "JOB_REQUIREMENT_FAILED", f"Job requirement service failed: {exc}")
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
        _http_error(400, "CANDIDATE_ID_REQUIRED", "candidate_id is required")
    if len(candidate_id) > 100:
        _http_error(400, "CANDIDATE_ID_TOO_LONG", "candidate_id exceeds 100 characters")

    if resume_text and resume_file:
        _http_error(400, "CANDIDATE_INPUT_CONFLICT", "Provide either resume_text or resume_file, not both")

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
        _http_error(400, "RESUME_PARSE_FAILED", str(exc))

    try:
        return create_candidate(candidate_id, source_type, extracted_text)
    except sqlite3.IntegrityError as exc:
        _http_error(409, "CANDIDATE_EXISTS", "Candidate already exists")


async def _create_match(job_id: int, candidate_id: str) -> Dict[str, Any]:
    job = get_job(job_id)
    if not job:
        _http_error(404, "JOB_NOT_FOUND", "Job not found")

    candidate = get_candidate(candidate_id)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")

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
        _http_error(502, "DOWNSTREAM_FAILED", f"Downstream service failed: {exc}")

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


async def _create_screening(
    job_id: int,
    candidate_id: str,
    idempotency_key: str | None,
) -> Dict[str, Any]:
    job = get_job(job_id)
    if not job:
        _http_error(404, "JOB_NOT_FOUND", "Job not found")

    candidate = get_candidate(candidate_id)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")

    if idempotency_key:
        existing = find_screening_by_idempotency_key(idempotency_key)
        if existing:
            if existing["job_id"] != job_id or existing["candidate_id"] != candidate_id:
                _http_error(409, "IDEMPOTENCY_CONFLICT", "Idempotency key already used")
            return existing

    screening = create_screening_job(job_id, candidate_id, idempotency_key)
    try:
        queue = get_queue()
        queue.enqueue(run_screening_job, screening["id"])
    except Exception as exc:
        set_screening_job_failed(screening["id"], f"Queue enqueue failed: {exc}")
        _http_error(502, "QUEUE_FAILED", f"Queue enqueue failed: {exc}")

    return screening
