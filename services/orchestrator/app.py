"""Orchestrator FastAPI service for HireWise-AI."""
from __future__ import annotations

import base64
import hmac
import logging
import os
import re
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
    count_reviews,
    count_screening_jobs,
    create_candidate,
    create_job,
    create_match,
    create_screening_job,
    find_screening_by_idempotency_key,
    get_candidate,
    get_job,
    get_match,
    get_review,
    get_review_by_screening_id,
    get_screening_job,
    init_db,
    list_candidates_paginated,
    list_jobs_paginated,
    list_matches_paginated,
    list_reviews_by_screening_ids,
    list_reviews_paginated,
    list_screening_jobs_paginated,
    log_audit,
    resolve_review_case,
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
IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
REVIEWER_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:@-]{3,80}$")
REVIEW_ALLOWED_ACTIONS = {"ACCEPT", "REJECT", "ESCALATE"}
REVIEW_ALLOWED_STATUSES = {"OPEN", "RESOLVED"}
REVIEW_MAX_NOTES_CHARS = int(os.getenv("REVIEW_MAX_NOTES_CHARS", "2000"))

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[os.getenv("RATE_LIMIT_DEFAULT", "60/minute")],
)
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_: FastAPI):
    _validate_security_config()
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
        has_ui_auth = UI_AUTH_ENABLED and _has_basic_auth(request)
        if not _has_api_key(request) and not has_ui_auth:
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
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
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


def _validate_security_config() -> None:
    if API_AUTH_ENABLED and not API_AUTH_KEY and not UI_AUTH_ENABLED:
        raise RuntimeError(
            "API_AUTH_ENABLED=true requires API_AUTH_KEY unless UI_AUTH_ENABLED is enabled."
        )
    if API_AUTH_KEY and len(API_AUTH_KEY) < 24:
        raise RuntimeError("API_AUTH_KEY must be at least 24 characters.")
    if UI_AUTH_ENABLED:
        if not UI_AUTH_PASSWORD:
            raise RuntimeError("UI_AUTH_ENABLED=true requires UI_AUTH_PASSWORD.")
        if len(UI_AUTH_PASSWORD) < 12:
            raise RuntimeError("UI_AUTH_PASSWORD must be at least 12 characters.")
        if not CSRF_COOKIE_SECURE:
            logger.warning(
                "CSRF_COOKIE_SECURE is disabled while UI auth is enabled; enable HTTPS and secure cookies."
            )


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


class ReviewResolveRequest(BaseModel):
    action: str = Field(..., min_length=1, max_length=20)
    reviewer_id: str = Field(..., min_length=3, max_length=80)
    reviewer_notes: str = Field(default="")


def _candidate_response(candidate: Dict[str, Any], include_resume: bool = False) -> Dict[str, Any]:
    payload = {
        "id": candidate["id"],
        "candidate_id": candidate["candidate_id"],
        "source_type": candidate["source_type"],
        "created_at": candidate["created_at"],
        "updated_at": candidate["updated_at"],
        "deleted_at": candidate.get("deleted_at"),
    }
    if include_resume:
        payload["extracted_text"] = candidate["extracted_text"]
    return payload


def _resolve_ai_action(screening: Dict[str, Any], review: Dict[str, Any] | None) -> str | None:
    result = screening.get("result") or {}
    screening_result = result.get("screening_result") if isinstance(result, dict) else {}
    action = screening_result.get("action") if isinstance(screening_result, dict) else None
    if isinstance(action, str) and action:
        return action.upper()
    if review and isinstance(review.get("ai_action"), str):
        return str(review["ai_action"]).upper()
    return None


def _review_response(review: Dict[str, Any], include_result: bool = False) -> Dict[str, Any]:
    payload = {
        "id": review["id"],
        "screening_id": review["screening_id"],
        "job_id": review["job_id"],
        "candidate_id": review["candidate_id"],
        "ai_action": review["ai_action"],
        "ai_score": review.get("ai_score"),
        "fairness_flags": review.get("fairness_flags", []),
        "status": review["status"],
        "reviewer_action": review.get("reviewer_action"),
        "reviewer_id": review.get("reviewer_id"),
        "created_at": review["created_at"],
        "updated_at": review["updated_at"],
        "resolved_at": review.get("resolved_at"),
    }
    if include_result:
        screening = get_screening_job(review["screening_id"])
        payload["screening_result"] = screening.get("result") if screening else None
        payload["reviewer_notes"] = review.get("reviewer_notes", "")
    return payload


def _screening_response(
    screening: Dict[str, Any],
    include_result: bool = False,
    review: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    if review is None:
        review = get_review_by_screening_id(screening["id"])
    ai_action = _resolve_ai_action(screening, review)
    final_action = ai_action
    if review and review.get("status") == "RESOLVED" and review.get("reviewer_action"):
        final_action = str(review["reviewer_action"]).upper()

    payload = {
        "id": screening["id"],
        "job_id": screening["job_id"],
        "candidate_id": screening["candidate_id"],
        "status": screening["status"],
        "stage": screening["stage"],
        "created_at": screening["created_at"],
        "started_at": screening["started_at"],
        "finished_at": screening["finished_at"],
        "idempotency_key": screening.get("idempotency_key"),
        "has_result": screening.get("result") is not None,
        "needs_human_review": bool(review and review.get("status") == "OPEN"),
        "review_id": review["id"] if review else None,
        "review_status": review.get("status") if review else None,
        "ai_action": ai_action,
        "final_action": final_action,
    }
    if include_result:
        payload["result"] = screening.get("result")
        payload["error"] = screening.get("error")
        payload["trace_id"] = screening.get("trace_id")
    elif screening["status"] == "FAILED":
        payload["error"] = "Screening failed. Check service logs for details."
    return payload


def _match_response(match: Dict[str, Any], include_result: bool = False) -> Dict[str, Any]:
    payload = {
        "id": match["id"],
        "job_id": match["job_id"],
        "candidate_id": match["candidate_id"],
        "created_at": match["created_at"],
        "has_result": "screening_result" in match and match["screening_result"] is not None,
    }
    if include_result:
        payload["screening_result"] = match.get("screening_result")
    return payload


def _is_loopback_request(request: Request) -> bool:
    host = (request.client.host if request.client else "").strip().lower()
    return host in {"127.0.0.1", "::1", "localhost", "testclient"}


def _can_access_sensitive_fields(request: Request) -> bool:
    if _has_api_key(request):
        return True
    if UI_AUTH_ENABLED and _has_basic_auth(request):
        return True
    return _is_loopback_request(request)


def _validate_idempotency_key(idempotency_key: str | None) -> str | None:
    if idempotency_key is None:
        return None
    cleaned = idempotency_key.strip()
    if not cleaned:
        return None
    if len(cleaned) > 128:
        _http_error(400, "IDEMPOTENCY_KEY_INVALID", "Idempotency key exceeds 128 characters")
    if not IDEMPOTENCY_KEY_PATTERN.fullmatch(cleaned):
        _http_error(
            400,
            "IDEMPOTENCY_KEY_INVALID",
            "Idempotency key must be 8-128 chars: letters, numbers, dot, colon, dash, underscore",
        )
    return cleaned


def _normalize_review_status(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().upper()
    if not cleaned:
        return None
    if cleaned not in REVIEW_ALLOWED_STATUSES:
        _http_error(400, "REVIEW_STATUS_INVALID", "review status must be OPEN or RESOLVED")
    return cleaned


def _normalize_review_action(raw: str) -> str:
    cleaned = (raw or "").strip().upper()
    if cleaned not in REVIEW_ALLOWED_ACTIONS:
        _http_error(400, "REVIEW_ACTION_INVALID", "review action must be ACCEPT, REJECT, or ESCALATE")
    return cleaned


def _normalize_reviewer_id(raw: str) -> str:
    cleaned = (raw or "").strip()
    if not REVIEWER_ID_PATTERN.fullmatch(cleaned):
        _http_error(
            400,
            "REVIEWER_ID_INVALID",
            "reviewer_id must be 3-80 chars using letters, numbers, dot, dash, underscore, colon, or @",
        )
    return cleaned


def _normalize_reviewer_notes(raw: str) -> str:
    cleaned = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > REVIEW_MAX_NOTES_CHARS:
        _http_error(
            400,
            "REVIEW_NOTES_TOO_LONG",
            f"reviewer_notes exceeds {REVIEW_MAX_NOTES_CHARS} characters",
        )
    return cleaned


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
    review_page = _safe_int(request.query_params.get("review_page"), 1)
    review_page_size = _safe_int(request.query_params.get("review_page_size"), 10)
    return _render_ui(
        request,
        match=match,
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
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
            return _render_ui(
                request,
                error=detail.get("message"),
                job_page=_safe_int(str(job_page), 1),
                job_page_size=_safe_int(str(job_page_size), 10),
                candidate_page=_safe_int(str(candidate_page), 1),
                candidate_page_size=_safe_int(str(candidate_page_size), 10),
                screening_page=_safe_int(str(screening_page), 1),
                screening_page_size=_safe_int(str(screening_page_size), 10),
                review_page=_safe_int(str(review_page), 1),
                review_page_size=_safe_int(str(review_page_size), 10),
            )
        return _render_ui(
            request,
            error=str(detail),
            job_page=_safe_int(str(job_page), 1),
            job_page_size=_safe_int(str(job_page_size), 10),
            candidate_page=_safe_int(str(candidate_page), 1),
            candidate_page_size=_safe_int(str(candidate_page_size), 10),
            screening_page=_safe_int(str(screening_page), 1),
            screening_page_size=_safe_int(str(screening_page_size), 10),
            review_page=_safe_int(str(review_page), 1),
            review_page_size=_safe_int(str(review_page_size), 10),
        )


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


@app.post("/ui/reviews/resolve", response_class=HTMLResponse)
async def ui_resolve_review(
    request: Request,
    csrf_token: str = Form(...),
    review_id: int = Form(...),
    reviewer_action: str = Form(...),
    reviewer_id: str = Form(...),
    reviewer_notes: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
):
    try:
        _require_csrf(request, csrf_token)
        resolved = _resolve_review(review_id, reviewer_action, reviewer_id, reviewer_notes)
        return _render_ui(
            request,
            message=f"Resolved review #{resolved['id']} with action {resolved['reviewer_action']}.",
            job_page=_safe_int(str(job_page), 1),
            job_page_size=_safe_int(str(job_page_size), 10),
            candidate_page=_safe_int(str(candidate_page), 1),
            candidate_page_size=_safe_int(str(candidate_page_size), 10),
            screening_page=_safe_int(str(screening_page), 1),
            screening_page_size=_safe_int(str(screening_page_size), 10),
            review_page=_safe_int(str(review_page), 1),
            review_page_size=_safe_int(str(review_page_size), 10),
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
    return _candidate_response(created, include_resume=False)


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
async def api_get_candidate(
    request: Request,
    candidate_id: str,
    include_resume: bool = Query(False),
):
    candidate = get_candidate(candidate_id)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
    if include_resume and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Sensitive candidate data requires authenticated access")
    return _candidate_response(candidate, include_resume=include_resume)


@app.patch("/api/candidates/{candidate_id}")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_update_candidate(
    request: Request,
    candidate_id: str,
    resume_text: str = Form(""),
    resume_file: UploadFile | None = File(None),
    include_resume: bool = Query(False),
):
    updated = await _update_candidate(candidate_id, resume_text, resume_file)
    if include_resume and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Sensitive candidate data requires authenticated access")
    return _candidate_response(updated, include_resume=include_resume)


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
async def api_create_match(
    request: Request,
    payload: MatchCreateRequest,
    include_result: bool = Query(False),
):
    match = await _create_match(payload.job_id, payload.candidate_id)
    if include_result and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Detailed matching results require authenticated access")
    return _match_response(match, include_result=include_result)


@app.get("/api/matches")
async def api_list_matches(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    include_result: bool = Query(False),
):
    if include_result and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Detailed matching results require authenticated access")
    total = count_matches()
    raw_items = list_matches_paginated(page, page_size)
    items = [_match_response(item, include_result=include_result) for item in raw_items]
    return _paginate(items, page, page_size, total)


@app.get("/api/matches/{match_id}")
async def api_get_match(
    request: Request,
    match_id: int,
    include_result: bool = Query(False),
):
    match = get_match(match_id)
    if not match:
        _http_error(404, "MATCH_NOT_FOUND", "Match not found")
    if include_result and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Detailed matching results require authenticated access")
    return _match_response(match, include_result=include_result)


@app.post("/api/screenings")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_create_screening(
    request: Request,
    payload: ScreeningCreateRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    validated_idempotency_key = _validate_idempotency_key(idempotency_key)
    screening = await _create_screening(payload.job_id, payload.candidate_id, validated_idempotency_key)
    return screening


@app.get("/api/screenings")
async def api_list_screenings(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    include_result: bool = Query(False),
):
    if include_result and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Detailed screening results require authenticated access")
    total = count_screening_jobs()
    raw_items = list_screening_jobs_paginated(page, page_size)
    review_map = list_reviews_by_screening_ids([item["id"] for item in raw_items])
    items = [
        _screening_response(item, include_result=include_result, review=review_map.get(item["id"]))
        for item in raw_items
    ]
    return _paginate(items, page, page_size, total)


@app.get("/api/screenings/{screening_id}")
async def api_get_screening(
    request: Request,
    screening_id: int,
    include_result: bool = Query(False),
):
    screening = get_screening_job(screening_id)
    if not screening:
        _http_error(404, "SCREENING_NOT_FOUND", "Screening job not found")
    if include_result and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Detailed screening results require authenticated access")
    review = get_review_by_screening_id(screening_id)
    return _screening_response(screening, include_result=include_result, review=review)


@app.get("/api/reviews")
async def api_list_reviews(
    request: Request,
    status: str | None = Query(None),
    job_id: int | None = Query(None, ge=1),
    candidate_id: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    include_result: bool = Query(False),
):
    if not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Review queue requires authenticated access")

    normalized_status = _normalize_review_status(status)
    normalized_candidate_id = candidate_id.strip() if candidate_id else None
    total = count_reviews(
        status=normalized_status,
        job_id=job_id,
        candidate_id=normalized_candidate_id,
    )
    rows = list_reviews_paginated(
        page=page,
        page_size=page_size,
        status=normalized_status,
        job_id=job_id,
        candidate_id=normalized_candidate_id,
    )
    items = [_review_response(row, include_result=include_result) for row in rows]
    return _paginate(items, page, page_size, total)


@app.get("/api/reviews/{review_id}")
async def api_get_review(
    request: Request,
    review_id: int,
    include_result: bool = Query(False),
):
    if not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Review queue requires authenticated access")

    review = get_review(review_id)
    if not review:
        _http_error(404, "REVIEW_NOT_FOUND", "Review case not found")
    return _review_response(review, include_result=include_result)


@app.post("/api/reviews/{review_id}/resolve")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_resolve_review(
    request: Request,
    review_id: int,
    payload: ReviewResolveRequest,
):
    if not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Review queue requires authenticated access")

    resolved = _resolve_review(
        review_id=review_id,
        reviewer_action=payload.action,
        reviewer_id=payload.reviewer_id,
        reviewer_notes=payload.reviewer_notes,
    )
    return _review_response(resolved, include_result=True)


@app.get("/api/queue")
async def api_get_queue_status():
    backlog = get_queue_length()
    return {
        "queue_name": get_queue_name(),
        "backlog": backlog,
        "available": backlog is not None,
    }


@app.post("/api/match", response_model=ScreeningResult)
@limiter.limit(os.getenv("RATE_LIMIT_MATCH", "20/minute"))
async def match_candidate(request: Request, payload: MatchingRequest):
    trace_id = str(uuid.uuid4())
    job_id = "job_001"
    candidate_id = payload.resume.candidate_id

    try:
        job_payload = payload.job_description.model_dump()
        job = {
            "id": job_id,
            "title": job_payload["title"],
            "description": job_payload["description"],
            "mandatory_skills": job_payload.get("mandatory_skills", []),
            "preferred_skills": job_payload.get("preferred_skills", []),
        }
        candidate = {
            "candidate_id": candidate_id,
            "extracted_text": payload.resume.content,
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
    except Exception:
        logger.exception("Legacy /api/match pipeline failed", extra={"trace_id": trace_id})
        _http_error(502, "MATCHING_PIPELINE_FAILED", "Matching pipeline failed")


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
    review_page: int = 1,
    review_page_size: int = 10,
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
    screening_rows = list_screening_jobs_paginated(screening_page, screening_page_size)
    screening_review_map = list_reviews_by_screening_ids([item["id"] for item in screening_rows])
    screenings = [
        _screening_response(item, include_result=False, review=screening_review_map.get(item["id"]))
        for item in screening_rows
    ]

    review_page = max(1, review_page)
    review_page_size = min(max(1, review_page_size), 50)
    review_total = count_reviews(status="OPEN")
    review_pages = max(1, (review_total + review_page_size - 1) // review_page_size)
    open_reviews = list_reviews_paginated(
        page=review_page,
        page_size=review_page_size,
        status="OPEN",
    )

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
        "review_page": review_page,
        "review_page_size": review_page_size,
        "review_pages": review_pages,
        "review_total": review_total,
        "open_reviews": open_reviews,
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
    except Exception:
        logger.exception("Job requirement service call failed")
        _http_error(502, "JOB_REQUIREMENT_FAILED", "Job requirement service is unavailable")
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
    except sqlite3.IntegrityError:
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
        logger.warning("Candidate generation failed with code %s", exc.code)
        safe_messages = {
            "OPENAI_NOT_CONFIGURED": "Candidate generation is unavailable: model provider is not configured",
            "OPENAI_FAILED": "Candidate generation service is unavailable",
            "OPENAI_INVALID_RESPONSE": "Candidate generation returned an invalid response",
            "OPENAI_VALIDATION_FAILED": "Candidate generation returned unusable content",
        }
        _http_error(status, exc.code, safe_messages.get(exc.code, "Candidate generation failed"))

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


def _resolve_review(
    review_id: int,
    reviewer_action: str,
    reviewer_id: str,
    reviewer_notes: str,
) -> Dict[str, Any]:
    review = get_review(review_id)
    if not review:
        _http_error(404, "REVIEW_NOT_FOUND", "Review case not found")
    if review["status"] != "OPEN":
        _http_error(409, "REVIEW_ALREADY_RESOLVED", "Review case is already resolved")

    normalized_action = _normalize_review_action(reviewer_action)
    normalized_reviewer_id = _normalize_reviewer_id(reviewer_id)
    normalized_notes = _normalize_reviewer_notes(reviewer_notes)

    resolved = resolve_review_case(
        review_id=review_id,
        reviewer_action=normalized_action,
        reviewer_notes=normalized_notes,
        reviewer_id=normalized_reviewer_id,
    )
    if not resolved:
        # Protect against a concurrent resolver racing this request.
        _http_error(409, "REVIEW_ALREADY_RESOLVED", "Review case is already resolved")
    return resolved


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
    except Exception:
        logger.exception("Synchronous matching failed", extra={"job_id": job_id, "candidate_id": candidate_id})
        _http_error(502, "DOWNSTREAM_FAILED", "Downstream service failed")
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

    try:
        screening = create_screening_job(job_id, candidate_id, idempotency_key)
    except sqlite3.IntegrityError:
        if idempotency_key:
            existing = find_screening_by_idempotency_key(idempotency_key)
            if existing and existing["job_id"] == job_id and existing["candidate_id"] == candidate_id:
                return existing
            _http_error(409, "IDEMPOTENCY_CONFLICT", "Idempotency key already used")
        _http_error(409, "SCREENING_EXISTS", "Screening already exists")
    try:
        queue = get_queue()
        queue.enqueue(run_screening_job, screening["id"])
    except Exception:
        logger.exception("Queue enqueue failed", extra={"screening_id": screening["id"]})
        set_screening_job_failed(screening["id"], "Queue enqueue failed")
        _http_error(502, "QUEUE_FAILED", "Queue unavailable. Please retry.")

    return screening
