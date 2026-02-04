"""Orchestrator FastAPI service for HireWise-AI."""
from __future__ import annotations

import base64
import hmac
import os
import secrets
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
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address

from shared.schemas import JobDescription, MatchingRequest, ScreeningResult
from services.orchestrator.agentic import AGENT_PROFILES, build_agent_order, run_agentic_pipeline
from services.orchestrator.client import JOB_REQUIREMENT_URL, post_json
from services.orchestrator.db import (
    count_candidates,
    count_jobs,
    count_matches,
    count_screening_jobs,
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
    list_candidates_paginated,
    list_jobs_paginated,
    list_matches_paginated,
    list_screening_jobs_paginated,
    log_audit,
    soft_delete_candidate,
    set_screening_job_failed,
    update_candidate_resume,
)
from services.orchestrator.generation import (
    GenerationError,
    GenerationRequest,
    build_candidate_id,
    generate_candidates,
)
from services.orchestrator.resume_parser import ResumeParseError, extract_text_from_upload, validate_text_input
from services.orchestrator.queue import get_queue, get_queue_length, get_queue_name
from services.orchestrator.tasks import run_screening_job

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))
CSRF_COOKIE_NAME = "csrf_token"
CSRF_COOKIE_SECURE = os.getenv("CSRF_COOKIE_SECURE", "false").lower() in ("1", "true", "yes")

API_AUTH_ENABLED = os.getenv("API_AUTH_ENABLED", "false").lower() in ("1", "true", "yes")
API_AUTH_KEY = os.getenv("API_AUTH_KEY", "").strip()
UI_AUTH_ENABLED = os.getenv("UI_AUTH_ENABLED", "false").lower() in ("1", "true", "yes")
UI_AUTH_USERNAME = os.getenv("UI_AUTH_USERNAME", "admin").strip()
UI_AUTH_PASSWORD = os.getenv("UI_AUTH_PASSWORD", "").strip()

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[os.getenv("RATE_LIMIT_DEFAULT", "60/minute")],
)

@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="HireWise Orchestrator Service", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/static") or path == "/health":
        return await call_next(request)

    if API_AUTH_ENABLED and (path.startswith("/api") or path in {"/docs", "/openapi.json"}):
        if not _has_api_key(request):
            return JSONResponse(status_code=401, content={"detail": "Unauthorized"})

    if UI_AUTH_ENABLED and path.startswith("/ui"):
        if not _has_basic_auth(request):
            response = Response(status_code=401)
            response.headers["WWW-Authenticate"] = "Basic"
            return response

    return await call_next(request)


def _http_error(status: int, code: str, message: str) -> None:
    raise HTTPException(status_code=status, detail={"error_code": code, "message": message})


def _has_api_key(request: Request) -> bool:
    header = request.headers.get("Authorization", "")
    api_key = ""
    if header.lower().startswith("bearer "):
        api_key = header.split(" ", 1)[1].strip()
    if not api_key:
        api_key = request.headers.get("X-API-Key", "").strip()
    if not API_AUTH_KEY:
        return False
    return hmac.compare_digest(api_key, API_AUTH_KEY)


def _has_basic_auth(request: Request) -> bool:
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("basic "):
        return False
    encoded = header.split(" ", 1)[1].strip()
    try:
        decoded = base64.b64decode(encoded).decode("utf-8")
    except Exception:
        return False
    if ":" not in decoded:
        return False
    username, password = decoded.split(":", 1)
    return hmac.compare_digest(username, UI_AUTH_USERNAME) and hmac.compare_digest(
        password, UI_AUTH_PASSWORD
    )


def _get_csrf_token(request: Request) -> tuple[str, bool]:
    token = request.cookies.get(CSRF_COOKIE_NAME)
    if token:
        return token, False
    return secrets.token_urlsafe(32), True


def _require_csrf(request: Request, token: str) -> None:
    cookie = request.cookies.get(CSRF_COOKIE_NAME)
    if not cookie or not token or not hmac.compare_digest(cookie, token):
        _http_error(403, "CSRF_FAILED", "Invalid CSRF token")


class MatchCreateRequest(BaseModel):
    job_id: int = Field(..., ge=1)
    candidate_id: str = Field(..., min_length=1, max_length=100)


class ScreeningCreateRequest(BaseModel):
    job_id: int = Field(..., ge=1)
    candidate_id: str = Field(..., min_length=1, max_length=100)


class CandidateGenerateRequest(BaseModel):
    role_target: str = Field(..., min_length=1, max_length=120)
    seniority: str = Field(..., min_length=1, max_length=40)
    experience_years: float | None = Field(default=None, ge=0, le=50)
    skills: list[str] = Field(default_factory=list)
    location: str = Field(..., min_length=1, max_length=120)
    count: int = Field(1, ge=1, le=10)
    candidate_id_prefix: str | None = Field(default=None, max_length=40)


@app.get("/health")
@limiter.exempt
async def health_check():
    return {"status": "healthy", "service": "orchestrator"}


@app.get("/ui", response_class=HTMLResponse)
async def ui_home(request: Request, match_id: Optional[int] = None):
    match = get_match(match_id) if match_id else None
    job_page = _safe_int(request.query_params.get("job_page"), 1)
    job_page_size = _safe_int(request.query_params.get("job_page_size"), 10)
    candidate_page = _safe_int(request.query_params.get("candidate_page"), 1)
    candidate_page_size = _safe_int(request.query_params.get("candidate_page_size"), 10)
    screening_page = _safe_int(request.query_params.get("screening_page"), 1)
    screening_page_size = _safe_int(request.query_params.get("screening_page_size"), 10)
    return _render_ui(
        request,
        match=match,
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
    )


@app.post("/ui/jobs", response_class=HTMLResponse)
async def ui_create_job(
    request: Request,
    csrf_token: str = Form(...),
    title: str = Form(...),
    description: str = Form(...),
    mandatory_skills: str = Form(""),
    preferred_skills: str = Form(""),
):
    try:
        _require_csrf(request, csrf_token)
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
    csrf_token: str = Form(...),
    candidate_id: str = Form(...),
    resume_text: str = Form(""),
    resume_file: UploadFile | None = File(None),
):
    try:
        _require_csrf(request, csrf_token)
        created = await _create_candidate(candidate_id, resume_text, resume_file)
        return _render_ui(request, message=f"Created candidate {created['candidate_id']}")
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui(request, error=detail.get("message"))
        return _render_ui(request, error=str(detail))


@app.post("/ui/candidates/generate", response_class=HTMLResponse)
async def ui_generate_candidate(
    request: Request,
    csrf_token: str = Form(...),
    role_target: str = Form(...),
    seniority: str = Form("mid"),
    experience_years: float | None = Form(None),
    skills: str = Form(""),
    location: str = Form("Remote"),
    count: int = Form(1),
    candidate_id_prefix: str = Form(""),
):
    try:
        _require_csrf(request, csrf_token)
        generate_request = CandidateGenerateRequest(
            role_target=role_target.strip(),
            seniority=seniority.strip() or "mid",
            experience_years=experience_years,
            skills=_parse_skills(skills),
            location=location.strip() or "Remote",
            count=count,
            candidate_id_prefix=candidate_id_prefix.strip() or None,
        )
        created = await _generate_candidates(generate_request)
        return _render_ui(
            request,
            message=f"Generated {len(created)} candidate(s).",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui(request, error=detail.get("message"))
        return _render_ui(request, error=str(detail))


@app.post("/ui/candidates/edit", response_class=HTMLResponse)
async def ui_update_candidate(
    request: Request,
    csrf_token: str = Form(...),
    candidate_id: str = Form(...),
    resume_text: str = Form(""),
    resume_file: UploadFile | None = File(None),
):
    try:
        _require_csrf(request, csrf_token)
        updated = await _update_candidate(candidate_id, resume_text, resume_file)
        return _render_ui(
            request,
            message=f"Updated candidate {updated['candidate_id']}.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui(request, error=detail.get("message"))
        return _render_ui(request, error=str(detail))


@app.post("/ui/candidates/delete", response_class=HTMLResponse)
async def ui_delete_candidate(
    request: Request,
    csrf_token: str = Form(...),
    candidate_id: str = Form(...),
):
    try:
        _require_csrf(request, csrf_token)
        _delete_candidate(candidate_id)
        return _render_ui(
            request,
            message=f"Deleted candidate {candidate_id}.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui(request, error=detail.get("message"))
        return _render_ui(request, error=str(detail))


@app.post("/ui/matches", response_class=HTMLResponse)
async def ui_create_match(
    request: Request,
    csrf_token: str = Form(...),
    job_id: int = Form(...),
    candidate_id: str = Form(...),
):
    try:
        _require_csrf(request, csrf_token)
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
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_create_job(request: Request, job_desc: JobDescription):
    created = await _create_job(job_desc)
    return created


@app.get("/api/jobs")
async def api_list_jobs(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    total = count_jobs()
    items = list_jobs_paginated(page, page_size)
    return _paginate(items, page, page_size, total)


@app.post("/api/candidates")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_create_candidate(
    request: Request,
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
        "updated_at": created["updated_at"],
    }


@app.get("/api/candidates")
async def api_list_candidates(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    total = count_candidates()
    candidates = list_candidates_paginated(page, page_size)
    items = [
        {
            "id": candidate["id"],
            "candidate_id": candidate["candidate_id"],
            "source_type": candidate["source_type"],
            "created_at": candidate["created_at"],
            "updated_at": candidate["updated_at"],
        }
        for candidate in candidates
    ]
    return _paginate(items, page, page_size, total)


@app.get("/api/candidates/{candidate_id}")
async def api_get_candidate(candidate_id: str):
    candidate = get_candidate(candidate_id)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
    return candidate


@app.patch("/api/candidates/{candidate_id}")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_update_candidate(
    request: Request,
    candidate_id: str,
    resume_text: str = Form(""),
    resume_file: UploadFile | None = File(None),
):
    updated = await _update_candidate(candidate_id, resume_text, resume_file)
    return updated


@app.delete("/api/candidates/{candidate_id}", status_code=204)
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_delete_candidate(request: Request, candidate_id: str):
    _delete_candidate(candidate_id)
    return None


@app.post("/api/candidates/generate")
@limiter.limit(os.getenv("RATE_LIMIT_GENERATE", "10/minute"))
async def api_generate_candidates(request: Request, payload: CandidateGenerateRequest):
    created = await _generate_candidates(payload)
    return {
        "count": len(created),
        "items": created,
    }


@app.post("/api/matches")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_create_match(request: Request, payload: MatchCreateRequest):
    match = await _create_match(payload.job_id, payload.candidate_id)
    return match


@app.get("/api/matches")
async def api_list_matches(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    total = count_matches()
    items = list_matches_paginated(page, page_size)
    return _paginate(items, page, page_size, total)


@app.get("/api/matches/{match_id}")
async def api_get_match(match_id: int):
    match = get_match(match_id)
    if not match:
        _http_error(404, "MATCH_NOT_FOUND", "Match not found")
    return match


@app.post("/api/screenings")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_create_screening(
    request: Request,
    payload: ScreeningCreateRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    screening = await _create_screening(payload.job_id, payload.candidate_id, idempotency_key)
    return screening


@app.get("/api/screenings")
async def api_list_screenings(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    total = count_screening_jobs()
    items = list_screening_jobs_paginated(page, page_size)
    return _paginate(items, page, page_size, total)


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
        job_payload = request.job_description.model_dump()
        job = {
            "id": job_id,
            "title": job_payload["title"],
            "description": job_payload["description"],
            "mandatory_skills": job_payload.get("mandatory_skills", []),
            "preferred_skills": job_payload.get("preferred_skills", []),
        }
        candidate = {
            "candidate_id": candidate_id,
            "extracted_text": request.resume.content,
        }

        result = await run_agentic_pipeline(
            job=job,
            candidate=candidate,
            trace_id=trace_id,
            job_id=job_id,
            post_json=post_json,
        )

        log_audit(trace_id, job_id, candidate_id, result["trace"])

        return result["screening_result"]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Matching failed: {exc}") from exc


def _render_ui(
    request: Request,
    message: str | None = None,
    error: str | None = None,
    match: Dict[str, Any] | None = None,
    screening: Dict[str, Any] | None = None,
    job_page: int = 1,
    job_page_size: int = 10,
    candidate_page: int = 1,
    candidate_page_size: int = 10,
    screening_page: int = 1,
    screening_page_size: int = 10,
) -> HTMLResponse:
    csrf_token, should_set_cookie = _get_csrf_token(request)
    agent_order = build_agent_order() + ["completed"]
    agent_meta = {
        key: {"label": profile["name"], "role": profile["role"]}
        for key, profile in AGENT_PROFILES.items()
    }
    agent_meta["queued"] = {"label": "Queued", "role": "Waiting for a worker to start."}
    agent_meta["running"] = {"label": "Starting", "role": "Preparing the screening pipeline."}
    agent_meta["failed"] = {"label": "Failed", "role": "Screening halted before completion."}
    agent_meta["completed"] = {"label": "Completed", "role": "Screening finished successfully."}
    job_page = max(1, job_page)
    job_page_size = min(max(1, job_page_size), 50)
    job_total = count_jobs()
    job_pages = max(1, (job_total + job_page_size - 1) // job_page_size)
    jobs = list_jobs_paginated(job_page, job_page_size)

    candidate_page = max(1, candidate_page)
    candidate_page_size = min(max(1, candidate_page_size), 50)
    candidate_total = count_candidates()
    candidate_pages = max(1, (candidate_total + candidate_page_size - 1) // candidate_page_size)
    candidates = list_candidates_paginated(candidate_page, candidate_page_size)

    screening_page = max(1, screening_page)
    screening_page_size = min(max(1, screening_page_size), 50)
    screening_total = count_screening_jobs()
    screening_pages = max(1, (screening_total + screening_page_size - 1) // screening_page_size)
    screenings = list_screening_jobs_paginated(screening_page, screening_page_size)

    context = {
        "request": request,
        "agent_order": agent_order,
        "agent_meta": agent_meta,
        "jobs": jobs,
        "candidates": candidates,
        "match": match,
        "screening": screening,
        "screenings": screenings,
        "queue_length": get_queue_length(),
        "queue_name": get_queue_name(),
        "job_page": job_page,
        "job_page_size": job_page_size,
        "job_pages": job_pages,
        "job_total": job_total,
        "candidate_page": candidate_page,
        "candidate_page_size": candidate_page_size,
        "candidate_pages": candidate_pages,
        "candidate_total": candidate_total,
        "screening_page": screening_page,
        "screening_page_size": screening_page_size,
        "screening_pages": screening_pages,
        "screening_total": screening_total,
        "csrf_token": csrf_token,
        "message": message,
        "error": error,
    }
    response = TEMPLATES.TemplateResponse("index.html", context)
    if should_set_cookie:
        response.set_cookie(
            CSRF_COOKIE_NAME,
            csrf_token,
            httponly=True,
            samesite="Lax",
            secure=CSRF_COOKIE_SECURE,
        )
    return response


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


async def _update_candidate(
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

    if resume_file:
        source_type = "file"
        try:
            extracted_text = extract_text_from_upload(resume_file)
        except ResumeParseError as exc:
            _http_error(400, "RESUME_PARSE_FAILED", str(exc))
    elif resume_text:
        source_type = "text"
        extracted_text = validate_text_input(resume_text)
    else:
        _http_error(400, "RESUME_REQUIRED", "Resume text or file is required.")

    updated = update_candidate_resume(candidate_id, source_type, extracted_text)
    if not updated:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
    return updated


def _delete_candidate(candidate_id: str) -> None:
    candidate_id = candidate_id.strip()
    if not candidate_id:
        _http_error(400, "CANDIDATE_ID_REQUIRED", "candidate_id is required")
    if not soft_delete_candidate(candidate_id):
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")


async def _generate_candidates(request: CandidateGenerateRequest) -> list[Dict[str, Any]]:
    max_chars = int(os.getenv("MAX_TEXT_CHARS", "50000"))
    try:
        generated = await generate_candidates(
            GenerationRequest(
                role_target=request.role_target,
                seniority=request.seniority,
                experience_years=request.experience_years,
                skills=request.skills,
                location=request.location,
                count=request.count,
            ),
            max_resume_chars=max_chars,
        )
    except GenerationError as exc:
        status = 503 if exc.code == "OPENAI_NOT_CONFIGURED" else 502
        _http_error(status, exc.code, str(exc))

    created_items: list[Dict[str, Any]] = []
    for candidate in generated:
        retries = 0
        created = None
        while retries < 3 and created is None:
            candidate_id = build_candidate_id(request.candidate_id_prefix)
            try:
                created = create_candidate(candidate_id, "generated", candidate.resume_text)
            except sqlite3.IntegrityError:
                retries += 1
        if created is None:
            _http_error(409, "CANDIDATE_EXISTS", "Failed to generate unique candidate_id")
        created_items.append(
            {
                "candidate_id": created["candidate_id"],
                "persona_name": candidate.candidate_name,
                "role_target": candidate.role_target,
                "location": candidate.location,
                "experience_years": candidate.experience_years,
                "skills": candidate.skills,
                "resume_text": candidate.resume_text,
                "created_at": created["created_at"],
            }
        )
    return created_items


def _paginate(items: list[Dict[str, Any]], page: int, page_size: int, total: int) -> Dict[str, Any]:
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
    }


def _safe_int(raw: str | None, default: int) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    if value < 1:
        return default
    return value


async def _create_match(job_id: int, candidate_id: str) -> Dict[str, Any]:
    job = get_job(job_id)
    if not job:
        _http_error(404, "JOB_NOT_FOUND", "Job not found")

    candidate = get_candidate(candidate_id)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")

    trace_id = str(uuid.uuid4())

    try:
        result = await run_agentic_pipeline(
            job=job,
            candidate=candidate,
            trace_id=trace_id,
            job_id=str(job_id),
            post_json=post_json,
        )
    except Exception as exc:
        _http_error(502, "DOWNSTREAM_FAILED", f"Downstream service failed: {exc}")
    log_audit(trace_id, str(job_id), candidate_id, result["trace"])

    return create_match(job_id, candidate_id, result["screening_result"])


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
