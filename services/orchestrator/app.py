"""Orchestrator FastAPI service for HireWise-AI."""
from __future__ import annotations

from dotenv import load_dotenv
import os
import base64
import binascii
import hashlib
import hmac
import asyncio
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections import Counter, defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Literal, Optional, TypeVar, cast
from urllib.parse import urlencode
import httpx
from redis import exceptions as redis_exceptions

from fastapi import (
    Body,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    APIRouter
)
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address

from shared.schemas import (
    AppealRequest as SharedAppealRequest,
    ApplicationMode,
    ApplicationStatus,
    BiasIncidentRequest as SharedBiasIncidentRequest,
    JobDescription,
    MatchingRequest,
    OverrideRequest as SharedOverrideRequest,
    ScreeningResult,
    UserRole,
)
from shared.internal_auth import get_internal_service_auth_token
from shared.skill_matching import (
    extract_skills_from_text,
    find_requirement_mentions_in_text,
    match_skills,
    normalize_skill,
    transferable_groups,
    transferable_pair_group,
)
from shared.scoring_profiles import infer_role_family, resolve_auto_review_thresholds
from services.orchestrator.auth import (
    AuthValidationError,
    hash_password,
    hash_token,
    is_timestamp_expired,
    new_session_tokens,
    normalize_email,
    parse_utc_timestamp,
    sanitize_user_agent,
    utc_now,
    validate_password_strength,
    verify_password,
)
from services.orchestrator.agentic import AGENT_PROFILES, build_agent_order
from services.orchestrator.client import (
    JOB_REQUIREMENT_URL,
    SSE_EVALUATE_V2_URL,
    SSE_REPLAY_URL,
    close_http_clients,
    get_json,
    post_json,
    post_sse_json_stream,
)
from services.orchestrator import retention as retention_helpers
from services.orchestrator.db import (
    TIMELINE_EVENT_MODEL_VERSION,
    TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE,
    TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL,
    append_audit_chain_event,
    archive_candidate,
    archive_job,
    archive_screening_job,
    close_job,
    count_job_applications,
    count_candidates,
    count_candidate_applications,
    count_jobs,
    count_matches,
    count_final_decisions,
    count_open_jobs,
    count_reviews,
    count_screening_jobs,
    count_auto_match_runs_for_candidate,
    create_ui_backlog_item,
    create_ui_events,
    create_ux_feedback,
    delete_ui_backlog_item,
    get_ui_backlog_item,
    create_application,
    create_appeal,
    create_auto_match_run,
    create_auto_match_suggestions,
    create_bias_incident,
    cancel_job_generation_job,
    cancel_candidate_generation_job,
    create_candidate,
    create_candidate_generation_job,
    create_job_generation_job,
    create_false_negative_feedback,
    create_final_decision,
    create_job_closure_event,
    create_recommendation_package,
    create_review_approval,
    create_review_override,
    create_ranking_snapshot,
    create_job,
    create_match,
    create_session,
    create_screening_job,
    create_user,
    delete_applications_by_ids,
    delete_expired_sessions,
    find_screening_by_idempotency_key,
    get_application_by_id,
    get_candidate,
    get_candidate_by_owner_user_id,
    get_candidate_generation_job,
    get_candidate_generation_job_by_public_id,
    get_job_generation_job,
    get_job_generation_job_by_public_id,
    get_policy_guardrail_state,
    get_auto_match_run_for_candidate,
    get_job,
    get_job_by_public_id,
    get_match,
    get_recommendation_package,
    get_recommendation_package_by_review_id,
    get_final_decision_by_review_id,
    get_ranking_snapshot,
    get_ranking_snapshot_by_watermark,
    get_rankable_screenings_watermark,
    get_review_assignment,
    get_resume_pool_entry,
    get_review,
    get_review_by_public_id,
    get_review_by_screening_id,
    get_session_by_id,
    get_session_by_access_token_hash,
    get_session_by_refresh_token_hash,
    get_screening_job,
    get_screening_job_by_public_id,
    get_user_by_email,
    get_user_by_id,
    get_workflow_observability_snapshot,
    has_active_screenings_for_candidate,
    has_active_screenings_for_job,
    has_any_screenings_for_candidate,
    has_any_screenings_for_job,
    init_db,
    list_auto_match_runs_for_candidate,
    list_audit_chain_events,
    list_auto_match_suggestions,
    list_false_negative_feedback,
    list_candidate_applications_paginated,
    list_job_applications_paginated,
    list_candidates,
    list_candidate_generation_jobs,
    list_job_generation_jobs,
    list_candidates_by_ids,
    list_candidates_paginated,
    list_final_decisions_paginated,
    list_final_decisions_by_review_ids,
    list_jobs,
    list_jobs_paginated,
    list_matches_keyset,
    list_matches_paginated,
    list_open_jobs_for_candidate_limit,
    list_open_jobs_for_candidate_paginated,
    list_bias_incidents,
    list_policy_guardrail_incidents,
    list_review_approvals,
    list_review_overrides,
    list_review_requirement_labels,
    list_review_requirement_labels_by_review_ids,
    list_review_assignment_events,
    list_review_assignments_by_review_ids,
    list_rankable_screenings_for_job,
    list_recommendation_packages_by_review_ids,
    list_reviews_keyset,
    list_sessions_by_user,
    list_users_by_role,
    list_reviews_by_screening_ids,
    list_reviews_paginated,
    list_ui_backlog_items,
    update_ui_backlog_item,
    list_ui_events_window,
    list_ui_event_totals_by_name,
    list_ui_event_totals_by_route,
    list_screening_results_by_ids,
    list_screening_results_since,
    list_screening_jobs_keyset,
    list_screening_jobs_paginated,
    list_screening_timeline_events,
    log_audit,
    purge_candidate,
    purge_job,
    purge_screening_job,
    purge_screening_jobs_by_ids,
    reset_user_login_failures,
    resolve_review_case,
    assign_review,
    revoke_other_sessions_for_user,
    revoke_session,
    revoke_sessions_for_user,
    set_candidate_owner_user_id,
    set_screening_job_failed,
    set_candidate_generation_job_failed,
    set_job_generation_job_failed,
    touch_session,
    update_job,
    update_application_status,
    update_applications_for_job_status,
    upsert_review_requirement_label,
    update_user_password,
    update_auto_match_run_decision,
    update_auto_match_suggestion_decisions,
    update_candidate_resume,
    update_resume_pool_status,
    upsert_resume_pool_entry,
    update_user_login_failure_state,
    validate_sqlite_tuning_config,
    verify_audit_chain,
)
from services.orchestrator.generation import (
    GenerationError,
    GenerationRequest,
    build_candidate_id,
    generate_candidates,
    generate_job_draft,
    summarize_resume_text_for_storage,
)
from services.orchestrator.engine import run_orchestration_pipeline, validate_orchestration_runtime_config
from services.orchestrator.contracts import (
    evaluate_admin_operations_contract,
    evaluate_candidate_workflows_contract,
    evaluate_decision_intelligence_contract,
    evaluate_foundation_contract,
)
from services.orchestrator.resume_parser import ResumeParseError, extract_text_from_upload, validate_text_input
from services.orchestrator.queue import (
    get_candidate_generation_queue,
    get_queue,
    get_queue_length,
    get_queue_name,
)
from services.orchestrator.tasks import (
    apply_recommendation_verification_result,
    run_candidate_generation_job,
    run_job_generation_job,
    run_screening_job,
)
from services.orchestrator.recommendation_trust import evaluate_and_verify_screening_recommendation
from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    get_openai_settings,
    safe_json_loads,
    validate_openai_runtime_config,
)
from shared.restricted_reasoning import decrypt_restricted_payload

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# ---------------------------------------------------------------------------
# Jinja filter: humanize machine-readable constants for the UI
# ---------------------------------------------------------------------------
_HUMANIZE_MAP: dict[str, str] = {
    # Approval states
    "PENDING_APPROVAL_1": "Pending Approval",
    "PENDING_APPROVAL_2": "Pending Final Approval",
    "APPROVED_FINAL": "Approved",
    "REJECTED_FINAL": "Rejected",
    # Recommendation / verifier statuses
    "TRUSTED": "Verified",
    "UNTRUSTED_OUTPUT": "Unverified",
    "UNKNOWN": "Unknown",
    # Screening statuses
    "SUCCEEDED": "Succeeded",
    "FAILED": "Failed",
    "QUEUED": "Queued",
    "RUNNING": "Running",
    "PENDING": "Pending",
    "IN_PROGRESS": "In Progress",
    "COMPLETED": "Completed",
    "RETRYING": "Retrying",
    "BLOCKED": "Blocked",
    "ESCALATED": "Escalated",
    # Review statuses
    "OPEN": "Open",
    "RESOLVED": "Resolved",
    # Guardrail / release statuses
    "BREACHED": "Breached",
    "DISABLED": "Disabled",
    "HEALTHY": "Healthy",
    "HOLD": "Hold",
    "READY": "Ready",
    # Evidence statuses
    "SUFFICIENT": "Sufficient",
    "INSUFFICIENT": "Insufficient",
    "MISSING": "Missing",
    # Fairness routing reasons
    "FAIRNESS_CLEAR": "Fairness Clear",
    "FAIRNESS_REVIEW_REQUIRED": "Fairness Review Required",
    "FAIRNESS_HARD_GATE": "Fairness Gate Applied",
    # Decision actions
    "ACCEPT": "Accept",
    "REJECT": "Reject",
    "ESCALATE": "Escalate",
}


def _humanize(value: object) -> str:
    """Convert SCREAMING_SNAKE_CASE machine constants to human-readable text."""
    text = str(value or "").strip()
    if not text:
        return ""
    mapped = _HUMANIZE_MAP.get(text)
    if mapped:
        return mapped
    # Generic fallback: replace underscores with spaces and title-case
    return text.replace("_", " ").title()


TEMPLATES.env.filters["humanize"] = _humanize
FAVICON_SVG_PATH = BASE_DIR / "static" / "favicon.svg"
FAVICON_ICO_PATH = BASE_DIR / "static" / "favicon.ico"
APPLE_TOUCH_ICON_PATH = BASE_DIR / "static" / "apple-touch-icon.png"
WEBMANIFEST_PATH = BASE_DIR / "static" / "manifest.webmanifest"
SAFARI_PINNED_TAB_PATH = BASE_DIR / "static" / "safari-pinned-tab.svg"
CSRF_COOKIE_NAME = "csrf_token"
CSRF_COOKIE_SECURE = os.getenv("CSRF_COOKIE_SECURE", "true").lower() in ("1", "true", "yes")

_DEPRECATED_ENV_ALIASES_IN_USE: list[tuple[str, str]] = []


def _env_bool_with_deprecated_alias(canonical_name: str, alias_name: str, default: bool) -> bool:
    raw_value = os.getenv(canonical_name)
    if raw_value is not None:
        return raw_value.lower() in ("1", "true", "yes")
    legacy_value = os.getenv(alias_name)
    if legacy_value is not None:
        _DEPRECATED_ENV_ALIASES_IN_USE.append((alias_name, canonical_name))
        return legacy_value.lower() in ("1", "true", "yes")
    return default


def _env_text_with_deprecated_alias(canonical_name: str, alias_name: str, default: str = "") -> str:
    raw_value = os.getenv(canonical_name)
    if raw_value is not None:
        return raw_value.strip()
    legacy_value = os.getenv(alias_name)
    if legacy_value is not None:
        _DEPRECATED_ENV_ALIASES_IN_USE.append((alias_name, canonical_name))
        return legacy_value.strip()
    return default


BREAK_GLASS_API_AUTH_ENABLED = _env_bool_with_deprecated_alias(
    "BREAK_GLASS_API_AUTH_ENABLED",
    "API_AUTH_ENABLED",
    False,
)
BREAK_GLASS_API_AUTH_KEY = _env_text_with_deprecated_alias(
    "BREAK_GLASS_API_AUTH_KEY",
    "API_AUTH_KEY",
)
BREAK_GLASS_UI_BASIC_AUTH_ENABLED = _env_bool_with_deprecated_alias(
    "BREAK_GLASS_UI_BASIC_AUTH_ENABLED",
    "UI_AUTH_ENABLED",
    False,
)
BREAK_GLASS_UI_BASIC_AUTH_USERNAME = _env_text_with_deprecated_alias(
    "BREAK_GLASS_UI_BASIC_AUTH_USERNAME",
    "UI_AUTH_USERNAME",
    "admin",
)
BREAK_GLASS_UI_BASIC_AUTH_PASSWORD = _env_text_with_deprecated_alias(
    "BREAK_GLASS_UI_BASIC_AUTH_PASSWORD",
    "UI_AUTH_PASSWORD",
)
API_AUTH_ENABLED = BREAK_GLASS_API_AUTH_ENABLED
API_AUTH_KEY = BREAK_GLASS_API_AUTH_KEY
UI_AUTH_ENABLED = BREAK_GLASS_UI_BASIC_AUTH_ENABLED
UI_AUTH_USERNAME = BREAK_GLASS_UI_BASIC_AUTH_USERNAME
UI_AUTH_PASSWORD = BREAK_GLASS_UI_BASIC_AUTH_PASSWORD
ACCOUNT_AUTH_ENABLED = os.getenv("ACCOUNT_AUTH_ENABLED", "true").lower() in ("1", "true", "yes")
UI_ACCOUNT_AUTH_ENABLED = os.getenv("UI_ACCOUNT_AUTH_ENABLED", "true").lower() in ("1", "true", "yes")
AUTH_REGISTER_ENABLED = os.getenv("AUTH_REGISTER_ENABLED", "true").lower() in ("1", "true", "yes")
APP_ENV = os.getenv("APP_ENV", "local").strip().lower() or "local"
LOGINLESS_MODE_ENABLED = os.getenv(
    "LOGINLESS_MODE_ENABLED",
    "true" if APP_ENV in {"local", "test"} else "false",
).lower() in ("1", "true", "yes")
PRODUCTION_PROFILE = os.getenv("PRODUCTION_PROFILE", "false").lower() in ("1", "true", "yes")
UI_SESSION_COOKIE_NAME = os.getenv("UI_SESSION_COOKIE_NAME", "ui_access_token").strip() or "ui_access_token"
LOGINLESS_ADMIN_EMAIL = os.getenv("LOGINLESS_ADMIN_EMAIL", "local.admin@hirewise.local").strip().lower()
LOGINLESS_CANDIDATE_EMAIL = os.getenv(
    "LOGINLESS_CANDIDATE_EMAIL",
    "local.candidate@hirewise.local",
).strip().lower()
LOGINLESS_SEED_PASSWORD = os.getenv("LOGINLESS_SEED_PASSWORD", "LocalLoginless!123").strip() or "LocalLoginless!123"
FINALIZE_DEPRECATED_MESSAGE = (
    "This endpoint is disabled in production. Use /approve-level-1 and /approve-level-2."
)
IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
CANDIDATE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")
JOB_PUBLIC_ID_PATTERN = re.compile(r"^job_[a-f0-9]{24}$")
SCREENING_PUBLIC_ID_PATTERN = re.compile(r"^scr_[a-f0-9]{24}$")
REVIEW_PUBLIC_ID_PATTERN = re.compile(r"^rev_[a-f0-9]{24}$")
CANDIDATE_GENERATION_JOB_PUBLIC_ID_PATTERN = re.compile(r"^cgen_[a-f0-9]{24}$")
JOB_GENERATION_JOB_PUBLIC_ID_PATTERN = re.compile(r"^jgen_[a-f0-9]{24}$")
IDEMPOTENCY_PREFIX_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{3,80}$")
REVIEWER_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:@-]{3,80}$")
EMAIL_REDACTION_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_REDACTION_PATTERN = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)")
BEARER_TOKEN_REDACTION_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+")
SECRET_ASSIGNMENT_REDACTION_PATTERN = re.compile(
    r"(?i)\b(?:api[_-]?key|token|secret|password)\b\s*[:=]\s*[^\s,;]+"
)
OPENAI_SECRET_REDACTION_PATTERN = re.compile(r"\b(?:sk|rk)-[A-Za-z0-9]{12,}\b")
REVIEW_ALLOWED_ACTIONS = {"ACCEPT", "REJECT", "ESCALATE"}
REVIEW_ALLOWED_STATUSES = {"OPEN", "RESOLVED"}
REVIEW_MAX_NOTES_CHARS = int(os.getenv("REVIEW_MAX_NOTES_CHARS", "2000"))
ASSIGNMENT_NOTE_MAX_CHARS = int(os.getenv("ASSIGNMENT_NOTE_MAX_CHARS", "1000"))
FINAL_REASON_MAX_CHARS = int(os.getenv("FINAL_REASON_MAX_CHARS", "2000"))
FINAL_SUMMARY_MAX_CHARS = int(os.getenv("FINAL_SUMMARY_MAX_CHARS", "1200"))
AUTH_PUBLIC_ENDPOINTS = {
    "/api/auth/register",
    "/api/auth/login",
    "/api/auth/refresh",
    "/api/auth/logout",
}
UI_PUBLIC_ENDPOINTS = {
    "/ui/login",
}
ADMIN_ROLE = UserRole.ADMIN.value
CANDIDATE_ROLE = UserRole.CANDIDATE.value
LOGINLESS_KIND = "loginless"
APPLICATION_MODE_MANUAL = ApplicationMode.MANUAL.value
APPLICATION_MODE_AUTO = ApplicationMode.AUTO.value
APPLICATION_STATUS_SUBMITTED = ApplicationStatus.SUBMITTED.value
AUTO_MATCH_RUN_STATUS_PENDING = "PENDING_DECISION"
AUTO_MATCH_RUN_STATUS_ACCEPTED = "ACCEPTED_ALL"
AUTO_MATCH_RUN_STATUS_REJECTED = "REJECTED_ALL"
AUTO_MATCH_RUN_STATUS_DECIDED_PER_JOB = "DECIDED_PER_JOB"
AUTO_MATCH_SUGGEST_ACTION_APPLY = "APPLY"
AUTO_MATCH_SUGGEST_ACTION_SKIP = "SKIP"
AUTO_MATCH_DECISION_ACCEPT = "ACCEPT_ALL"
AUTO_MATCH_DECISION_REJECT = "REJECT_ALL"
AUTO_MATCH_DECISION_PER_JOB_CONFIRM = "PER_JOB_CONFIRM"
AUTO_MATCH_DECISION_PER_JOB_APPLY = "APPLY"
AUTO_MATCH_DECISION_PER_JOB_SKIP = "SKIP"
CANDIDATE_GENERATION_JOB_STATUS_QUEUED = "QUEUED"
CANDIDATE_GENERATION_JOB_STATUS_RUNNING = "RUNNING"
CANDIDATE_GENERATION_JOB_STATUS_CANCELLED = "CANCELLED"
CANDIDATE_GENERATION_JOB_STATUS_SUCCEEDED = "SUCCEEDED"
CANDIDATE_GENERATION_JOB_STATUS_COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"
CANDIDATE_GENERATION_JOB_STATUS_FAILED = "FAILED"
CANDIDATE_GENERATION_JOB_ACTIVE_STATUSES = {
    CANDIDATE_GENERATION_JOB_STATUS_QUEUED,
    CANDIDATE_GENERATION_JOB_STATUS_RUNNING,
}
JOB_GENERATION_JOB_STATUS_QUEUED = "QUEUED"
JOB_GENERATION_JOB_STATUS_RUNNING = "RUNNING"
JOB_GENERATION_JOB_STATUS_CANCELLED = "CANCELLED"
JOB_GENERATION_JOB_STATUS_SUCCEEDED = "SUCCEEDED"
JOB_GENERATION_JOB_STATUS_COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"
JOB_GENERATION_JOB_STATUS_FAILED = "FAILED"
JOB_GENERATION_JOB_ACTIVE_STATUSES = {
    JOB_GENERATION_JOB_STATUS_QUEUED,
    JOB_GENERATION_JOB_STATUS_RUNNING,
}
CANDIDATE_GENERATION_BULK_MODE = "bulk_async"
CANDIDATE_GENERATION_SYNC_MODE = "sync"
CANDIDATE_GENERATION_JOBS_DEFAULT_LIMIT = 10
JOB_GENERATION_JOBS_DEFAULT_LIMIT = 10
RESUME_POOL_STATUS_PENDING = "PENDING_DECISION"
RESUME_POOL_STATUS_RETURNED = "RETURNED_TO_POOL"
RESUME_POOL_STATUS_CONSUMED = "CONSUMED"
RECOMMENDATION_STATUS_TRUSTED = "TRUSTED"
RECOMMENDATION_STATUS_UNTRUSTED = "UNTRUSTED_OUTPUT"
RECOMMENDATION_ALLOWED_STAGES = {"APPLICATION", "PHONE_SCREEN", "ONSITE", "TAKE_HOME", "FINAL"}
RECOMMENDATION_REQUIRED_COUNTERFACTUAL_KEYS = {
    "requirement_removal",
    "learnability_assumption",
    "role_emphasis_shift",
}
RECOMMENDATION_DECISION_SUMMARY_MAX_CHARS = 480
RECOMMENDATION_DECISION_SUMMARY_ALLOWED_SOURCES = {
    "derived_model",
    "derived_degraded",
    "human_reviewed",
}
RECOMMENDATION_DECISION_SUMMARY_UNCERTAINTY_HINTS = {
    "unknown",
    "uncertain",
    "pending",
    "not verified",
    "manual review",
    "needs review",
}
RECOMMENDATION_DECISION_SUMMARY_PROHIBITED_PATTERNS = (
    re.compile(r"\brace\b", re.IGNORECASE),
    re.compile(r"\bgender\b", re.IGNORECASE),
    re.compile(r"\bsex\b", re.IGNORECASE),
    re.compile(r"\breligion\b", re.IGNORECASE),
    re.compile(r"\bethnic(?:ity)?\b", re.IGNORECASE),
    re.compile(r"\bnationality\b", re.IGNORECASE),
    re.compile(r"\bpregnan\w*\b", re.IGNORECASE),
)
APPROVAL_STATE_PENDING_1 = "PENDING_APPROVAL_1"
APPROVAL_STATE_PENDING_2 = "PENDING_APPROVAL_2"
APPROVAL_STATE_APPROVED = "APPROVED_FINAL"
APPROVAL_STATE_REJECTED = "REJECTED_FINAL"
APPEAL_WINDOW_DAYS = int(os.getenv("APPEAL_WINDOW_DAYS", "10"))
ALLOWED_APPEAL_ADDENDUM_TYPES = {
    "CORRECTED_DATES",
    "WORKING_LINKS",
    "CLARIFYING_BULLETS",
}
OVERRIDE_TYPES = {
    "EVIDENCE_REWEIGHT",
    "FAIRNESS_SAFETY",
    "DATA_QUALITY_EXCEPTION",
    "LEGAL_POLICY_EXCEPTION",
    "ACCESSIBILITY_ACCOMMODATION",
    "EMERGENCY_OVERRIDE",
}
SINGAPORE_TIMEZONE = timezone(timedelta(hours=8))
EMPTY_PAGINATION_CURSOR = ""
FICTIONAL_JOB_FALLBACK = {
    "title": "Product Data Analyst",
    "description": (
        "Nimbus Hiring is seeking a Product Data Analyst to partner with product, growth, and operations teams. "
        "You will build dashboards, analyze funnel performance, and translate findings into clear recommendations. "
        "Success in this role requires strong SQL skills, practical experimentation knowledge, and clear business communication."
    ),
    "mandatory_skills": ["SQL", "Python", "A/B Testing", "Data Visualization", "Stakeholder Communication"],
    "preferred_skills": ["dbt", "Looker", "Statistics", "Product Analytics"],
}
FICTIONAL_RESUME_FALLBACK = """Jordan Reese
Email: jordan.reese@example.com
Phone: 555-0102
Location: Denver, CO

Professional Summary
Data analyst with 4+ years of experience supporting product and growth teams. Strong track record of improving conversion and retention through experimentation, SQL analytics, and dashboard automation.

Skills
SQL, Python, Tableau, A/B Testing, Product Analytics, Git

Experience
Data Analyst, Brightlane Apps (2022-Present)
- Built weekly product health dashboards used by leadership and product teams.
- Designed and analyzed A/B tests for onboarding and pricing flows.
- Partnered with engineering to define event tracking and data quality checks.

Business Analyst, Nova Retail (2020-2022)
- Automated reporting pipelines and reduced manual reporting time by 40 percent.
- Analyzed acquisition channel ROI and recommended budget reallocations.

Education
B.S. Information Systems
"""


def _read_bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _read_int_env(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer.") from exc
    if value < minimum:
        raise RuntimeError(f"{name} must be >= {minimum}.")
    return value


def _read_float_env(name: str, default: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a floating-point number.") from exc
    if value < minimum or value > maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _resolved_auth_token_pepper() -> str:
    configured = AUTH_TOKEN_PEPPER.strip()
    if configured:
        return configured
    if len(API_AUTH_KEY) >= 24:
        return API_AUTH_KEY
    if APP_ENV in {"local", "test"} and len(LOCAL_DEV_AUTH_TOKEN_PEPPER) >= 16:
        return LOCAL_DEV_AUTH_TOKEN_PEPPER
    return ""


def _is_candidate_scoped_path(path: str) -> bool:
    return (
        path == "/api/candidate"
        or path.startswith("/api/candidate/")
        or path == "/ui/candidate"
        or path.startswith("/ui/candidate/")
    )


def _principal_role_for_path(path: str) -> str | None:
    if path == "/api/ui/events":
        return None
    if _is_candidate_scoped_path(path):
        return CANDIDATE_ROLE
    if path.startswith("/api") or path.startswith("/ui") or path in DOCS_PATHS:
        return ADMIN_ROLE
    return None


def _path_allows_break_glass_api_auth(path: str) -> bool:
    return path == "/api/admin" or path.startswith("/api/admin/")


def _path_allows_break_glass_ui_auth(path: str) -> bool:
    return path == "/ui/admin" or path.startswith("/ui/admin/")


def _loginless_seed_email_variants(base_email: str, *, role: str):
    normalized = normalize_email(base_email)
    local, domain = normalized.split("@", 1)
    yield normalized
    role_token = role.lower()
    for idx in range(1, 1000):
        yield f"{local}+{role_token}-{idx}@{domain}"


def _build_loginless_principal(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": LOGINLESS_KIND,
        "auth_source": "loginless",
        "role": user["role"],
        "user_id": int(user["id"]),
        "email": user["email"],
        "session_id": None,
    }


def _ensure_loginless_seed_user(*, role: str, preferred_email: str) -> dict[str, Any]:
    if role not in {ADMIN_ROLE, CANDIDATE_ROLE}:
        raise RuntimeError(f"Unsupported loginless seed role: {role}")

    digest = hash_password(LOGINLESS_SEED_PASSWORD, iterations=AUTH_PASSWORD_HASH_ITERATIONS)
    for candidate_email in _loginless_seed_email_variants(preferred_email, role=role):
        existing = get_user_by_email(candidate_email)
        if existing:
            if existing.get("role") == role and bool(existing.get("is_active")):
                return existing
            logger.warning(
                "loginless_seed_email_conflict",
                extra={"email": candidate_email, "expected_role": role, "actual_role": existing.get("role")},
            )
            continue

        try:
            return create_user(
                email=candidate_email,
                role=role,
                password_hash=digest.digest,
                password_salt=digest.salt,
            )
        except sqlite3.IntegrityError:
            continue

    raise RuntimeError(f"Unable to resolve loginless seed user for role {role}.")


def _initialize_loginless_principals() -> None:
    admin_user = _ensure_loginless_seed_user(role=ADMIN_ROLE, preferred_email=LOGINLESS_ADMIN_EMAIL)
    candidate_user = _ensure_loginless_seed_user(
        role=CANDIDATE_ROLE,
        preferred_email=LOGINLESS_CANDIDATE_EMAIL,
    )
    _LOGINLESS_PRINCIPALS.clear()
    _LOGINLESS_PRINCIPALS[ADMIN_ROLE] = _build_loginless_principal(admin_user)
    _LOGINLESS_PRINCIPALS[CANDIDATE_ROLE] = _build_loginless_principal(candidate_user)
    logger.info(
        "loginless_principals_ready",
        extra={
            "admin_email": admin_user["email"],
            "candidate_email": candidate_user["email"],
        },
    )


def _loginless_principal_matches_active_user(role: str) -> bool:
    principal = _LOGINLESS_PRINCIPALS.get(role)
    if not principal:
        return False

    user_id_raw = principal.get("user_id")
    try:
        user_id = int(user_id_raw)
    except (TypeError, ValueError):
        return False

    try:
        user = get_user_by_id(user_id)
    except sqlite3.OperationalError:
        return False
    if not user:
        return False
    return bool(user.get("is_active")) and str(user.get("role") or "").upper() == role


def _ensure_loginless_principals_ready() -> None:
    if _loginless_principal_matches_active_user(ADMIN_ROLE) and _loginless_principal_matches_active_user(
        CANDIDATE_ROLE
    ):
        return
    init_db()
    _initialize_loginless_principals()


def _loginless_principal_for_role(role: str) -> dict[str, Any] | None:
    principal = _LOGINLESS_PRINCIPALS.get(role)
    if not principal:
        return None
    return dict(principal)


KEYSET_OFFSET_THRESHOLD_ROWS = _read_int_env("KEYSET_OFFSET_THRESHOLD_ROWS", 5000, minimum=0)
PERF_METRICS_ENABLED = _read_bool_env("PERF_METRICS_ENABLED", True)
PERF_METRICS_WINDOW_SIZE = _read_int_env("PERF_METRICS_WINDOW_SIZE", 256, minimum=1)
API_MAX_REQUEST_BYTES = _read_int_env("API_MAX_REQUEST_BYTES", 131072, minimum=1024)
API_MAX_MULTIPART_BYTES = _read_int_env("API_MAX_MULTIPART_BYTES", 5 * 1024 * 1024, minimum=1024)
SECURITY_STRICT_MODE = _read_bool_env("SECURITY_STRICT_MODE", True)
ALLOW_LOOPBACK_SENSITIVE_ACCESS = _read_bool_env("ALLOW_LOOPBACK_SENSITIVE_ACCESS", False)
CURSOR_MAX_CHARS = 512
CURSOR_STACK_MAX_CHARS = 4096
CURSOR_STACK_MAX_ITEMS = 128
BATCH_SCREENING_MAX_CANDIDATES = _read_int_env("BATCH_SCREENING_MAX_CANDIDATES", 25, minimum=1)
BATCH_SCREENING_MAX_JOBS = _read_int_env("BATCH_SCREENING_MAX_JOBS", 25, minimum=1)
AUTH_PASSWORD_MIN_LENGTH = _read_int_env("AUTH_PASSWORD_MIN_LENGTH", 12, minimum=8)
AUTH_PASSWORD_HASH_ITERATIONS = _read_int_env("AUTH_PASSWORD_HASH_ITERATIONS", 390000, minimum=100000)
AUTH_ACCESS_TOKEN_TTL_SECONDS = _read_int_env("AUTH_ACCESS_TOKEN_TTL_SECONDS", 900, minimum=60)
AUTH_REFRESH_TOKEN_TTL_SECONDS = _read_int_env("AUTH_REFRESH_TOKEN_TTL_SECONDS", 604800, minimum=300)
AUTH_MAX_FAILED_LOGINS = _read_int_env("AUTH_MAX_FAILED_LOGINS", 5, minimum=1)
AUTH_LOCKOUT_SECONDS = _read_int_env("AUTH_LOCKOUT_SECONDS", 900, minimum=30)
AUTH_TOKEN_PEPPER = os.getenv("AUTH_TOKEN_PEPPER", "").strip()
LOCAL_DEV_AUTH_TOKEN_PEPPER = os.getenv("LOCAL_DEV_AUTH_TOKEN_PEPPER", "local-dev-token-pepper").strip()
AUTO_REVIEW_MAX_OPEN_JOBS = _read_int_env("AUTO_REVIEW_MAX_OPEN_JOBS", 50, minimum=1)
AUTO_REVIEW_MIN_MANDATORY_RATIO = _read_float_env("AUTO_REVIEW_MIN_MANDATORY_RATIO", 0.5)
AUTO_REVIEW_MIN_SCORE = _read_float_env("AUTO_REVIEW_MIN_SCORE", 0.35)
MATCHING_TRANSFERABLE_CREDIT = _read_float_env("MATCHING_TRANSFERABLE_CREDIT", 0.55)
AUTO_REVIEW_TRANSFERABLE_CREDIT = _read_float_env("AUTO_REVIEW_TRANSFERABLE_CREDIT", 0.55)
AUTO_REVIEW_APPLY_SCORE_THRESHOLD = _read_float_env("AUTO_REVIEW_APPLY_SCORE_THRESHOLD", 0.42)
AUTO_REVIEW_BORDERLINE_SCORE_THRESHOLD = _read_float_env("AUTO_REVIEW_BORDERLINE_SCORE_THRESHOLD", 0.36)
AUTO_REVIEW_BORDERLINE_EXPERIENCE_ALIGNMENT = _read_float_env(
    "AUTO_REVIEW_BORDERLINE_EXPERIENCE_ALIGNMENT",
    0.72,
)
AUTO_REVIEW_EXPERIENCE_OVERRIDE_SIGNAL = _read_float_env("AUTO_REVIEW_EXPERIENCE_OVERRIDE_SIGNAL", 0.68)
AUTO_REVIEW_EXPERIENCE_OVERRIDE_MANDATORY_RATIO = _read_float_env(
    "AUTO_REVIEW_EXPERIENCE_OVERRIDE_MANDATORY_RATIO",
    0.25,
)
CANDIDATE_PER_JOB_AI_DECISION_ENABLED = _read_bool_env("CANDIDATE_PER_JOB_AI_DECISION_ENABLED", False)
UI_REDESIGN_ENABLED = _read_bool_env("UI_REDESIGN_ENABLED", False)
UI_REDESIGN_SHADOW_ENABLED = _read_bool_env("UI_REDESIGN_SHADOW_ENABLED", True)
UI_REDESIGN_COHORT_PERCENT = _read_int_env("UI_REDESIGN_COHORT_PERCENT", 0, minimum=0)
if UI_REDESIGN_COHORT_PERCENT > 100:
    raise RuntimeError("UI_REDESIGN_COHORT_PERCENT must be <= 100.")
UI_VARIANT_COOKIE_NAME = os.getenv("UI_VARIANT_COOKIE_NAME", "ui_variant").strip() or "ui_variant"
WHY_PANEL_SUMMARY_ENABLED = _read_bool_env("WHY_PANEL_SUMMARY_ENABLED", True)
WHY_PANEL_SUMMARY_MAX_CHARS = _read_int_env("WHY_PANEL_SUMMARY_MAX_CHARS", 480, minimum=120)
WHY_PANEL_SUMMARY_CLAIM_REF_LIMIT = _read_int_env("WHY_PANEL_SUMMARY_CLAIM_REF_LIMIT", 3, minimum=1)
WHY_PANEL_SUMMARY_UNKNOWN_REF_LIMIT = _read_int_env("WHY_PANEL_SUMMARY_UNKNOWN_REF_LIMIT", 2, minimum=1)
WHY_PANEL_SUMMARY_FAIRNESS_REF_LIMIT = _read_int_env("WHY_PANEL_SUMMARY_FAIRNESS_REF_LIMIT", 2, minimum=1)
WHY_PANEL_SUMMARY_EXPERIMENT_ENABLED = _read_bool_env("WHY_PANEL_SUMMARY_EXPERIMENT_ENABLED", True)
WHY_PANEL_SUMMARY_EXPERIMENT_ID = (
    os.getenv("WHY_PANEL_SUMMARY_EXPERIMENT_ID", "why_panel_summary_v1").strip() or "why_panel_summary_v1"
)
WHY_PANEL_SUMMARY_EXPERIMENT_SALT = (
    os.getenv("WHY_PANEL_SUMMARY_EXPERIMENT_SALT", "why-panel-summary").strip() or "why-panel-summary"
)
WHY_PANEL_SUMMARY_EXPERIMENT_COHORT_PERCENT = _read_int_env(
    "WHY_PANEL_SUMMARY_EXPERIMENT_COHORT_PERCENT",
    100,
    minimum=0,
)
if WHY_PANEL_SUMMARY_EXPERIMENT_COHORT_PERCENT > 100:
    raise RuntimeError("WHY_PANEL_SUMMARY_EXPERIMENT_COHORT_PERCENT must be <= 100.")
UI_TELEMETRY_ENABLED = _read_bool_env("UI_TELEMETRY_ENABLED", True)
UI_TELEMETRY_MAX_BATCH_SIZE = _read_int_env("UI_TELEMETRY_MAX_BATCH_SIZE", 50, minimum=1)
UI_TELEMETRY_MAX_METADATA_BYTES = _read_int_env("UI_TELEMETRY_MAX_METADATA_BYTES", 2048, minimum=128)
UI_TELEMETRY_MAX_FIELD_LENGTH = _read_int_env("UI_TELEMETRY_MAX_FIELD_LENGTH", 120, minimum=16)
UI_TELEMETRY_MAX_EVENT_AGE_SECONDS = _read_int_env("UI_TELEMETRY_MAX_EVENT_AGE_SECONDS", 86400, minimum=60)
UI_TELEMETRY_ALLOWED_EVENTS = {
    "nav_click",
    "tab_switch",
    "breadcrumb_click",
    "search_submit",
    "deep_link_open",
    "form_start",
    "form_submit",
    "form_error",
    "form_success",
    "loading_shown",
    "error_shown",
    "empty_state_viewed",
    "next_action_clicked",
    "backtrack",
    "rage_click",
    "repeat_action",
    "abandon_hint",
    "task_completed",
    "task_failed",
    "time_to_first_action",
    "variant_exposed",
    "variant_converted",
}
UI_TELEMETRY_ALLOWED_DEVICE_CLASSES = {"mobile", "tablet", "desktop", "unknown"}
UI_TELEMETRY_ALLOWED_ROLES = {"ADMIN", "CANDIDATE", "ANONYMOUS"}
UI_TELEMETRY_ALLOWED_ENTITY_TYPES = {
    "",
    "job",
    "candidate",
    "screening",
    "review",
    "application",
    "auto_review_run",
    "session",
    "navigation",
}
TOP_CANDIDATES_ALLOWED_LIMITS = {3, 4, 5}
TOP_CANDIDATES_DEFAULT_LIMIT = 3
TOP_CANDIDATES_ALGORITHM_VERSION = os.getenv("TOP_CANDIDATES_ALGORITHM_VERSION", "v1").strip() or "v1"
ADMIN_WORKSPACE_ASSET_REV = (
    os.getenv("ADMIN_WORKSPACE_ASSET_REV", "20260313-operator-status-copy").strip()
    or "20260313-operator-status-copy"
)
TOP_CANDIDATES_SCORE_WEIGHT = _read_float_env("TOP_CANDIDATES_SCORE_WEIGHT", 0.65)
TOP_CANDIDATES_FAIRNESS_WEIGHT = _read_float_env("TOP_CANDIDATES_FAIRNESS_WEIGHT", 0.20)
TOP_CANDIDATES_CONFIDENCE_WEIGHT = _read_float_env("TOP_CANDIDATES_CONFIDENCE_WEIGHT", 0.15)
TOP_CANDIDATES_FAIRNESS_FLAG_CAP = _read_int_env("TOP_CANDIDATES_FAIRNESS_FLAG_CAP", 5, minimum=1)
_TOP_CANDIDATES_WEIGHT_TOTAL = (
    TOP_CANDIDATES_SCORE_WEIGHT
    + TOP_CANDIDATES_FAIRNESS_WEIGHT
    + TOP_CANDIDATES_CONFIDENCE_WEIGHT
)
if _TOP_CANDIDATES_WEIGHT_TOTAL <= 0:
    raise RuntimeError("Top-candidates ranking weights must sum to a value > 0.")
TOP_CANDIDATES_SCORE_WEIGHT_NORM = TOP_CANDIDATES_SCORE_WEIGHT / _TOP_CANDIDATES_WEIGHT_TOTAL
TOP_CANDIDATES_FAIRNESS_WEIGHT_NORM = TOP_CANDIDATES_FAIRNESS_WEIGHT / _TOP_CANDIDATES_WEIGHT_TOTAL
TOP_CANDIDATES_CONFIDENCE_WEIGHT_NORM = TOP_CANDIDATES_CONFIDENCE_WEIGHT / _TOP_CANDIDATES_WEIGHT_TOTAL
POLICY_GUARDRAIL_SCOPE = "GLOBAL"
DELIBERATION_ROLLOUT_WINDOW_DAYS = _read_int_env("DELIBERATION_V2_ROLLOUT_WINDOW_DAYS", 14, minimum=1)
DELIBERATION_CUTOVER_MIN_SAMPLES = _read_int_env("DELIBERATION_V2_CUTOVER_MIN_SAMPLES", 50, minimum=1)
DELIBERATION_CUTOVER_MAX_CRITICAL_MISMATCH_RATE = _read_float_env(
    "DELIBERATION_V2_CUTOVER_MAX_CRITICAL_MISMATCH_RATE",
    0.05,
)
DELIBERATION_CUTOVER_REQUIRE_NO_FAIRNESS_REGRESSION = _read_bool_env(
    "DELIBERATION_V2_CUTOVER_REQUIRE_NO_FAIRNESS_REGRESSION",
    True,
)
DELIBERATION_V2_FAILURE_ALERT_RATE = _read_float_env("DELIBERATION_V2_FAILURE_ALERT_RATE", 0.15)
DELIBERATION_STREAM_LAG_ALERT_SECS = max(1.0, float(os.getenv("DELIBERATION_STREAM_LAG_ALERT_SECS", "12")))
TIMELINE_WRITE_RETRY_ALERT_THRESHOLD = max(
    1,
    _read_int_env("TIMELINE_WRITE_RETRY_ALERT_THRESHOLD", 1, minimum=1),
)
FALSE_NEGATIVE_REVIEW_MIN_SAMPLES = _read_int_env("FALSE_NEGATIVE_REVIEW_MIN_SAMPLES", 5, minimum=1)
FALSE_NEGATIVE_REVIEW_MAX_STEP = _read_float_env("FALSE_NEGATIVE_REVIEW_MAX_STEP", 0.05)
FALSE_NEGATIVE_REVIEW_TRIM_RATIO = _read_float_env(
    "FALSE_NEGATIVE_REVIEW_TRIM_RATIO",
    0.1,
    minimum=0.0,
    maximum=0.45,
)
FALSE_NEGATIVE_REVIEW_LOWER_BOUND = _read_float_env("FALSE_NEGATIVE_REVIEW_LOWER_BOUND", 0.35)
FALSE_NEGATIVE_REVIEW_UPPER_BOUND = _read_float_env("FALSE_NEGATIVE_REVIEW_UPPER_BOUND", 0.85)
if FALSE_NEGATIVE_REVIEW_LOWER_BOUND >= FALSE_NEGATIVE_REVIEW_UPPER_BOUND:
    raise RuntimeError("FALSE_NEGATIVE_REVIEW_LOWER_BOUND must be < FALSE_NEGATIVE_REVIEW_UPPER_BOUND.")
FALSE_NEGATIVE_FEEDBACK_MAX_NOTE_CHARS = _read_int_env("FALSE_NEGATIVE_FEEDBACK_MAX_NOTE_CHARS", 1200, minimum=64)
FALSE_NEGATIVE_FEEDBACK_ALLOWED_SCOPES = {"MATCHING", "AUTO_REVIEW", "BOTH"}
FALSE_NEGATIVE_FEEDBACK_ALLOWED_OUTCOMES = {"ACCEPT", "ESCALATE"}
FALSE_NEGATIVE_FEEDBACK_TUNING_LOOKBACK = _read_int_env(
    "FALSE_NEGATIVE_FEEDBACK_TUNING_LOOKBACK",
    250,
    minimum=10,
)
REQUIREMENT_LABEL_ALLOWED = {"TRUE_BLOCKER", "TRAINABLE_GAP", "NOISE"}
REQUIREMENT_LABEL_MAX_SKILL_CHARS = _read_int_env("REQUIREMENT_LABEL_MAX_SKILL_CHARS", 120, minimum=16)
REQUIREMENT_LABEL_MAX_NOTE_CHARS = _read_int_env("REQUIREMENT_LABEL_MAX_NOTE_CHARS", 600, minimum=32)
AUTO_REVIEW_YEARS_PATTERN = re.compile(r"\b(\d{1,2}(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b", re.IGNORECASE)
AUTO_REVIEW_IMPACT_MARKERS = (
    "led",
    "owned",
    "shipped",
    "scaled",
    "improved",
    "reduced",
    "optimized",
    "delivered",
    "architected",
    "mentored",
)
AUTO_REVIEW_LEARNABILITY_MARKERS = (
    "learned",
    "ramped",
    "migrated",
    "adapted",
    "upskilled",
    "transitioned",
    "cross-trained",
)
AUTO_REVIEW_COLLABORATION_MARKERS = (
    "collaborated",
    "partnered",
    "cross-functional",
    "stakeholder",
    "team",
    "communicated",
    "mentored",
    "ownership",
)
FINAL_SUMMARY_AI_ENABLED = _read_bool_env("FINAL_SUMMARY_AI_ENABLED", True)
FINAL_SUMMARY_AI_TIMEOUT_SECONDS = _read_int_env("FINAL_SUMMARY_AI_TIMEOUT_SECONDS", 12, minimum=1)
FINAL_SUMMARY_AI_MAX_INPUT_CHARS = _read_int_env("FINAL_SUMMARY_AI_MAX_INPUT_CHARS", 6000, minimum=512)
FINAL_SUMMARY_AI_MAX_OUTPUT_TOKENS = _read_int_env("FINAL_SUMMARY_AI_MAX_OUTPUT_TOKENS", 280, minimum=64)
FINAL_SUMMARY_AI_TEMPERATURE = _read_float_env("FINAL_SUMMARY_AI_TEMPERATURE", 0.2)
VERIFIER_SUMMARY_AI_ENABLED = _read_bool_env("VERIFIER_SUMMARY_AI_ENABLED", True)
VERIFIER_SUMMARY_AI_TIMEOUT_SECONDS = _read_int_env("VERIFIER_SUMMARY_AI_TIMEOUT_SECONDS", 10, minimum=1)
VERIFIER_SUMMARY_AI_MAX_INPUT_CHARS = _read_int_env("VERIFIER_SUMMARY_AI_MAX_INPUT_CHARS", 5000, minimum=512)
VERIFIER_SUMMARY_AI_MAX_OUTPUT_TOKENS = _read_int_env("VERIFIER_SUMMARY_AI_MAX_OUTPUT_TOKENS", 320, minimum=64)
VERIFIER_SUMMARY_AI_TEMPERATURE = _read_float_env("VERIFIER_SUMMARY_AI_TEMPERATURE", 0.2)
VERIFIER_SUMMARY_AI_MAX_TIMELINE_EVENTS = _read_int_env("VERIFIER_SUMMARY_AI_MAX_TIMELINE_EVENTS", 8, minimum=1)
VERIFIER_SUMMARY_AI_MAX_EVENT_TEXT_CHARS = _read_int_env("VERIFIER_SUMMARY_AI_MAX_EVENT_TEXT_CHARS", 220, minimum=32)
TRUSTED_HOSTS = [
    host.strip()
    for host in os.getenv("TRUSTED_HOSTS", "localhost,127.0.0.1,testserver").split(",")
    if host.strip()
]
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
DEFAULT_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'"
)
# Docs UI uses Swagger/ReDoc bundles from jsdelivr by FastAPI default.
DOCS_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "img-src 'self' data: https://fastapi.tiangolo.com; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "font-src 'self' data: https://fonts.gstatic.com"
)
DOCS_PATHS = {"/docs", "/openapi.json", "/redoc"}

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[os.getenv("RATE_LIMIT_DEFAULT", "60/minute")],
)
logger = logging.getLogger(__name__)
_AsyncResultT = TypeVar("_AsyncResultT")
_LOGINLESS_PRINCIPALS: dict[str, dict[str, Any]] = {}


class _LatencyCollector:
    def __init__(self, enabled: bool, window_size: int) -> None:
        self._enabled = enabled
        self._window_size = max(1, window_size)
        self._lock = threading.Lock()
        self._samples: dict[str, dict[str, deque[float]]] = defaultdict(
            lambda: defaultdict(lambda: deque(maxlen=self._window_size))
        )

    @staticmethod
    def _percentile(values: list[float], percentile: float) -> float:
        if not values:
            return 0.0
        if percentile <= 0:
            return values[0]
        if percentile >= 100:
            return values[-1]
        index = (len(values) - 1) * (percentile / 100.0)
        lower = int(index)
        upper = min(lower + 1, len(values) - 1)
        weight = index - lower
        return values[lower] * (1.0 - weight) + values[upper] * weight

    def record(self, endpoint: str, mode: str, duration_ms: float) -> None:
        if not self._enabled:
            return
        with self._lock:
            self._samples[endpoint][mode].append(duration_ms)

    def snapshot(self) -> dict[str, Any]:
        if not self._enabled:
            return {"enabled": False, "window_size": self._window_size, "metrics": {}}
        with self._lock:
            raw = {
                endpoint: {mode: list(values) for mode, values in modes.items()}
                for endpoint, modes in self._samples.items()
            }

        metrics: dict[str, dict[str, dict[str, float | int]]] = {}
        for endpoint, modes in raw.items():
            endpoint_metrics: dict[str, dict[str, float | int]] = {}
            for mode, values in modes.items():
                if not values:
                    continue
                sorted_values = sorted(values)
                count = len(sorted_values)
                endpoint_metrics[mode] = {
                    "count": count,
                    "avg_ms": round(sum(sorted_values) / count, 3),
                    "p50_ms": round(self._percentile(sorted_values, 50), 3),
                    "p95_ms": round(self._percentile(sorted_values, 95), 3),
                    "p99_ms": round(self._percentile(sorted_values, 99), 3),
                    "max_ms": round(sorted_values[-1], 3),
                    "last_ms": round(values[-1], 3),
                }
            if endpoint_metrics:
                metrics[endpoint] = endpoint_metrics
        return {
            "enabled": True,
            "window_size": self._window_size,
            "metrics": metrics,
        }


LATENCY_COLLECTOR = _LatencyCollector(PERF_METRICS_ENABLED, PERF_METRICS_WINDOW_SIZE)

@asynccontextmanager
async def lifespan(_: FastAPI):
    _validate_runtime_config()
    init_db()
    if LOGINLESS_MODE_ENABLED:
        _initialize_loginless_principals()
    try:
        yield
    finally:
        await close_http_clients()


app = FastAPI(title="HireWise Orchestrator Service", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=TRUSTED_HOSTS)
app.add_middleware(SlowAPIMiddleware)


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> FileResponse:
    return FileResponse(FAVICON_ICO_PATH, media_type="image/x-icon")


@app.get("/apple-touch-icon.png", include_in_schema=False)
async def apple_touch_icon() -> FileResponse:
    return FileResponse(APPLE_TOUCH_ICON_PATH, media_type="image/png")


@app.get("/manifest.webmanifest", include_in_schema=False)
async def webmanifest() -> FileResponse:
    return FileResponse(WEBMANIFEST_PATH, media_type="application/manifest+json")


@app.get("/safari-pinned-tab.svg", include_in_schema=False)
async def safari_pinned_tab() -> FileResponse:
    return FileResponse(SAFARI_PINNED_TAB_PATH, media_type="image/svg+xml")


def _request_too_large_response(max_bytes: int, payload_kind: str) -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content={
            "detail": {
                "error_code": "REQUEST_TOO_LARGE",
                "message": f"{payload_kind} payload exceeds {max_bytes} bytes",
            }
        },
    )


@app.middleware("http")
async def request_size_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api") and request.method in {"POST", "PUT", "PATCH"}:
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type == "application/json":
            content_length_header = request.headers.get("content-length", "").strip()
            if content_length_header:
                try:
                    content_length = int(content_length_header)
                except ValueError:
                    return JSONResponse(
                        status_code=400,
                        content={
                            "detail": {
                                "error_code": "CONTENT_LENGTH_INVALID",
                                "message": "Content-Length must be a valid integer",
                            }
                        },
                    )
                if content_length > API_MAX_REQUEST_BYTES:
                    return _request_too_large_response(API_MAX_REQUEST_BYTES, "JSON")
            else:
                body = await request.body()
                if len(body) > API_MAX_REQUEST_BYTES:
                    return _request_too_large_response(API_MAX_REQUEST_BYTES, "JSON")
        if (
            content_type == "multipart/form-data"
            and (
                (path == "/api/candidates" and request.method == "POST")
                or (path.startswith("/api/candidates/") and request.method == "PATCH")
            )
        ):
            content_length_header = request.headers.get("content-length", "").strip()
            if not content_length_header:
                return JSONResponse(
                    status_code=400,
                    content={
                        "detail": {
                            "error_code": "CONTENT_LENGTH_REQUIRED",
                            "message": "Content-Length is required for multipart uploads",
                        }
                    },
                )
            try:
                content_length = int(content_length_header)
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={
                        "detail": {
                            "error_code": "CONTENT_LENGTH_INVALID",
                            "message": "Content-Length must be a valid integer",
                        }
                    },
                )
            if content_length > API_MAX_MULTIPART_BYTES:
                return _request_too_large_response(API_MAX_MULTIPART_BYTES, "Multipart")
    return await call_next(request)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/static") or path == "/health" or path in DOCS_PATHS:
        return await call_next(request)
    if path in AUTH_PUBLIC_ENDPOINTS or path in UI_PUBLIC_ENDPOINTS:
        return await call_next(request)

    principal = _resolve_request_principal(request)
    request.state.auth_principal = principal

    scoped_role = _principal_role_for_path(path)
    if scoped_role and principal is None:
        if path.startswith("/ui"):
            return RedirectResponse(url="/ui/login", status_code=303)
        return JSONResponse(
            status_code=401,
            content={
                "detail": {
                    "error_code": "UNAUTHORIZED",
                    "message": "Authentication required",
                }
            },
        )

    return await call_next(request)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    for header_name, header_value in SECURITY_HEADERS.items():
        response.headers.setdefault(header_name, header_value)
    if request.url.path == "/redoc" or request.url.path.startswith("/docs"):
        response.headers.setdefault("Content-Security-Policy", DOCS_CONTENT_SECURITY_POLICY)
    else:
        response.headers.setdefault("Content-Security-Policy", DEFAULT_CONTENT_SECURITY_POLICY)
    return response


def _http_error(status: int, code: str, message: str) -> None:
    raise HTTPException(status_code=status, detail={"error_code": code, "message": message})


def _has_api_key(request: Request) -> bool:
    api_key = request.headers.get("X-API-Key", "").strip()
    if not api_key:
        bearer = _get_bearer_token(request)
        if bearer and bearer == API_AUTH_KEY:
            api_key = bearer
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


def _get_bearer_token(request: Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    token = header.split(" ", 1)[1].strip()
    return token or None


def _system_admin_principal(source: str) -> dict[str, Any]:
    return {
        "kind": "system",
        "auth_source": source,
        "role": ADMIN_ROLE,
        "user_id": None,
        "email": None,
        "session_id": None,
    }


def _record_break_glass_auth_event(
    request: Request,
    *,
    auth_mode: str,
    outcome: str,
    principal_type: str,
) -> None:
    event_payload = {
        "path": request.url.path,
        "method": request.method,
        "auth_mode": auth_mode,
        "outcome": outcome,
        "principal_type": principal_type,
        "client_host": request.client.host if request.client else None,
    }
    log_method = logger.info if outcome == "success" else logger.warning
    log_method("break_glass_auth_event", extra=event_payload)
    try:
        append_audit_chain_event(
            event_id=f"break-glass-{auth_mode}-{uuid.uuid4().hex[:12]}",
            event_type="BREAK_GLASS_AUTH_SUCCESS" if outcome == "success" else "BREAK_GLASS_AUTH_FAILURE",
            payload=event_payload,
        )
    except Exception:
        logger.exception("Failed to persist break-glass auth audit event", extra=event_payload)


def _resolve_account_principal_from_token(access_token: str) -> dict[str, Any] | None:
    pepper = _resolved_auth_token_pepper()
    if not ACCOUNT_AUTH_ENABLED or not pepper:
        return None
    token_hash = hash_token(access_token, pepper=pepper)
    session = get_session_by_access_token_hash(token_hash)
    if not session:
        return None
    if session.get("revoked_at"):
        return None
    if is_timestamp_expired(session.get("access_expires_at")):
        return None
    user = get_user_by_id(int(session["user_id"]))
    if not user or not user.get("is_active"):
        return None
    touch_user_session = session.get("id")
    if isinstance(touch_user_session, str):
        # Touching session keeps a bounded activity trail without changing expiry semantics.
        touch_session(touch_user_session)
    return {
        "kind": "account",
        "auth_source": "bearer",
        "role": user["role"],
        "user_id": user["id"],
        "email": user["email"],
        "session_id": session["id"],
    }


def _resolve_request_principal(request: Request) -> dict[str, Any] | None:
    path = request.url.path
    role = _principal_role_for_path(path)
    if not role:
        return None

    if ACCOUNT_AUTH_ENABLED:
        bearer = _get_bearer_token(request)
        cookie_token = request.cookies.get(UI_SESSION_COOKIE_NAME) if UI_ACCOUNT_AUTH_ENABLED else None
        access_token = bearer or (cookie_token.strip() if isinstance(cookie_token, str) else None)
        if access_token:
            account_principal = _resolve_account_principal_from_token(access_token)
            if account_principal:
                return account_principal

    if path.startswith("/api") and API_AUTH_ENABLED:
        if _path_allows_break_glass_api_auth(path):
            if _has_api_key(request):
                _record_break_glass_auth_event(
                    request,
                    auth_mode="api_key",
                    outcome="success",
                    principal_type="system_admin",
                )
                return _system_admin_principal("api_key")
            if request.headers.get("X-API-Key", "").strip():
                _record_break_glass_auth_event(
                    request,
                    auth_mode="api_key",
                    outcome="failure",
                    principal_type="system_admin",
                )
        elif request.headers.get("X-API-Key", "").strip():
            _record_break_glass_auth_event(
                request,
                auth_mode="api_key_scope_denied",
                outcome="failure",
                principal_type="system_admin",
            )

    if path.startswith("/ui") and UI_AUTH_ENABLED:
        if _path_allows_break_glass_ui_auth(path):
            if _has_basic_auth(request):
                _record_break_glass_auth_event(
                    request,
                    auth_mode="basic_auth",
                    outcome="success",
                    principal_type="system_admin",
                )
                return _system_admin_principal("basic_auth")
            header = request.headers.get("Authorization", "")
            if header.lower().startswith("basic "):
                _record_break_glass_auth_event(
                    request,
                    auth_mode="basic_auth",
                    outcome="failure",
                    principal_type="system_admin",
                )
        else:
            header = request.headers.get("Authorization", "")
            if header.lower().startswith("basic "):
                _record_break_glass_auth_event(
                    request,
                    auth_mode="basic_auth_scope_denied",
                    outcome="failure",
                    principal_type="system_admin",
                )

    if LOGINLESS_MODE_ENABLED:
        try:
            _ensure_loginless_principals_ready()
        except Exception:
            logger.exception("Failed to initialize local principals")
            return None
        return _loginless_principal_for_role(role)

    return None


def _principal_from_request(request: Request) -> dict[str, Any] | None:
    principal = getattr(request.state, "auth_principal", None)
    if isinstance(principal, dict):
        return principal
    return None


def _require_principal(request: Request) -> dict[str, Any]:
    principal = _principal_from_request(request)
    if not principal:
        _http_error(401, "UNAUTHORIZED", "Authentication required")
    return principal


def _require_role(request: Request, role: str) -> dict[str, Any]:
    principal = _require_principal(request)
    if principal.get("role") != role:
        _http_error(403, "ROLE_FORBIDDEN", f"{role.title()} role required")
    return principal


def _get_csrf_token(request: Request) -> tuple[str, bool]:
    token = request.cookies.get(CSRF_COOKIE_NAME)
    if token:
        return token, False
    return secrets.token_urlsafe(32), True


def _hash_ui_identifier(value: str | None) -> str:
    cleaned = str(value or "").strip()
    if not cleaned:
        return ""
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:16]


def _normalize_ui_variant(raw: str | None) -> str:
    value = str(raw or "").strip().lower()
    if value == "redesign":
        return "redesign"
    return "control"


def _normalize_ui_page_mode(raw: str | None) -> str:
    value = str(raw or "").strip().lower()
    if value in {"screenings", "screening_detail", "reviews", "settings"}:
        return value
    return "dashboard"


def _active_nav_for_ui_page_mode(mode: str) -> str:
    if mode in {"screenings", "screening_detail"}:
        return "screenings"
    if mode == "reviews":
        return "reviews"
    if mode == "settings":
        return "settings"
    return "dashboard"


def _ui_rollout_bucket(principal: dict[str, Any] | None, request: Request) -> int:
    user_id = principal.get("user_id") if isinstance(principal, dict) else None
    email = principal.get("email") if isinstance(principal, dict) else None
    if user_id is not None:
        seed = f"user:{user_id}"
    elif isinstance(email, str) and email:
        seed = f"email:{email.lower()}"
    else:
        host = request.client.host if request.client else "unknown"
        seed = f"ip:{host}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 100


def _resolve_ui_variant(request: Request, principal: dict[str, Any] | None) -> tuple[str, bool]:
    raw_query_variant = request.query_params.get("ui_variant")
    query_variant = _normalize_ui_variant(raw_query_variant) if raw_query_variant is not None else None
    cookie_variant = _normalize_ui_variant(request.cookies.get(UI_VARIANT_COOKIE_NAME))

    if UI_REDESIGN_ENABLED:
        variant = "redesign"
    elif not UI_REDESIGN_SHADOW_ENABLED:
        variant = "control"
    elif query_variant == "redesign":
        variant = "redesign"
    elif query_variant == "control":
        variant = "control"
    elif cookie_variant == "redesign":
        variant = "redesign"
    elif UI_REDESIGN_COHORT_PERCENT > 0 and _ui_rollout_bucket(principal, request) < UI_REDESIGN_COHORT_PERCENT:
        variant = "redesign"
    else:
        variant = "control"

    raw_cookie_value = request.cookies.get(UI_VARIANT_COOKIE_NAME)
    raw_cookie = str(raw_cookie_value or "").strip().lower()
    should_set_cookie = raw_cookie != variant and (raw_cookie_value is not None or variant == "redesign")
    return variant, should_set_cookie


def _set_ui_variant_cookie_if_needed(response: Response, *, variant: str, should_set_cookie: bool) -> None:
    if not should_set_cookie:
        return
    response.set_cookie(
        UI_VARIANT_COOKIE_NAME,
        variant,
        httponly=False,
        samesite="Lax",
        secure=CSRF_COOKIE_SECURE,
        max_age=60 * 60 * 24 * 30,
    )


def _set_ui_access_cookie(response: Response, access_token: str) -> None:
    response.set_cookie(
        UI_SESSION_COOKIE_NAME,
        access_token,
        httponly=True,
        secure=CSRF_COOKIE_SECURE,
        samesite="Lax",
        max_age=AUTH_ACCESS_TOKEN_TTL_SECONDS,
    )


def _clear_ui_access_cookie(response: Response) -> None:
    response.delete_cookie(UI_SESSION_COOKIE_NAME)


def _ui_login_redirect_response(request: Request) -> Response:
    if request.method in {"GET", "HEAD"}:
        return RedirectResponse(url="/ui/admin", status_code=303)
    return JSONResponse(
        status_code=401,
        content={
            "detail": {
                "error_code": "UNAUTHORIZED",
                "message": "Account authentication is required",
            }
        },
    )


def _render_ui_login(
    request: Request,
    *,
    error: str | None = None,
    message: str | None = None,
    email: str = "",
) -> HTMLResponse:
    csrf_token, should_set_cookie = _get_csrf_token(request)
    principal = _principal_from_request(request) or {}
    ui_variant, _ = _resolve_ui_variant(request, principal)
    context = {
        "request": request,
        "csrf_token": csrf_token,
        "error": error,
        "message": message,
        "email": email,
        "ui_variant": ui_variant,
        "ui_telemetry_enabled": UI_TELEMETRY_ENABLED,
        "ui_surface": "login",
        "principal": principal,
    }
    response = TEMPLATES.TemplateResponse(request, "login.html", context)
    if should_set_cookie:
        response.set_cookie(
            CSRF_COOKIE_NAME,
            csrf_token,
            httponly=True,
            samesite="Lax",
            secure=CSRF_COOKIE_SECURE,
        )
    _set_ui_variant_cookie_from_request_if_needed(request, response)
    return response


def _redirect_ui_portal_for_role(role: str, *, ui_variant: str = "control") -> RedirectResponse:
    target = "/ui/admin" if role == ADMIN_ROLE else "/ui/candidate/jobs"
    return RedirectResponse(url=_ui_href_with_variant(target, ui_variant=ui_variant), status_code=303)


def _validate_security_config() -> None:
    logger.info(
        "auth_modes_configured",
        extra={
            "account_auth_enabled": ACCOUNT_AUTH_ENABLED,
            "ui_account_auth_enabled": UI_ACCOUNT_AUTH_ENABLED,
            "loginless_mode_enabled": LOGINLESS_MODE_ENABLED,
            "break_glass_api_auth_enabled": API_AUTH_ENABLED,
            "break_glass_ui_basic_auth_enabled": UI_AUTH_ENABLED,
            "app_env": APP_ENV,
        },
    )
    for legacy_name, canonical_name in _DEPRECATED_ENV_ALIASES_IN_USE:
        logger.warning(
            "deprecated_auth_env_alias_in_use",
            extra={"legacy_env": legacy_name, "canonical_env": canonical_name},
        )

    try:
        normalize_email(LOGINLESS_ADMIN_EMAIL)
        normalize_email(LOGINLESS_CANDIDATE_EMAIL)
    except AuthValidationError as exc:
        raise RuntimeError("LOGINLESS_ADMIN_EMAIL and LOGINLESS_CANDIDATE_EMAIL must be valid emails.") from exc

    if LOGINLESS_MODE_ENABLED and APP_ENV not in {"local", "test"}:
        raise RuntimeError("LOGINLESS_MODE_ENABLED is only allowed for local/test environments.")

    if not ACCOUNT_AUTH_ENABLED and not LOGINLESS_MODE_ENABLED:
        raise RuntimeError("At least one authentication mode must be enabled.")

    if API_AUTH_ENABLED and len(API_AUTH_KEY) < 24:
        message = "BREAK_GLASS_API_AUTH_KEY should be at least 24 characters when enabled."
        if SECURITY_STRICT_MODE:
            raise RuntimeError(message)
        logger.warning(message)

    if UI_AUTH_ENABLED and not UI_AUTH_PASSWORD:
        message = "BREAK_GLASS_UI_BASIC_AUTH_PASSWORD is required when basic-auth fallback is enabled."
        if SECURITY_STRICT_MODE:
            raise RuntimeError(message)
        logger.warning(message)

    if not CSRF_COOKIE_SECURE:
        message = "CSRF_COOKIE_SECURE should be enabled in HTTPS deployments."
        if SECURITY_STRICT_MODE:
            raise RuntimeError(message)
        logger.warning("%s Local HTTP development may set this false.", message)

    internal_auth_token = get_internal_service_auth_token()
    if SECURITY_STRICT_MODE and not internal_auth_token:
        raise RuntimeError("SECURITY_STRICT_MODE=true requires INTERNAL_SERVICE_AUTH_TOKEN.")
    if internal_auth_token and len(internal_auth_token) < 24:
        message = "INTERNAL_SERVICE_AUTH_TOKEN should be at least 24 characters."
        if SECURITY_STRICT_MODE:
            raise RuntimeError(message)
        logger.warning(message)


def _validate_runtime_config() -> None:
    _validate_security_config()
    validate_openai_runtime_config()
    validate_sqlite_tuning_config()
    validate_orchestration_runtime_config()


def _require_csrf(request: Request, token: str) -> None:
    cookie = request.cookies.get(CSRF_COOKIE_NAME)
    if not cookie or not token or not hmac.compare_digest(cookie, token):
        _http_error(403, "CSRF_FAILED", "Invalid CSRF token")


class MatchCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: int | str
    candidate_id: str = Field(..., min_length=1, max_length=100)


class JobCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(..., max_length=120)
    description: str = Field(..., max_length=20000)
    mandatory_skills: list[str] = Field(default_factory=list, max_length=200)
    preferred_skills: list[str] = Field(default_factory=list, max_length=200)
    primary_skills: list[str] = Field(default_factory=list, max_length=200)
    additional_skills: list[str] = Field(default_factory=list, max_length=200)

    @model_validator(mode="before")
    @classmethod
    def _merge_skill_aliases(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        if "mandatory_skills" not in data and "primary_skills" in data:
            data["mandatory_skills"] = data.get("primary_skills")
        if "preferred_skills" not in data and "additional_skills" in data:
            data["preferred_skills"] = data.get("additional_skills")
        return data

    @model_validator(mode="after")
    def _sync_skill_aliases(self) -> "JobCreateRequest":
        if not self.primary_skills and self.mandatory_skills:
            self.primary_skills = list(self.mandatory_skills)
        if not self.additional_skills and self.preferred_skills:
            self.additional_skills = list(self.preferred_skills)
        return self


class ScreeningCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: int | str
    candidate_id: str = Field(..., min_length=1, max_length=100)


class CandidateGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_target: str = Field(..., min_length=1, max_length=120)
    seniority: str = Field(..., min_length=1, max_length=40)
    experience_years: float | None = Field(default=None, ge=0, le=50)
    skills: list[str] = Field(default_factory=list)
    location: str = Field(..., min_length=1, max_length=120)
    count: int = Field(1, ge=1, le=10)
    candidate_id_prefix: str | None = Field(default=None, max_length=40)


class CandidateBulkGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_target: str = Field(..., min_length=1, max_length=120)
    seniority: str = Field(..., min_length=1, max_length=40)
    experience_years: float | None = Field(default=None, ge=0, le=50)
    skills: list[str] = Field(default_factory=list)
    location: str = Field(..., min_length=1, max_length=120)
    count: int = Field(1, ge=1, le=100)
    candidate_id_prefix: str | None = Field(default=None, max_length=40)


class JobBulkGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int = Field(1, ge=1, le=100)
    title_prefix: str | None = Field(default=None, max_length=80)


class ReviewResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(..., min_length=1, max_length=20)
    reviewer_id: str = Field(..., min_length=3, max_length=80)
    reviewer_notes: str = Field(default="")


class ScreeningBatchCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: int | str
    candidate_ids: list[str] = Field(
        ...,
        min_length=1,
        max_length=BATCH_SCREENING_MAX_CANDIDATES,
    )
    idempotency_key_prefix: str | None = Field(default=None, min_length=3, max_length=80)


class AuthRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=8, max_length=256)
    role: UserRole = UserRole.CANDIDATE


class AuthLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=256)


class AuthRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: str = Field(..., min_length=32, max_length=512)


class AuthLogoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: str | None = Field(default=None, max_length=512)
    all_sessions: bool = False


class AuthPasswordUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=256)
    revoke_other_sessions: bool = True


class CandidateApplicationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: int | str


class CandidateAutoReviewCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resume_text: str = Field(..., min_length=1, max_length=50000)


class CandidateAutoReviewDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["ACCEPT_ALL", "REJECT_ALL"]


class CandidateAutoReviewPerJobSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: int | str
    decision: Literal["APPLY", "SKIP"]


class CandidateAutoReviewPerJobDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selections: list[CandidateAutoReviewPerJobSelection] = Field(
        ...,
        min_length=1,
        max_length=AUTO_REVIEW_MAX_OPEN_JOBS,
    )
    require_complete_selection: bool = True


class AdminReviewAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignee_user_id: int = Field(..., ge=1)
    note: str = Field(default="", max_length=ASSIGNMENT_NOTE_MAX_CHARS)
    expected_assignment_updated_at: str | None = Field(default=None, max_length=64)


class AdminReviewAssignBulkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_ids: list[int | str] = Field(..., min_length=1, max_length=100)
    assignee_user_id: int = Field(..., ge=1)
    note: str = Field(default="", max_length=ASSIGNMENT_NOTE_MAX_CHARS)
    expected_assignment_updated_at_by_review: dict[str, str] = Field(default_factory=dict)


class AdminReviewFinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(..., min_length=1, max_length=20)
    reason: str = Field(..., min_length=1, max_length=FINAL_REASON_MAX_CHARS)
    summary: str = Field(default="", max_length=FINAL_SUMMARY_MAX_CHARS)


class AdminReviewApproveLevel1Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notes: str = Field(default="", max_length=ASSIGNMENT_NOTE_MAX_CHARS)


class AdminFalseNegativeFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_skill: str = Field(..., min_length=1, max_length=120)
    candidate_skill: str = Field(..., min_length=1, max_length=120)
    target_scope: Literal["MATCHING", "AUTO_REVIEW", "BOTH"] = "BOTH"
    recommended_credit: float = Field(..., ge=0.0, le=1.0)
    evidence_note: str = Field(..., min_length=8, max_length=FALSE_NEGATIVE_FEEDBACK_MAX_NOTE_CHARS)
    outcome_action: Literal["ACCEPT", "ESCALATE"] | None = None


class AdminRequirementLabelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_skill: str = Field(..., min_length=1, max_length=REQUIREMENT_LABEL_MAX_SKILL_CHARS)
    label: Literal["TRUE_BLOCKER", "TRAINABLE_GAP", "NOISE"]
    note: str = Field(default="", max_length=REQUIREMENT_LABEL_MAX_NOTE_CHARS)


class AdminJobScreeningsBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_ids: list[str] = Field(
        ...,
        min_length=1,
        max_length=BATCH_SCREENING_MAX_CANDIDATES,
    )
    idempotency_key_prefix: str | None = Field(default=None, min_length=3, max_length=80)


class AdminCandidateScreeningsBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_ids: list[int | str] = Field(..., min_length=1, max_length=BATCH_SCREENING_MAX_JOBS)
    idempotency_key_prefix: str | None = Field(default=None, min_length=3, max_length=80)


class UiEventItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    occurred_at: str = Field(..., min_length=10, max_length=64)
    route: str = Field(..., min_length=1, max_length=160)
    surface: str = Field(..., min_length=1, max_length=120)
    event_name: str = Field(..., min_length=1, max_length=60)
    flow_id: str = Field(default="", max_length=120)
    step_id: str = Field(default="", max_length=120)
    entity_type: str | None = Field(default=None, max_length=60)
    entity_id: str | None = Field(default=None, max_length=120)
    device_class: str = Field(default="unknown", max_length=24)
    viewport_w: int | None = Field(default=None, ge=0, le=16384)
    viewport_h: int | None = Field(default=None, ge=0, le=16384)
    session_id: str | None = Field(default=None, max_length=160)
    user_role: str | None = Field(default=None, max_length=40)
    user_id: str | None = Field(default=None, max_length=120)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class UiEventBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[UiEventItem] = Field(..., min_length=1, max_length=UI_TELEMETRY_MAX_BATCH_SIZE)


def _require_account_auth_enabled() -> None:
    pepper = _resolved_auth_token_pepper()
    if not ACCOUNT_AUTH_ENABLED:
        _http_error(503, "AUTH_DISABLED", "Account authentication is disabled")
    if not pepper:
        _http_error(503, "AUTH_MISCONFIGURED", "Account authentication token pepper is not configured")


def _normalize_auth_role(role: UserRole) -> str:
    role_value = role.value if isinstance(role, UserRole) else str(role).strip().upper()
    if role_value not in {ADMIN_ROLE, CANDIDATE_ROLE}:
        _http_error(400, "ROLE_INVALID", "role must be ADMIN or CANDIDATE")
    return role_value


def _public_user_payload(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "email": user["email"],
        "role": user["role"],
        "created_at": user["created_at"],
        "updated_at": user["updated_at"],
    }


def _public_session_payload(session: dict[str, Any], *, current_session_id: str | None = None) -> dict[str, Any]:
    payload = {
        "id": session["id"],
        "user_id": session["user_id"],
        "access_expires_at": session["access_expires_at"],
        "refresh_expires_at": session["refresh_expires_at"],
        "ip_address": session.get("ip_address"),
        "user_agent": session.get("user_agent"),
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
        "revoked_at": session.get("revoked_at"),
        "replaced_by_session_id": session.get("replaced_by_session_id"),
        "is_current": bool(current_session_id and session["id"] == current_session_id),
    }
    return payload


def _issue_user_session(user: dict[str, Any], request: Request) -> dict[str, Any]:
    _require_account_auth_enabled()
    pepper = _resolved_auth_token_pepper()
    delete_expired_sessions()
    tokens = new_session_tokens()
    now = utc_now()
    access_expires_at = (now + timedelta(seconds=AUTH_ACCESS_TOKEN_TTL_SECONDS)).isoformat()
    refresh_expires_at = (now + timedelta(seconds=AUTH_REFRESH_TOKEN_TTL_SECONDS)).isoformat()
    access_hash = hash_token(tokens.access_token, pepper=pepper)
    refresh_hash = hash_token(tokens.refresh_token, pepper=pepper)
    ip_address = request.client.host if request.client else None
    user_agent = sanitize_user_agent(request.headers.get("user-agent"))

    session = None
    for _ in range(3):
        session_id = str(uuid.uuid4())
        try:
            session = create_session(
                session_id=session_id,
                user_id=int(user["id"]),
                access_token_hash=access_hash,
                refresh_token_hash=refresh_hash,
                access_expires_at=access_expires_at,
                refresh_expires_at=refresh_expires_at,
                ip_address=ip_address,
                user_agent=user_agent,
            )
            break
        except sqlite3.IntegrityError:
            continue
    if not session:
        _http_error(503, "AUTH_SESSION_FAILED", "Unable to create login session")

    return {
        "session_id": session["id"],
        # OAuth token type literal; this is not a secret value.
        "token_type": "bearer",  # nosec B105
        "access_token": tokens.access_token,
        "refresh_token": tokens.refresh_token,
        "access_expires_at": access_expires_at,
        "refresh_expires_at": refresh_expires_at,
        "expires_in": AUTH_ACCESS_TOKEN_TTL_SECONDS,
        "refresh_expires_in": AUTH_REFRESH_TOKEN_TTL_SECONDS,
        "user": _public_user_payload(user),
    }


def _register_account_user(payload: AuthRegisterRequest) -> dict[str, Any]:
    _require_account_auth_enabled()
    if not AUTH_REGISTER_ENABLED:
        _http_error(403, "AUTH_REGISTER_DISABLED", "Registration is disabled")
    try:
        email = normalize_email(payload.email)
        password = validate_password_strength(payload.password, min_length=AUTH_PASSWORD_MIN_LENGTH)
    except AuthValidationError as exc:
        _http_error(400, "AUTH_INVALID_INPUT", str(exc))

    password_digest = hash_password(password, iterations=AUTH_PASSWORD_HASH_ITERATIONS)
    role = _normalize_auth_role(payload.role)
    if role != CANDIDATE_ROLE:
        _http_error(403, "ROLE_FORBIDDEN", "Public registration is limited to CANDIDATE accounts")
    try:
        user = create_user(
            email=email,
            role=role,
            password_hash=password_digest.digest,
            password_salt=password_digest.salt,
        )
    except sqlite3.IntegrityError:
        _http_error(409, "USER_EXISTS", "User with this email already exists")
    except ValueError as exc:
        _http_error(400, "ROLE_INVALID", str(exc))
    return _public_user_payload(user)


def _handle_failed_login(user: dict[str, Any]) -> None:
    attempts = int(user.get("failed_login_attempts", 0)) + 1
    locked_until: str | None = None
    if attempts >= AUTH_MAX_FAILED_LOGINS:
        locked_until = (utc_now() + timedelta(seconds=AUTH_LOCKOUT_SECONDS)).isoformat()
    update_user_login_failure_state(int(user["id"]), attempts, locked_until=locked_until)


def _login_account_user(payload: AuthLoginRequest, request: Request) -> dict[str, Any]:
    _require_account_auth_enabled()
    try:
        email = normalize_email(payload.email)
    except AuthValidationError as exc:
        _http_error(400, "AUTH_INVALID_INPUT", str(exc))

    user = get_user_by_email(email, include_sensitive=True)
    if not user or not user.get("is_active"):
        _http_error(401, "AUTH_INVALID_CREDENTIALS", "Invalid email or password")

    locked_until = parse_utc_timestamp(user.get("locked_until"))
    if locked_until and locked_until > utc_now():
        _http_error(429, "AUTH_ACCOUNT_LOCKED", "Account is temporarily locked due to failed login attempts")

    valid_password = verify_password(
        payload.password,
        expected_digest=str(user.get("password_hash", "")),
        salt_hex=str(user.get("password_salt", "")),
        iterations=AUTH_PASSWORD_HASH_ITERATIONS,
    )
    if not valid_password:
        _handle_failed_login(user)
        _http_error(401, "AUTH_INVALID_CREDENTIALS", "Invalid email or password")

    reset_user_login_failures(int(user["id"]))
    public_user = get_user_by_id(int(user["id"]))
    if not public_user:
        _http_error(500, "AUTH_USER_NOT_FOUND", "User record was not found")
    return _issue_user_session(public_user, request)


def _refresh_account_session(refresh_token: str, request: Request) -> dict[str, Any]:
    _require_account_auth_enabled()
    pepper = _resolved_auth_token_pepper()
    cleaned = (refresh_token or "").strip()
    if not cleaned:
        _http_error(400, "REFRESH_TOKEN_REQUIRED", "refresh_token is required")
    session_hash = hash_token(cleaned, pepper=pepper)
    session = get_session_by_refresh_token_hash(session_hash)
    if not session or session.get("revoked_at") or is_timestamp_expired(session.get("refresh_expires_at")):
        _http_error(401, "REFRESH_TOKEN_INVALID", "Refresh token is invalid or expired")

    user = get_user_by_id(int(session["user_id"]))
    if not user or not user.get("is_active"):
        _http_error(401, "REFRESH_TOKEN_INVALID", "Refresh token is invalid or expired")

    rotated = _issue_user_session(user, request)
    revoke_session(str(session["id"]), replaced_by_session_id=str(rotated["session_id"]))
    return rotated


def _logout_account_session(
    request: Request,
    *,
    refresh_token: str | None,
    all_sessions: bool,
) -> dict[str, Any]:
    _require_account_auth_enabled()
    pepper = _resolved_auth_token_pepper()
    principal = _principal_from_request(request)
    if all_sessions:
        if not principal or principal.get("kind") != "account" or not principal.get("user_id"):
            _http_error(401, "UNAUTHORIZED", "Authentication required for all_sessions logout")
        revoked_count = revoke_sessions_for_user(int(principal["user_id"]))
        return {"revoked_sessions": revoked_count}

    cleaned_refresh = (refresh_token or "").strip()
    if cleaned_refresh:
        session = get_session_by_refresh_token_hash(hash_token(cleaned_refresh, pepper=pepper))
        if not session:
            return {"revoked_sessions": 0}
        revoke_session(str(session["id"]))
        return {"revoked_sessions": 1}

    if principal and principal.get("kind") == "account" and principal.get("session_id"):
        revoke_session(str(principal["session_id"]))
        return {"revoked_sessions": 1}

    _http_error(400, "REFRESH_TOKEN_REQUIRED", "refresh_token is required when no active session is present")


def _list_account_sessions(request: Request, include_revoked: bool = False) -> dict[str, Any]:
    principal = _require_account_principal(request)
    user_id = int(principal["user_id"])
    current_session_id = str(principal.get("session_id") or "")
    sessions = list_sessions_by_user(user_id, include_revoked=include_revoked)
    return {
        "count": len(sessions),
        "items": [
            _public_session_payload(session, current_session_id=current_session_id)
            for session in sessions
        ],
    }


def _revoke_account_session_by_id(request: Request, session_id: str) -> dict[str, Any]:
    principal = _require_account_principal(request)
    cleaned_session_id = (session_id or "").strip()
    if not cleaned_session_id:
        _http_error(400, "SESSION_ID_REQUIRED", "session_id is required")
    session = get_session_by_id(cleaned_session_id)
    if not session or int(session["user_id"]) != int(principal["user_id"]):
        _http_error(404, "SESSION_NOT_FOUND", "Session not found")
    revoke_session(cleaned_session_id)
    refreshed = get_session_by_id(cleaned_session_id)
    if not refreshed:
        _http_error(404, "SESSION_NOT_FOUND", "Session not found")
    return {
        "session": _public_session_payload(
            refreshed,
            current_session_id=str(principal.get("session_id") or ""),
        )
    }


def _update_account_password(request: Request, payload: AuthPasswordUpdateRequest) -> dict[str, Any]:
    principal = _require_account_principal(request)
    user_id = int(principal["user_id"])
    user = get_user_by_id(user_id, include_sensitive=True)
    if not user or not user.get("is_active"):
        _http_error(404, "USER_NOT_FOUND", "User not found")

    valid_current = verify_password(
        payload.current_password,
        expected_digest=str(user.get("password_hash", "")),
        salt_hex=str(user.get("password_salt", "")),
        iterations=AUTH_PASSWORD_HASH_ITERATIONS,
    )
    if not valid_current:
        _http_error(401, "AUTH_INVALID_CREDENTIALS", "Current password is incorrect")

    try:
        new_password = validate_password_strength(
            payload.new_password,
            min_length=AUTH_PASSWORD_MIN_LENGTH,
        )
    except AuthValidationError as exc:
        _http_error(400, "AUTH_INVALID_INPUT", str(exc))

    if verify_password(
        new_password,
        expected_digest=str(user.get("password_hash", "")),
        salt_hex=str(user.get("password_salt", "")),
        iterations=AUTH_PASSWORD_HASH_ITERATIONS,
    ):
        _http_error(400, "AUTH_PASSWORD_UNCHANGED", "New password must differ from current password")

    digest = hash_password(new_password, iterations=AUTH_PASSWORD_HASH_ITERATIONS)
    if not update_user_password(user_id, digest.digest, digest.salt):
        _http_error(404, "USER_NOT_FOUND", "User not found")

    current_session_id = str(principal.get("session_id") or "")
    revoked_sessions = 0
    if payload.revoke_other_sessions:
        if current_session_id:
            revoked_sessions += revoke_other_sessions_for_user(user_id, current_session_id)
        else:
            revoked_sessions += revoke_sessions_for_user(user_id)
    if current_session_id:
        if revoke_session(current_session_id):
            revoked_sessions += 1

    refreshed_user = get_user_by_id(user_id)
    if not refreshed_user:
        _http_error(404, "USER_NOT_FOUND", "User not found")
    new_session = _issue_user_session(refreshed_user, request)
    return {
        "user": _public_user_payload(refreshed_user),
        "session": new_session,
        "revoked_sessions": revoked_sessions,
    }


def _require_account_principal(request: Request) -> dict[str, Any]:
    principal = _require_principal(request)
    if principal.get("user_id") is None:
        _http_error(503, "PRINCIPAL_USER_REQUIRED", "User principal is unavailable")
    return principal


def _require_admin_account_principal(request: Request) -> dict[str, Any]:
    principal = _require_role(request, ADMIN_ROLE)
    if principal.get("user_id") is None:
        _http_error(503, "PRINCIPAL_USER_REQUIRED", "User principal is unavailable")
    return principal


def _candidate_id_for_user(user_id: int) -> str:
    return f"cand_user_{user_id}"


def _build_account_candidate_id() -> str:
    return f"cand_{secrets.token_hex(12)}"


def _candidate_context(request: Request) -> dict[str, Any]:
    principal = _require_role(request, CANDIDATE_ROLE)
    user_id = int(principal["user_id"])
    user = get_user_by_id(user_id)
    if not user:
        _http_error(404, "USER_NOT_FOUND", "User not found")

    candidate = get_candidate_by_owner_user_id(user_id, include_archived=True)
    if not candidate:
        legacy_candidate_id = _candidate_id_for_user(user_id)
        legacy_candidate = get_candidate(legacy_candidate_id, include_archived=True)
        if legacy_candidate:
            candidate = set_candidate_owner_user_id(legacy_candidate_id, user_id) or legacy_candidate
    if candidate and candidate.get("deleted_at"):
        _http_error(409, "CANDIDATE_ARCHIVED", "Candidate profile is archived")
    if not candidate:
        for _ in range(5):
            candidate_id = _build_account_candidate_id()
            try:
                candidate = create_candidate(
                    candidate_id,
                    "account",
                    f"Account candidate profile for {user['email']}",
                    owner_user_id=user_id,
                )
                break
            except sqlite3.IntegrityError:
                candidate = get_candidate_by_owner_user_id(user_id, include_archived=True)
                if candidate:
                    break
    if not candidate:
        _http_error(500, "CANDIDATE_PROFILE_FAILED", "Unable to resolve candidate profile")

    return {
        "principal": principal,
        "user": user,
        "candidate_id": str(candidate["candidate_id"]),
        "candidate": candidate,
    }


def _normalize_application_status_filter(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().upper()
    if not cleaned:
        return None
    allowed = {item.value for item in ApplicationStatus}
    if cleaned not in allowed:
        _http_error(400, "APPLICATION_STATUS_INVALID", "status filter is invalid")
    return cleaned


def _normalize_application_mode_filter(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().upper()
    if not cleaned:
        return None
    allowed = {item.value for item in ApplicationMode}
    if cleaned not in allowed:
        _http_error(400, "APPLICATION_MODE_INVALID", "mode filter is invalid")
    return cleaned


def _normalize_date_filter(raw: str | None, *, name: str, end_exclusive: bool = False) -> str | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    try:
        parsed = datetime.strptime(cleaned, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        _http_error(400, "APPLICATION_DATE_INVALID", f"{name} must use YYYY-MM-DD format")
    if end_exclusive:
        parsed = parsed + timedelta(days=1)
    return parsed.isoformat()


def _normalize_sort_order(raw: str | None) -> str:
    cleaned = (raw or "desc").strip().lower()
    if cleaned not in {"asc", "desc"}:
        _http_error(400, "APPLICATION_SORT_INVALID", "sort_order must be asc or desc")
    return cleaned


def _require_candidate_per_job_ai_decision_enabled() -> None:
    if CANDIDATE_PER_JOB_AI_DECISION_ENABLED:
        return
    _http_error(
        403,
        "AUTO_REVIEW_PER_JOB_DISABLED",
        "Per-job auto-review decisions are disabled.",
    )


def _validate_candidate_auto_review_per_job_payload(
    payload: Dict[str, Any],
) -> CandidateAutoReviewPerJobDecisionRequest:
    try:
        return CandidateAutoReviewPerJobDecisionRequest.model_validate(payload)
    except ValidationError as exc:
        first_error = exc.errors(include_url=False)[0] if exc.errors() else {}
        message = str(first_error.get("msg") or "Invalid per-job auto-review decision payload.")
        _http_error(400, "AUTO_REVIEW_PER_JOB_PAYLOAD_INVALID", message)


def _application_response(
    application: Dict[str, Any],
    *,
    job_title: str | None = None,
    job_archived_at: str | None = None,
    job_public_id: str | None = None,
) -> Dict[str, Any]:
    payload = {
        "id": application["id"],
        "candidate_id": application["candidate_id"],
        "job_id": application["job_id"],
        "mode": application["mode"],
        "status": application["status"],
        "source_run_id": application.get("source_run_id"),
        "decision_reason": application.get("decision_reason"),
        "created_at": application["created_at"],
        "updated_at": application["updated_at"],
    }
    if job_title is not None:
        payload["job_title"] = job_title
    if job_archived_at is not None:
        payload["job_archived_at"] = job_archived_at
    if job_public_id is not None:
        payload["job_public_id"] = job_public_id
    return payload


def _create_candidate_application_or_error(
    candidate_id: str,
    job_id: int | str,
    *,
    mode: str,
    source_run_id: int | None = None,
    decision_reason: str | None = None,
) -> Dict[str, Any]:
    job = _resolve_job_record(job_id)
    job_id_int = int(job["id"])
    try:
        application = create_application(
            candidate_id=candidate_id,
            job_id=job_id_int,
            mode=mode,
            status=APPLICATION_STATUS_SUBMITTED,
            source_run_id=source_run_id,
            decision_reason=decision_reason,
        )
    except sqlite3.IntegrityError:
        _http_error(409, "APPLICATION_EXISTS", "Candidate already applied to this job")
    return _application_response(
        application,
        job_title=job["title"],
        job_archived_at=job.get("archived_at"),
        job_public_id=job.get("public_id"),
    )


def _resume_token_set(resume_text: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9+#.-]+", resume_text.lower()) if token}


def _clamp_unit(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _skill_phrase_present(skill: str, *, resume_lower: str, resume_tokens: set[str]) -> bool:
    cleaned = (skill or "").strip().lower()
    if not cleaned:
        return False
    if cleaned in resume_tokens:
        return True
    phrase_pattern = re.compile(rf"\b{re.escape(cleaned)}\b")
    if phrase_pattern.search(resume_lower):
        return True
    phrase_tokens = [token for token in re.findall(r"[a-z0-9+#.-]+", cleaned) if token]
    if not phrase_tokens:
        return False
    return all(token in resume_tokens for token in phrase_tokens)


def _experience_years_signal(resume_text: str) -> float:
    matches = [float(match.group(1)) for match in AUTO_REVIEW_YEARS_PATTERN.finditer(resume_text)]
    if matches:
        return _clamp_unit(max(matches) / 10.0)

    text_lower = resume_text.lower()
    if any(marker in text_lower for marker in ("principal", "staff", "lead")):
        return 0.8
    if "senior" in text_lower:
        return 0.6
    if any(marker in text_lower for marker in ("junior", "entry")):
        return 0.2
    return 0.0


def _experience_impact_signal(resume_text: str) -> float:
    lowered = resume_text.lower()
    marker_hits = sum(1 for marker in AUTO_REVIEW_IMPACT_MARKERS if marker in lowered)
    metric_hits = len(re.findall(r"\b\d+(?:\.\d+)?%?\b", resume_text))
    return _clamp_unit((marker_hits * 0.14) + min(0.35, metric_hits * 0.08))


def _auto_review_experience_signal(resume_text: str, *, coverage_signal: float) -> float:
    years_signal = _experience_years_signal(resume_text)
    impact_signal = _experience_impact_signal(resume_text)
    signal = (0.45 * years_signal) + (0.30 * impact_signal) + (0.25 * _clamp_unit(coverage_signal))
    # Strong career-duration and impact evidence should not be suppressed by partial requirement extraction.
    if years_signal >= 0.90 and impact_signal >= 0.55:
        signal = max(signal, 0.72)
    return round(_clamp_unit(signal), 4)


def _auto_review_marker_signal(
    resume_text: str,
    *,
    markers: tuple[str, ...],
    marker_weight: float,
    marker_cap: float,
    metric_weight: float,
    metric_cap: float,
    base: float = 0.0,
) -> float:
    lowered = resume_text.lower()
    marker_hits = sum(1 for marker in markers if marker in lowered)
    metric_hits = len(re.findall(r"\b\d+(?:\.\d+)?%?\b", resume_text))
    signal = base + min(marker_cap, marker_hits * marker_weight) + min(metric_cap, metric_hits * metric_weight)
    return _clamp_unit(signal)


def _dedupe_skill_list(skills: list[str]) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for raw in skills:
        skill = str(raw or "").strip()
        if not skill:
            continue
        canonical = normalize_skill(skill) or skill.lower()
        if canonical in seen:
            continue
        seen.add(canonical)
        deduped.append(skill)
    return deduped


def _coerce_skill_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _requirement_display_map(requirements: list[str]) -> dict[str, str]:
    mapped: dict[str, str] = {}
    for skill in requirements:
        canonical = normalize_skill(skill)
        if not canonical:
            continue
        mapped.setdefault(canonical, skill.strip() or canonical)
    return mapped


def _resolve_match_display_lists(
    *,
    requirements: list[str],
    exact_matches: list[str],
    transferable_matches: list[dict[str, Any]],
    missing: list[str],
) -> tuple[list[str], list[str], list[str]]:
    display_map = _requirement_display_map(requirements)
    exact = [display_map[item] for item in exact_matches if item in display_map]
    transferable = [
        display_map[item["requirement"]]
        for item in transferable_matches
        if isinstance(item, dict) and item.get("requirement") in display_map
    ]
    missing_display = [display_map[item] for item in missing if item in display_map]
    return exact, transferable, missing_display


def _score_auto_match_job(job: Dict[str, Any], resume_text: str) -> Dict[str, Any]:
    normalized_resume_text = str(resume_text or "")
    resume_lower = normalized_resume_text.lower()
    resume_tokens = _resume_token_set(normalized_resume_text)
    mandatory_skills = _coerce_skill_list(job.get("mandatory_skills") or job.get("primary_skills") or [])
    preferred_skills = _coerce_skill_list(job.get("preferred_skills") or job.get("additional_skills") or [])
    structured = job.get("structured_requirements")
    structured_payload = structured if isinstance(structured, dict) else {}
    nice_to_have_skills = (
        _coerce_skill_list(structured_payload.get("nice_to_have", []))
        if structured_payload
        else _coerce_skill_list(job.get("nice_to_have", []))
    )
    unified_requirements = _dedupe_skill_list([*mandatory_skills, *preferred_skills, *nice_to_have_skills])
    role_family = infer_role_family(
        explicit_role_family=str(job.get("role_family") or structured_payload.get("role_family") or "").strip() or None,
        title=str(job.get("title") or ""),
        position=str(structured_payload.get("position") or ""),
        summary=str(structured_payload.get("summary") or ""),
        mandatory=", ".join(mandatory_skills),
        preferred=", ".join([*preferred_skills, *nice_to_have_skills]),
    )
    role_thresholds = resolve_auto_review_thresholds(role_family)
    apply_score_threshold = _clamp_unit(
        float(role_thresholds.get("apply_score_threshold", AUTO_REVIEW_APPLY_SCORE_THRESHOLD))
    )
    borderline_score_threshold = _clamp_unit(
        float(role_thresholds.get("borderline_score_threshold", AUTO_REVIEW_BORDERLINE_SCORE_THRESHOLD))
    )
    borderline_experience_alignment = _clamp_unit(
        float(
            role_thresholds.get(
                "borderline_experience_alignment",
                AUTO_REVIEW_BORDERLINE_EXPERIENCE_ALIGNMENT,
            )
        )
    )
    coverage_uplift_min_coverage = _clamp_unit(
        float(role_thresholds.get("coverage_uplift_min_coverage", 0.95))
    )
    coverage_uplift_max_requirements = max(
        1,
        int(round(float(role_thresholds.get("coverage_uplift_max_requirements", 2.0)))),
    )
    experience_uplift_score_threshold = _clamp_unit(
        float(role_thresholds.get("experience_uplift_score_threshold", 0.32))
    )
    experience_uplift_experience_alignment = _clamp_unit(
        float(role_thresholds.get("experience_uplift_experience_alignment", 0.72))
    )
    experience_uplift_impact_evidence = _clamp_unit(
        float(role_thresholds.get("experience_uplift_impact_evidence", 0.55))
    )
    experience_uplift_capability_coverage = _clamp_unit(
        float(role_thresholds.get("experience_uplift_capability_coverage", 0.18))
    )

    extracted_resume_skills = extract_skills_from_text(normalized_resume_text, max_skills=200)
    resume_skill_set: set[str] = set()
    for skill in extracted_resume_skills:
        canonical = normalize_skill(str(skill))
        if canonical:
            resume_skill_set.add(canonical)

    requirement_mentions = find_requirement_mentions_in_text(
        requirements=unified_requirements,
        text=normalized_resume_text,
    )
    for skill in requirement_mentions:
        canonical = normalize_skill(str(skill))
        if canonical:
            resume_skill_set.add(canonical)

    for requirement in unified_requirements:
        if _skill_phrase_present(requirement, resume_lower=resume_lower, resume_tokens=resume_tokens):
            canonical = normalize_skill(requirement)
            if canonical:
                resume_skill_set.add(canonical)
    resume_skills = sorted(resume_skill_set)

    mandatory_match = match_skills(
        requirements=mandatory_skills,
        candidate_skills=resume_skills,
        transferable_credit=AUTO_REVIEW_TRANSFERABLE_CREDIT,
    )
    preferred_match = match_skills(
        requirements=preferred_skills,
        candidate_skills=resume_skills,
        transferable_credit=AUTO_REVIEW_TRANSFERABLE_CREDIT,
    )
    unified_match = match_skills(
        requirements=unified_requirements,
        candidate_skills=resume_skills,
        transferable_credit=AUTO_REVIEW_TRANSFERABLE_CREDIT,
    )

    mandatory_exact, mandatory_transferable, mandatory_missing = _resolve_match_display_lists(
        requirements=mandatory_skills,
        exact_matches=list(mandatory_match["exact_matches"]),
        transferable_matches=list(mandatory_match["transferable_matches"]),
        missing=list(mandatory_match["missing"]),
    )
    preferred_exact, preferred_transferable, _ = _resolve_match_display_lists(
        requirements=preferred_skills,
        exact_matches=list(preferred_match["exact_matches"]),
        transferable_matches=list(preferred_match["transferable_matches"]),
        missing=list(preferred_match["missing"]),
    )

    mandatory_matched = [*mandatory_exact, *mandatory_transferable]
    preferred_matched = [*preferred_exact, *preferred_transferable]
    requirement_total = len(unified_requirements)
    matched_points = float(unified_match["matched_points"])
    capability_coverage = (
        _clamp_unit(matched_points / float(requirement_total))
        if requirement_total > 0
        else 0.55
    )

    exact_match_count = len(unified_match["exact_matches"])
    transferable_match_count = len(unified_match["transferable_matches"])
    unresolved_after_exact = max(1, requirement_total - exact_match_count)
    transferable_ratio_unresolved = (
        transferable_match_count / float(unresolved_after_exact)
        if requirement_total > 0
        else 0.0
    )
    transferable_groups = {
        str(item.get("group") or "").strip().lower()
        for item in unified_match["transferable_matches"]
        if isinstance(item, dict) and str(item.get("group") or "").strip()
    }
    adjacent_group_ratio = (
        min(1.0, len(transferable_groups) / float(unresolved_after_exact))
        if requirement_total > 0
        else 0.0
    )
    transferable_readiness = _clamp_unit((0.75 * transferable_ratio_unresolved) + (0.25 * adjacent_group_ratio))

    experience_alignment = _auto_review_experience_signal(
        normalized_resume_text,
        coverage_signal=capability_coverage,
    )
    impact_signal = _experience_impact_signal(normalized_resume_text)
    impact_evidence = _clamp_unit((0.70 * impact_signal) + (0.30 * capability_coverage))
    learnability_keywords = _auto_review_marker_signal(
        normalized_resume_text,
        markers=AUTO_REVIEW_LEARNABILITY_MARKERS,
        marker_weight=0.13,
        marker_cap=0.52,
        metric_weight=0.05,
        metric_cap=0.20,
        base=0.05,
    )
    learnability_signal = _clamp_unit((0.55 * transferable_readiness) + (0.45 * learnability_keywords))
    collaboration_keywords = _auto_review_marker_signal(
        normalized_resume_text,
        markers=AUTO_REVIEW_COLLABORATION_MARKERS,
        marker_weight=0.12,
        marker_cap=0.62,
        metric_weight=0.03,
        metric_cap=0.14,
        base=0.05,
    )
    collaboration_signal = _clamp_unit((0.65 * collaboration_keywords) + (0.35 * experience_alignment))

    score = round(
        _clamp_unit(
            (capability_coverage * 0.30)
            + (transferable_readiness * 0.20)
            + (experience_alignment * 0.20)
            + (impact_evidence * 0.15)
            + (learnability_signal * 0.10)
            + (collaboration_signal * 0.05)
        ),
        4,
    )

    evidence = [
        f"Primary matched (exact+transferable): {len(mandatory_matched)}/{len(mandatory_skills)}",
        f"Additional matched (exact+transferable): {len(preferred_matched)}/{len(preferred_skills)}",
        f"Capability coverage: {capability_coverage:.2f}",
        f"Transferable readiness: {transferable_readiness:.2f}",
        f"Experience alignment: {experience_alignment:.2f}",
        f"Impact evidence: {impact_evidence:.2f}",
        f"Learnability signal: {learnability_signal:.2f}",
        f"Collaboration signal: {collaboration_signal:.2f}",
    ]
    if mandatory_missing:
        evidence.append("Primary-skill gaps (compatibility list): " + ", ".join(mandatory_missing))
    else:
        evidence.append("No primary-skill gaps detected.")
    if mandatory_transferable:
        evidence.append("Transferable primary-skill evidence: " + ", ".join(mandatory_transferable))

    evidence_density = _clamp_unit((impact_signal * 0.55) + (collaboration_keywords * 0.30) + (learnability_keywords * 0.15))
    data_completeness = _clamp_unit((min(1.0, len(resume_tokens) / 160.0) * 0.75) + (0.25 if requirement_total > 0 else 0.15))
    score_consistency = _clamp_unit(1.0 - abs(capability_coverage - experience_alignment))
    confidence = (
        (0.46 * score)
        + (0.22 * evidence_density)
        + (0.18 * data_completeness)
        + (0.14 * score_consistency)
    )
    if len(resume_tokens) < 30:
        confidence = confidence - 0.18
    elif len(resume_tokens) < 60:
        confidence = confidence - 0.08
    confidence = round(max(0.08, _clamp_unit(confidence)), 4)

    base_apply = score >= apply_score_threshold
    borderline_apply = (
        score >= borderline_score_threshold
        and experience_alignment >= borderline_experience_alignment
    )
    coverage_uplift_apply = (
        capability_coverage >= coverage_uplift_min_coverage
        and requirement_total <= coverage_uplift_max_requirements
    )
    experience_uplift_apply = (
        score >= experience_uplift_score_threshold
        and experience_alignment >= experience_uplift_experience_alignment
        and impact_evidence >= experience_uplift_impact_evidence
        and capability_coverage >= experience_uplift_capability_coverage
    )
    apply_suggestion = base_apply or borderline_apply or coverage_uplift_apply or experience_uplift_apply
    suggested_action = AUTO_MATCH_SUGGEST_ACTION_APPLY if apply_suggestion else AUTO_MATCH_SUGGEST_ACTION_SKIP
    decision_reason_codes: list[str] = []
    uplift_reason_codes: list[str] = []
    if base_apply:
        decision_reason_codes.append("BASE_APPLY_THRESHOLD")
    if borderline_apply and not base_apply:
        decision_reason_codes.append("BORDERLINE_EXPERIENCE_APPLY")
    if coverage_uplift_apply:
        decision_reason_codes.append("COVERAGE_UPLIFT_APPLY")
        uplift_reason_codes.append("COVERAGE_UPLIFT_APPLY")
        evidence.append("Applied deterministic coverage uplift (high coverage on compact requirement set).")
    if experience_uplift_apply:
        decision_reason_codes.append("EXPERIENCE_UPLIFT_APPLY")
        uplift_reason_codes.append("EXPERIENCE_UPLIFT_APPLY")
        evidence.append("Applied deterministic experience uplift (strong experience/impact with partial coverage).")
    if not decision_reason_codes:
        decision_reason_codes.append("BELOW_APPLY_THRESHOLDS")
    decision_path = [
        "compute_eligibility_components",
        "evaluate_base_thresholds",
        "evaluate_deterministic_uplifts",
        "final_apply" if apply_suggestion else "final_skip",
    ]

    reason = (
        f"Primary matched {len(mandatory_matched)}/{len(mandatory_skills)} "
        f"({len(mandatory_transferable)} transferable), additional matched "
        f"{len(preferred_matched)}/{len(preferred_skills)}. "
        f"Eligibility score={score:.2f} "
        f"(capability={capability_coverage:.2f}, transferable={transferable_readiness:.2f}, "
        f"experience={experience_alignment:.2f}). "
        f"Confidence={confidence:.2f}. "
        f"Decision codes={','.join(decision_reason_codes)}; "
        f"uplifts: coverage={coverage_uplift_apply}, experience={experience_uplift_apply}."
    )
    eligibility_components = {
        "capability_coverage": round(capability_coverage, 4),
        "transferable_readiness": round(transferable_readiness, 4),
        "experience_alignment": round(experience_alignment, 4),
        "impact_evidence": round(impact_evidence, 4),
        "learnability_signal": round(learnability_signal, 4),
        "collaboration_signal": round(collaboration_signal, 4),
    }
    return {
        "job_id": int(job["id"]),
        "job_title": job.get("title"),
        "score": score,
        "reason": reason,
        "suggested_action": suggested_action,
        "mandatory_matched": mandatory_matched,
        "preferred_matched": preferred_matched,
        "mandatory_missing": mandatory_missing,
        "confidence": confidence,
        "evidence": evidence,
        "eligibility_components": eligibility_components,
        "criteria_version": "eligibility_v1",
        "role_family": role_family,
        "decision_reason_codes": decision_reason_codes,
        "uplift_reason_codes": uplift_reason_codes,
        "decision_path": decision_path,
    }


def _auto_match_run_response(run: Dict[str, Any], suggestions: list[Dict[str, Any]]) -> Dict[str, Any]:
    apply_count = sum(1 for item in suggestions if item.get("suggested_action") == AUTO_MATCH_SUGGEST_ACTION_APPLY)
    skip_count = sum(1 for item in suggestions if item.get("suggested_action") == AUTO_MATCH_SUGGEST_ACTION_SKIP)
    candidate_apply_count = sum(
        1
        for item in suggestions
        if str(item.get("candidate_decision") or "").upper() == AUTO_MATCH_DECISION_PER_JOB_APPLY
    )
    candidate_skip_count = sum(
        1
        for item in suggestions
        if str(item.get("candidate_decision") or "").upper() == AUTO_MATCH_DECISION_PER_JOB_SKIP
    )
    decision_options = [AUTO_MATCH_DECISION_ACCEPT, AUTO_MATCH_DECISION_REJECT]
    if CANDIDATE_PER_JOB_AI_DECISION_ENABLED:
        decision_options.append(AUTO_MATCH_DECISION_PER_JOB_CONFIRM)
    return {
        "run_id": run["id"],
        "candidate_id": run["candidate_id"],
        "status": run["status"],
        "created_at": run["created_at"],
        "decided_at": run.get("decided_at"),
        "accepted_count": run.get("accepted_count", 0),
        "rejected_count": run.get("rejected_count", 0),
        "suggestion_count": run.get("suggestion_count", 0),
        "summary": run.get("summary", {}),
        "decision_options": decision_options,
        "suggestions": suggestions,
        "apply_suggestion_count": apply_count,
        "skip_suggestion_count": skip_count,
        "candidate_apply_decision_count": candidate_apply_count,
        "candidate_skip_decision_count": candidate_skip_count,
        "candidate_decision_count": candidate_apply_count + candidate_skip_count,
    }


def _create_candidate_auto_review_run(candidate_id: str, resume_text: str) -> Dict[str, Any]:
    try:
        normalized_resume = validate_text_input(resume_text)
    except ResumeParseError as exc:
        _http_error(400, "RESUME_INVALID", str(exc))

    open_job_total = count_open_jobs()
    if open_job_total == 0:
        upsert_resume_pool_entry(candidate_id, normalized_resume, RESUME_POOL_STATUS_RETURNED)
        _http_error(409, "AUTO_REVIEW_NO_OPEN_JOBS", "No open jobs available for auto-review")

    scanned_jobs = list_open_jobs_for_candidate_limit(candidate_id, AUTO_REVIEW_MAX_OPEN_JOBS)
    eligible_jobs = [job for job in scanned_jobs if not bool(job.get("has_applied"))]
    if not eligible_jobs:
        upsert_resume_pool_entry(candidate_id, normalized_resume, RESUME_POOL_STATUS_RETURNED)
        _http_error(409, "AUTO_REVIEW_NO_ELIGIBLE_JOBS", "No eligible open jobs available for auto-review")

    previous_entry = get_resume_pool_entry(candidate_id)
    resume_entry = upsert_resume_pool_entry(candidate_id, normalized_resume, RESUME_POOL_STATUS_PENDING)

    suggestions = [_score_auto_match_job(job, normalized_resume) for job in eligible_jobs]
    summary = {
        "open_jobs_total": open_job_total,
        "jobs_scanned": len(scanned_jobs),
        "eligible_jobs": len(eligible_jobs),
        "truncated_to_limit": open_job_total > len(scanned_jobs),
        "max_open_jobs_limit": AUTO_REVIEW_MAX_OPEN_JOBS,
        "thresholds": {
            "apply_score": AUTO_REVIEW_APPLY_SCORE_THRESHOLD,
            "borderline_score": AUTO_REVIEW_BORDERLINE_SCORE_THRESHOLD,
            "borderline_experience_alignment": AUTO_REVIEW_BORDERLINE_EXPERIENCE_ALIGNMENT,
            "deterministic_coverage_uplift": {
                "capability_coverage_min": 0.95,
                "requirement_total_max": 2,
            },
            "deterministic_experience_uplift": {
                "score_min": 0.32,
                "experience_alignment_min": 0.72,
                "impact_evidence_min": 0.55,
                "capability_coverage_min": 0.18,
            },
            "profile_thresholds_enabled": True,
            # Compatibility keys retained for historical dashboards.
            "mandatory_ratio": AUTO_REVIEW_MIN_MANDATORY_RATIO,
            "score": AUTO_REVIEW_MIN_SCORE,
        },
        "previous_resume_pool_status": previous_entry.get("status") if previous_entry else None,
    }
    run = create_auto_match_run(
        candidate_id=candidate_id,
        resume_pool_id=int(resume_entry["id"]),
        status=AUTO_MATCH_RUN_STATUS_PENDING,
        summary=summary,
        suggestion_count=len(suggestions),
    )
    create_auto_match_suggestions(run["id"], candidate_id, suggestions)
    persisted_suggestions = list_auto_match_suggestions(run["id"])
    return _auto_match_run_response(run, persisted_suggestions)


def _resolve_candidate_auto_review_decision(
    *,
    candidate_id: str,
    user_id: int,
    run_id: int,
    decision: str,
) -> Dict[str, Any]:
    run = get_auto_match_run_for_candidate(run_id, candidate_id)
    if not run:
        _http_error(404, "AUTO_REVIEW_RUN_NOT_FOUND", "Auto-review run not found")
    if run["status"] != AUTO_MATCH_RUN_STATUS_PENDING:
        _http_error(409, "AUTO_REVIEW_ALREADY_DECIDED", "Auto-review run is already decided")

    suggestions = list_auto_match_suggestions(run_id)
    created_applications: list[Dict[str, Any]] = []
    created_application_ids: list[int] = []
    summary = dict(run.get("summary") or {})
    summary["decision"] = decision

    if decision == AUTO_MATCH_DECISION_ACCEPT:
        for suggestion in suggestions:
            if suggestion.get("suggested_action") != AUTO_MATCH_SUGGEST_ACTION_APPLY:
                continue
            try:
                application = create_application(
                    candidate_id=candidate_id,
                    job_id=int(suggestion["job_id"]),
                    mode=APPLICATION_MODE_AUTO,
                    status=APPLICATION_STATUS_SUBMITTED,
                    source_run_id=run_id,
                    decision_reason=str(suggestion.get("reason") or ""),
                )
                created_application_ids.append(int(application["id"]))
                created_applications.append(
                    _application_response(
                        application,
                        job_title=str(suggestion.get("job_title") or ""),
                        job_archived_at=suggestion.get("job_archived_at"),
                    )
                )
            except sqlite3.IntegrityError:
                # Duplicate apply is expected under concurrent manual apply and stays non-fatal.
                continue

        accepted_count = len(created_applications)
        rejected_count = len(suggestions) - accepted_count
        summary["applied_count"] = accepted_count
        summary["skipped_or_unmatched_count"] = rejected_count
        next_status = AUTO_MATCH_RUN_STATUS_ACCEPTED
        resume_status = RESUME_POOL_STATUS_CONSUMED
    else:
        accepted_count = 0
        rejected_count = len(suggestions)
        summary["applied_count"] = 0
        summary["skipped_or_unmatched_count"] = len(suggestions)
        next_status = AUTO_MATCH_RUN_STATUS_REJECTED
        resume_status = RESUME_POOL_STATUS_RETURNED

    updated_run = update_auto_match_run_decision(
        run_id,
        expected_status=AUTO_MATCH_RUN_STATUS_PENDING,
        status=next_status,
        summary=summary,
        accepted_count=accepted_count,
        rejected_count=rejected_count,
        decision_by_user_id=user_id,
    )
    if not updated_run:
        if created_application_ids:
            delete_applications_by_ids(created_application_ids)
        _http_error(409, "AUTO_REVIEW_ALREADY_DECIDED", "Auto-review run is already decided")

    update_resume_pool_status(candidate_id, resume_status)
    response_payload = _auto_match_run_response(updated_run, suggestions)
    response_payload["created_applications"] = created_applications
    response_payload["created_application_count"] = len(created_applications)
    return response_payload


def _resolve_candidate_auto_review_per_job_decision(
    *,
    candidate_id: str,
    user_id: int,
    run_id: int,
    selections: list[CandidateAutoReviewPerJobSelection],
    require_complete_selection: bool,
) -> Dict[str, Any]:
    _require_candidate_per_job_ai_decision_enabled()
    run = get_auto_match_run_for_candidate(run_id, candidate_id)
    if not run:
        _http_error(404, "AUTO_REVIEW_RUN_NOT_FOUND", "Auto-review run not found")
    if run["status"] != AUTO_MATCH_RUN_STATUS_PENDING:
        _http_error(409, "AUTO_REVIEW_ALREADY_DECIDED", "Auto-review run is already decided")

    suggestions = list_auto_match_suggestions(run_id)
    if not suggestions:
        _http_error(409, "AUTO_REVIEW_NO_SUGGESTIONS", "Auto-review run has no suggestions to decide")

    suggestion_job_ids = [int(item["job_id"]) for item in suggestions]
    suggestion_job_id_set = set(suggestion_job_ids)
    selected_decision_by_job: dict[int, str] = {}
    for selection in selections:
        try:
            job_id = int(_resolve_job_record(selection.job_id)["id"])
        except HTTPException:
            _http_error(
                400,
                "AUTO_REVIEW_PER_JOB_JOB_INVALID",
                f"Job reference {selection.job_id!r} is not part of this auto-review run.",
            )
        decision = str(selection.decision).strip().upper()
        if job_id in selected_decision_by_job:
            _http_error(
                400,
                "AUTO_REVIEW_PER_JOB_DUPLICATE_JOB",
                f"Duplicate per-job decision for job #{job_id}.",
            )
        if job_id not in suggestion_job_id_set:
            _http_error(
                400,
                "AUTO_REVIEW_PER_JOB_JOB_INVALID",
                f"Job #{job_id} is not part of this auto-review run.",
            )
        selected_decision_by_job[job_id] = decision

    if require_complete_selection and len(selected_decision_by_job) != len(suggestion_job_id_set):
        _http_error(
            400,
            "AUTO_REVIEW_PER_JOB_SELECTION_INCOMPLETE",
            "Complete selection is required for all suggested jobs.",
        )

    decision_updates = [
        {
            "job_id": int(job_id),
            "decision": selected_decision_by_job.get(int(job_id), AUTO_MATCH_DECISION_PER_JOB_SKIP),
        }
        for job_id in suggestion_job_ids
    ]
    selected_apply_count = sum(
        1 for item in decision_updates if item["decision"] == AUTO_MATCH_DECISION_PER_JOB_APPLY
    )
    selected_skip_count = len(decision_updates) - selected_apply_count

    created_applications: list[Dict[str, Any]] = []
    created_application_ids: list[int] = []
    summary = dict(run.get("summary") or {})
    summary["decision"] = AUTO_MATCH_DECISION_PER_JOB_CONFIRM
    summary["per_job"] = {
        "selection_count": len(selected_decision_by_job),
        "require_complete_selection": bool(require_complete_selection),
        "apply_selected_count": selected_apply_count,
        "skip_selected_count": selected_skip_count,
    }

    for suggestion in suggestions:
        suggestion_job_id = int(suggestion["job_id"])
        selected_decision = selected_decision_by_job.get(suggestion_job_id, AUTO_MATCH_DECISION_PER_JOB_SKIP)
        if selected_decision != AUTO_MATCH_DECISION_PER_JOB_APPLY:
            continue
        try:
            application = create_application(
                candidate_id=candidate_id,
                job_id=suggestion_job_id,
                mode=APPLICATION_MODE_AUTO,
                status=APPLICATION_STATUS_SUBMITTED,
                source_run_id=run_id,
                decision_reason=str(suggestion.get("reason") or ""),
            )
            created_application_ids.append(int(application["id"]))
            created_applications.append(
                _application_response(
                    application,
                    job_title=str(suggestion.get("job_title") or ""),
                    job_archived_at=suggestion.get("job_archived_at"),
                )
            )
        except sqlite3.IntegrityError:
            # Duplicate apply is expected under concurrent manual apply and stays non-fatal.
            continue

    created_application_count = len(created_applications)
    accepted_count = created_application_count
    rejected_count = len(suggestions) - accepted_count
    summary["applied_count"] = accepted_count
    summary["skipped_or_unmatched_count"] = rejected_count
    next_status = AUTO_MATCH_RUN_STATUS_DECIDED_PER_JOB
    resume_status = RESUME_POOL_STATUS_CONSUMED if created_application_count > 0 else RESUME_POOL_STATUS_RETURNED

    updated_run = update_auto_match_run_decision(
        run_id,
        expected_status=AUTO_MATCH_RUN_STATUS_PENDING,
        status=next_status,
        summary=summary,
        accepted_count=accepted_count,
        rejected_count=rejected_count,
        decision_by_user_id=user_id,
    )
    if not updated_run:
        if created_application_ids:
            delete_applications_by_ids(created_application_ids)
        _http_error(409, "AUTO_REVIEW_ALREADY_DECIDED", "Auto-review run is already decided")

    updated_decision_count = update_auto_match_suggestion_decisions(
        run_id=run_id,
        candidate_id=candidate_id,
        decisions=decision_updates,
    )
    if updated_decision_count != len(decision_updates):
        logger.warning(
            "candidate_auto_review_per_job_decision_partial_audit",
            extra={
                "run_id": int(run_id),
                "candidate_id": candidate_id,
                "expected_updates": len(decision_updates),
                "updated_updates": int(updated_decision_count),
            },
        )

    update_resume_pool_status(candidate_id, resume_status)
    logger.info(
        "candidate_auto_review_per_job_decision",
        extra={
            "run_id": int(run_id),
            "candidate_id": candidate_id,
            "selection_count": len(selected_decision_by_job),
            "apply_selected_count": selected_apply_count,
            "skip_selected_count": selected_skip_count,
            "created_application_count": created_application_count,
            "require_complete_selection": bool(require_complete_selection),
        },
    )

    suggestions_with_decisions = list_auto_match_suggestions(run_id)
    response_payload = _auto_match_run_response(updated_run, suggestions_with_decisions)
    response_payload["created_applications"] = created_applications
    response_payload["created_application_count"] = created_application_count
    return response_payload


def _candidate_response(candidate: Dict[str, Any], include_resume: bool = False) -> Dict[str, Any]:
    payload = {
        "id": candidate["id"],
        "candidate_id": candidate["candidate_id"],
        "source_type": candidate["source_type"],
        "created_at": candidate["created_at"],
        "updated_at": candidate["updated_at"],
        "deleted_at": candidate.get("deleted_at"),
        "archived_at": candidate.get("archived_at") or candidate.get("deleted_at"),
    }
    if include_resume:
        payload["extracted_text"] = candidate["extracted_text"]
    return payload


def _resolve_ai_action(screening: Dict[str, Any], review: Dict[str, Any] | None) -> str | None:
    screening_result = _extract_screening_result_payload(screening.get("result"))
    action = screening_result.get("action") if isinstance(screening_result, dict) else None
    if isinstance(action, str) and action:
        return action.upper()
    if review and isinstance(review.get("ai_action"), str):
        return str(review["ai_action"]).upper()
    return None


def _screening_decision_payload(screening_result: Dict[str, Any] | None) -> Dict[str, Any]:
    resolved_result = _extract_screening_result_payload(screening_result)
    if not isinstance(resolved_result, dict) or not resolved_result:
        return {}

    trace = resolved_result.get("reasoning_trace")
    if isinstance(trace, dict):
        for trace_key in ("escalation_decision", "escalation_review"):
            candidate = trace.get(trace_key)
            if not isinstance(candidate, dict):
                continue
            nested = candidate.get("escalation_decision")
            if isinstance(nested, dict) and nested:
                return dict(nested)
            if candidate:
                return dict(candidate)

    direct = resolved_result.get("escalation_decision")
    if isinstance(direct, dict):
        nested = direct.get("escalation_decision")
        if isinstance(nested, dict) and nested:
            return dict(nested)
        if direct:
            return dict(direct)
    return {}


def _merge_decision_context(
    decision: Dict[str, Any] | None,
    screening_result: Dict[str, Any] | None,
) -> Dict[str, Any]:
    merged = dict(decision) if isinstance(decision, dict) else {}
    payload = _screening_decision_payload(screening_result)
    if payload:
        merged.update(payload)

    resolved_result = _extract_screening_result_payload(screening_result)
    if isinstance(resolved_result, dict):
        if not merged.get("action"):
            merged["action"] = resolved_result.get("action")
        if merged.get("score") is None and isinstance(resolved_result.get("score"), (int, float)):
            merged["score"] = float(resolved_result["score"])
        if not str(merged.get("reason") or "").strip():
            merged["reason"] = resolved_result.get("explanation")
        if "should_escalate" not in merged:
            merged["should_escalate"] = bool(resolved_result.get("should_escalate", False))
    normalized_score = _resolve_decision_score(merged, screening_result=screening_result)
    if normalized_score is not None:
        merged["score"] = normalized_score
    normalized_confidence_pct = _resolve_decision_confidence_pct(
        merged,
        screening_result=screening_result,
    )
    if normalized_confidence_pct is not None:
        merged["confidence_pct"] = normalized_confidence_pct
        if merged.get("confidence") is None:
            merged["confidence"] = round(normalized_confidence_pct / 100.0, 6)
    return merged


def _normalize_score_100(value: Any) -> float | None:
    if not isinstance(value, (int, float)):
        return None
    score = float(value)
    if 0.0 <= score <= 1.0:
        score = score * 100.0
    return score


def _normalize_confidence_pct(value: Any) -> float | None:
    if not isinstance(value, (int, float)):
        return None
    confidence = float(value)
    if confidence < 0.0:
        return None
    if confidence <= 1.0:
        confidence = confidence * 100.0
    return max(0.0, min(100.0, confidence))


def _resolve_decision_score(
    decision: Dict[str, Any] | None,
    *,
    screening_result: Dict[str, Any] | None = None,
    fallback_score: Any = None,
) -> float | None:
    candidates = []
    if isinstance(decision, dict):
        candidates.append(decision.get("score"))
    resolved_result = _extract_screening_result_payload(screening_result)
    if isinstance(resolved_result, dict):
        candidates.append(resolved_result.get("score"))
    candidates.append(fallback_score)
    for candidate in candidates:
        normalized = _normalize_score_100(candidate)
        if normalized is not None:
            return normalized
    return None


def _resolve_decision_confidence_pct(
    decision: Dict[str, Any] | None,
    *,
    screening_result: Dict[str, Any] | None = None,
    score_components: Dict[str, Any] | None = None,
    fallback_confidence: Any = None,
) -> float | None:
    candidates: list[Any] = []
    if isinstance(decision, dict):
        candidates.extend([decision.get("confidence_pct"), decision.get("confidence")])
    resolved_result = _extract_screening_result_payload(screening_result)
    if isinstance(resolved_result, dict):
        candidates.append(resolved_result.get("confidence"))
    if isinstance(score_components, dict):
        candidates.append(score_components.get("confidence_score"))
    candidates.append(fallback_confidence)
    for candidate in candidates:
        normalized = _normalize_confidence_pct(candidate)
        if normalized is not None:
            return normalized
    return None


def _resolve_decision_confidence_ratio(
    decision: Dict[str, Any] | None,
    *,
    screening_result: Dict[str, Any] | None = None,
    score_components: Dict[str, Any] | None = None,
    fallback_confidence: Any = None,
) -> float | None:
    confidence_pct = _resolve_decision_confidence_pct(
        decision,
        screening_result=screening_result,
        score_components=score_components,
        fallback_confidence=fallback_confidence,
    )
    if confidence_pct is None:
        return None
    return round(confidence_pct / 100.0, 6)


def _safe_short_hash(value: Any, *, length: int = 12) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    return text[:length]


def _is_borderline_review_payload(review_payload: Dict[str, Any]) -> bool:
    recommendation_status = str(review_payload.get("recommendation_status") or "").upper()
    if recommendation_status == RECOMMENDATION_STATUS_UNTRUSTED:
        return True

    why_panel = review_payload.get("why_panel")
    if not isinstance(why_panel, dict):
        return bool(review_payload.get("fairness_flags"))

    fairness_flags = why_panel.get("fairness_flags")
    if isinstance(fairness_flags, list) and fairness_flags:
        return True

    decision = str(why_panel.get("decision") or "").upper()
    if decision == "ESCALATE":
        return True

    decision_facts = why_panel.get("decision_facts")
    confidence_pct = _resolve_decision_confidence_pct(
        decision_facts if isinstance(decision_facts, dict) else {},
        score_components=why_panel.get("score_components") if isinstance(why_panel.get("score_components"), dict) else None,
        fallback_confidence=review_payload.get("ai_confidence_pct"),
    )
    if confidence_pct is not None and confidence_pct < 60.0:
        return True

    transcript = why_panel.get("debate_transcript")
    if isinstance(transcript, dict):
        try:
            unresolved = int(transcript.get("unresolved_critical_challenges") or 0)
        except (TypeError, ValueError):
            unresolved = 0
        if unresolved > 0:
            return True

    return False


def _normalize_why_summary_text(raw: Any, *, max_chars: int = WHY_PANEL_SUMMARY_MAX_CHARS) -> str:
    text = re.sub(r"\s+", " ", str(raw or "").strip())
    if not text:
        return ""
    if len(text) > max_chars:
        return text[:max_chars].rstrip()
    return text


def _extract_claim_refs(evidence_ledger: list[Dict[str, Any]], *, limit: int) -> list[str]:
    refs: list[str] = []
    for claim in evidence_ledger:
        if not isinstance(claim, dict):
            continue
        claim_id = _normalize_why_summary_text(claim.get("claim_id"), max_chars=80)
        if not claim_id:
            continue
        refs.append(claim_id)
        if len(refs) >= limit:
            break
    return refs


def _extract_unknown_refs(unknowns: list[Dict[str, Any]], *, limit: int) -> list[str]:
    refs: list[str] = []
    for unknown in unknowns:
        if not isinstance(unknown, dict):
            continue
        unknown_id = _normalize_why_summary_text(unknown.get("unknown_id"), max_chars=80)
        if not unknown_id:
            continue
        refs.append(unknown_id)
        if len(refs) >= limit:
            break
    return refs


_SCORE_COMPONENT_LABEL_OVERRIDES = {
    "required_fit": "Required Fit",
    "match_score": "Match Score",
    "merit_score": "Merit Score",
    "confidence_score": "Confidence Score",
    "skills_mandatory": "Mandatory Skills",
    "skills_preferred": "Preferred Skills",
    "experience": "Experience",
    "education": "Education",
    "merit": "Merit",
    "match": "Match",
    "confidence": "Confidence",
}

_SCORE_COMPONENT_PRIORITY = (
    "required_fit",
    "match_score",
    "merit_score",
    "confidence_score",
    "skills_mandatory",
    "skills_preferred",
    "experience",
    "education",
    "merit",
    "match",
    "confidence",
)


def _humanize_score_component_key(key: Any) -> str:
    normalized = str(key or "").strip()
    if not normalized:
        return "Score"
    lowered = normalized.lower()
    if lowered in _SCORE_COMPONENT_LABEL_OVERRIDES:
        return _SCORE_COMPONENT_LABEL_OVERRIDES[lowered]
    words = re.split(r"[_\s]+", lowered)
    return " ".join(word.capitalize() for word in words if word)


def _format_score_component_value(value: Any) -> str:
    if isinstance(value, dict):
        score = value.get("score")
        weight = value.get("weight")
        if isinstance(score, (int, float)) and isinstance(weight, (int, float)):
            return f"{float(score):.2f} / {float(weight):.2f}"
        if isinstance(score, (int, float)):
            return f"{float(score):.2f}"
        return str(value)
    if isinstance(value, (int, float)):
        numeric = float(value)
        if 0.0 <= numeric <= 1.0:
            return f"{numeric * 100.0:.1f}%"
        return f"{numeric:.2f}"
    return str(value)


def _score_component_sort_key(item: tuple[str, Any]) -> tuple[int, str]:
    key = str(item[0]).strip().lower()
    try:
        return (_SCORE_COMPONENT_PRIORITY.index(key), key)
    except ValueError:
        return (len(_SCORE_COMPONENT_PRIORITY), key)


def _format_score_components_for_ui(score_components: Dict[str, Any]) -> list[Dict[str, str]]:
    if not isinstance(score_components, dict):
        return []
    formatted: list[Dict[str, str]] = []
    for key, value in sorted(score_components.items(), key=_score_component_sort_key):
        formatted.append(
            {
                "key": str(key),
                "label": _humanize_score_component_key(key),
                "value": _format_score_component_value(value),
            }
        )
    return formatted


def _fairness_badge(flags: Any) -> Dict[str, Any]:
    if isinstance(flags, list):
        cleaned = [str(item).strip() for item in flags if str(item).strip()]
    else:
        cleaned = []
    count = len(cleaned)
    if count > 0:
        label = f"{count} fairness flag{'s' if count != 1 else ''}"
        return {"status": "flagged", "label": label, "count": count}
    return {"status": "clear", "label": "Fairness clear", "count": 0}


def _extract_score_phrase(score_components: Dict[str, Any]) -> str:
    priority_keys = ("merit_score", "match_score", "confidence_score", "merit", "match", "confidence")
    fragments: list[str] = []
    for key in priority_keys:
        raw_value = score_components.get(key)
        if not isinstance(raw_value, (int, float)):
            continue
        numeric = float(raw_value)
        if numeric > 1.0:
            numeric = numeric / 100.0
        label = _humanize_score_component_key(key)
        fragments.append(f"{label}={max(0.0, min(1.0, numeric)):.2f}")
    return ", ".join(fragments[:3])


def _derive_why_panel_summary(
    *,
    decision: str,
    recommendation_status: str,
    claim_refs: list[str],
    unknown_refs: list[str],
    fairness_refs: list[str],
    score_components: Dict[str, Any],
) -> str:
    normalized_decision = _normalize_why_summary_text(decision, max_chars=32).upper() or "ESCALATE"
    claim_text = ", ".join(claim_refs) if claim_refs else "available evidence"
    score_phrase = _extract_score_phrase(score_components)
    segments: list[str] = []
    if recommendation_status == RECOMMENDATION_STATUS_UNTRUSTED:
        segments.append(
            f"Decision {normalized_decision} is degraded because recommendation validation failed."
        )
        segments.append("Manual review is required before any final action.")
    elif unknown_refs:
        segments.append(
            f"Decision {normalized_decision} is supported by evidence from {claim_text}, "
            f"but open questions remain ({', '.join(unknown_refs)})."
        )
    else:
        segments.append(f"Decision {normalized_decision} is supported by the available evidence.")
    if score_phrase:
        segments.append(f"Score signals: {score_phrase}.")
    if fairness_refs:
        segments.append(f"Fairness flags: {', '.join(fairness_refs)}.")
    return _normalize_why_summary_text(" ".join(segments))


def _build_why_panel_summary(
    *,
    package_payload: Dict[str, Any],
    recommendation_status: str,
) -> Dict[str, Any]:
    evidence_ledger = package_payload.get("evidence_ledger")
    unknowns = package_payload.get("unknowns")
    fairness_flags = package_payload.get("fairness_flags")
    score_components = package_payload.get("score_components")
    evidence_list = list(evidence_ledger if isinstance(evidence_ledger, list) else [])
    unknown_list = list(unknowns if isinstance(unknowns, list) else [])
    fairness_list = _string_list(fairness_flags)
    score_map = dict(score_components if isinstance(score_components, dict) else {})

    fallback_claim_refs = _extract_claim_refs(evidence_list, limit=WHY_PANEL_SUMMARY_CLAIM_REF_LIMIT)
    fallback_unknown_refs = _extract_unknown_refs(unknown_list, limit=WHY_PANEL_SUMMARY_UNKNOWN_REF_LIMIT)
    fallback_fairness_refs = fairness_list[:WHY_PANEL_SUMMARY_FAIRNESS_REF_LIMIT]

    policy_ref = _normalize_why_summary_text(
        str(package_payload.get("policy_ref") or "Verifier Audit"),
        max_chars=120,
    )

    raw_summary = package_payload.get("decision_summary")
    warnings: list[str] = []
    if isinstance(raw_summary, dict):
        paragraph = _normalize_why_summary_text(raw_summary.get("paragraph"))
        claim_refs = _string_list(raw_summary.get("claim_refs"))[:WHY_PANEL_SUMMARY_CLAIM_REF_LIMIT]
        unknown_refs = _string_list(raw_summary.get("unknown_refs"))[:WHY_PANEL_SUMMARY_UNKNOWN_REF_LIMIT]
        fairness_refs = _string_list(raw_summary.get("fairness_refs"))[:WHY_PANEL_SUMMARY_FAIRNESS_REF_LIMIT]
        source = _normalize_why_summary_text(raw_summary.get("summary_source"), max_chars=40)
        generated_at = _normalize_why_summary_text(raw_summary.get("generated_at"), max_chars=80)
        provided_policy_ref = _normalize_why_summary_text(raw_summary.get("policy_ref"), max_chars=120)

        if paragraph and claim_refs:
            return {
                "summary_paragraph": paragraph,
                "summary_source": source or "signed",
                "summary_claim_refs": claim_refs,
                "summary_unknown_refs": unknown_refs or fallback_unknown_refs,
                "summary_fairness_refs": fairness_refs or fallback_fairness_refs,
                "summary_policy_ref": provided_policy_ref or policy_ref,
                "summary_generated_at": generated_at,
                "summary_warnings": [],
            }
        warnings.append("Stored decision summary was incomplete; generated deterministic fallback summary.")

    derived_paragraph = _derive_why_panel_summary(
        decision=str(package_payload.get("decision") or ""),
        recommendation_status=str(recommendation_status or "").upper(),
        claim_refs=fallback_claim_refs,
        unknown_refs=fallback_unknown_refs,
        fairness_refs=fallback_fairness_refs,
        score_components=score_map,
    )
    if not derived_paragraph:
        derived_paragraph = "Decision summary unavailable; manual review is required."
        warnings.append("No decision summary could be derived from package evidence.")

    derived_source = "derived_model"
    if str(recommendation_status or "").upper() == RECOMMENDATION_STATUS_UNTRUSTED:
        derived_source = "derived_degraded"

    return {
        "summary_paragraph": derived_paragraph,
        "summary_source": derived_source,
        "summary_claim_refs": fallback_claim_refs,
        "summary_unknown_refs": fallback_unknown_refs,
        "summary_fairness_refs": fallback_fairness_refs,
        "summary_policy_ref": policy_ref,
        "summary_generated_at": "",
        "summary_warnings": warnings,
    }


def _build_why_panel(recommendation_package: Dict[str, Any] | None) -> Dict[str, Any]:
    if not recommendation_package:
        return {
            "available": False,
            "decision": "",
            "score_components": {},
            "score_components_display": [],
            "evidence_ledger": [],
            "unknowns": [],
            "counterfactuals": {},
            "fairness_flags": [],
            "fairness_badge": _fairness_badge([]),
            "debate_transcript": {},
            "deliberation_v3": {},
            "primary_deliberation": {},
            "primary_deliberation_version": "",
            "council_assessments": [],
            "council_conflicts": [],
            "council_revisions": [],
            "council_consensus": {},
            "summary_paragraph": "",
            "summary_source": "",
            "summary_claim_refs": [],
            "summary_unknown_refs": [],
            "summary_fairness_refs": [],
            "summary_policy_ref": "",
            "summary_generated_at": "",
            "summary_warnings": [],
            "decision_facts": {},
            "canonical_metrics": {
                "available": False,
                "score": None,
                "score_display": "",
                "confidence_pct": None,
                "confidence_display": "",
                "fairness_risk_score": None,
                "fairness_risk_display": "",
            },
            "auto_approve_blockers_display": [],
            "score_components_label": "",
            "score_components_note": "",
        }

    package_payload = recommendation_package.get("package")
    if not isinstance(package_payload, dict):
        package_payload = {}

    evidence_ledger = package_payload.get("evidence_ledger")
    unknowns = package_payload.get("unknowns")
    fairness_flags = package_payload.get("fairness_flags")
    debate_transcript = package_payload.get("debate_transcript")
    shadow_comparison = package_payload.get("shadow_comparison")
    deliberation_v3 = dict(package_payload.get("deliberation_v3") or {})
    deliberation_v2 = dict(package_payload.get("deliberation_v2") or {})
    primary_deliberation = deliberation_v3 if deliberation_v3 else deliberation_v2
    primary_deliberation_version = "v3" if deliberation_v3 else ("v2" if deliberation_v2 else "")
    if not isinstance(shadow_comparison, dict):
        deliberation_payload = deliberation_v3 or deliberation_v2
        if isinstance(deliberation_payload, dict):
            nested_shadow = deliberation_payload.get("shadow_comparison")
            if isinstance(nested_shadow, dict):
                shadow_comparison = nested_shadow
    if not isinstance(shadow_comparison, dict):
        shadow_comparison = {}
    recommendation_status = str(recommendation_package.get("verification_status") or "")
    summary_payload = _build_why_panel_summary(
        package_payload=package_payload,
        recommendation_status=recommendation_status,
    )

    return {
        "available": True,
        "decision": str(package_payload.get("decision") or ""),
        "score_components": dict(package_payload.get("score_components") or {}),
        "score_components_display": _format_score_components_for_ui(
            dict(package_payload.get("score_components") or {})
        ),
        "evidence_ledger": list(evidence_ledger if isinstance(evidence_ledger, list) else []),
        "unknowns": list(unknowns if isinstance(unknowns, list) else []),
        "counterfactuals": dict(package_payload.get("counterfactuals") or {}),
        "fairness_flags": list(fairness_flags if isinstance(fairness_flags, list) else []),
        "fairness_badge": _fairness_badge(
            list(fairness_flags if isinstance(fairness_flags, list) else [])
        ),
        "debate_transcript": dict(debate_transcript if isinstance(debate_transcript, dict) else {}),
        "deliberation_v2": deliberation_v2,
        "deliberation_v3": deliberation_v3,
        "primary_deliberation": primary_deliberation,
        "primary_deliberation_version": primary_deliberation_version,
        "council_assessments": list(primary_deliberation.get("council_assessments") or primary_deliberation.get("agent_assessments") or []),
        "council_conflicts": list(primary_deliberation.get("conflicts") or primary_deliberation.get("disagreements") or []),
        "council_revisions": list(primary_deliberation.get("recommendation_revisions") or []),
        "council_consensus": dict(primary_deliberation.get("consensus") or {}),
        "council_recommendation": str(package_payload.get("council_recommendation") or package_payload.get("decision") or ""),
        "council_confidence": package_payload.get("council_confidence"),
        "verifier_refs": _string_list(package_payload.get("verifier_refs")),
        "shadow_comparison": shadow_comparison,
        "summary_paragraph": str(summary_payload.get("summary_paragraph") or ""),
        "summary_source": str(summary_payload.get("summary_source") or ""),
        "summary_claim_refs": list(summary_payload.get("summary_claim_refs") or []),
        "summary_unknown_refs": list(summary_payload.get("summary_unknown_refs") or []),
        "summary_fairness_refs": list(summary_payload.get("summary_fairness_refs") or []),
        "summary_policy_ref": str(summary_payload.get("summary_policy_ref") or ""),
        "summary_generated_at": str(summary_payload.get("summary_generated_at") or ""),
        "summary_warnings": list(summary_payload.get("summary_warnings") or []),
        "decision_facts": {},
        "canonical_metrics": {
            "available": False,
            "score": None,
            "score_display": "",
            "confidence_pct": None,
            "confidence_display": "",
            "fairness_risk_score": None,
            "fairness_risk_display": "",
        },
        "auto_approve_blockers_display": [],
        "score_components_label": "",
        "score_components_note": "",
    }


def _build_canonical_decision_metrics(decision: Dict[str, Any] | None) -> Dict[str, Any]:
    score = _resolve_decision_score(decision)
    confidence_pct = _resolve_decision_confidence_pct(decision)
    fairness_risk_score = None
    if isinstance(decision, dict):
        fairness_risk_score = _normalize_score_100(decision.get("fairness_risk_score"))
    return {
        "available": any(
            value is not None for value in (score, confidence_pct, fairness_risk_score)
        ),
        "score": score,
        "score_display": f"{float(score):.1f}/100" if isinstance(score, (int, float)) else "",
        "confidence_pct": confidence_pct,
        "confidence_display": (
            f"{float(confidence_pct):.1f}%"
            if isinstance(confidence_pct, (int, float))
            else ""
        ),
        "fairness_risk_score": fairness_risk_score,
        "fairness_risk_display": (
            f"{float(fairness_risk_score):.1f}/100"
            if isinstance(fairness_risk_score, (int, float))
            else ""
        ),
    }


def _build_operator_presentation(
    decision: Dict[str, Any] | None,
    *,
    needs_human_review: bool = False,
    fairness_flags: list[str] | None = None,
    context: str = "screening",
) -> Dict[str, Any]:
    decision_map = decision if isinstance(decision, dict) else {}
    action = str(decision_map.get("action") or "").strip().upper()
    blockers = [str(item).strip().upper() for item in _string_list(decision_map.get("auto_approve_blockers"))]
    blockers_display = _decision_blocker_display(decision_map, blockers) if decision_map else []
    fairness_findings = _string_list(decision_map.get("fairness_findings"))
    fairness_signal = [item for item in list(fairness_flags or []) + fairness_findings if str(item).strip()]
    fairness_routing_reason = str(decision_map.get("fairness_routing_reason") or "").strip().upper()
    if not fairness_routing_reason:
        reason_code = str(decision_map.get("reason_code") or "").strip().upper()
        if reason_code.startswith("FAIRNESS"):
            fairness_routing_reason = reason_code
        elif bool(decision_map.get("fairness_hard_gate_applied")):
            fairness_routing_reason = "FAIRNESS_HARD_GATE"
        elif fairness_signal:
            fairness_routing_reason = "FAIRNESS_REVIEW_REQUIRED"
        else:
            fairness_routing_reason = "FAIRNESS_CLEAR"
    evidence_status = str(decision_map.get("evidence_status") or "").strip().upper()
    insufficient_evidence_reasons = _string_list(decision_map.get("insufficient_evidence_reasons"))
    blocking_mandatory_gaps = _string_list(decision_map.get("blocking_mandatory_gaps"))
    if evidence_status not in {"SUFFICIENT", "INSUFFICIENT", "MISSING"}:
        if insufficient_evidence_reasons:
            evidence_status = "INSUFFICIENT"
        elif decision_map.get("evidence_signal_available") is False:
            evidence_status = "MISSING"
        elif decision_map.get("evidence_signal_available") is True:
            evidence_status = "SUFFICIENT"
        else:
            evidence_status = ""
    score = _resolve_decision_score(decision_map)
    confidence_pct = _resolve_decision_confidence_pct(decision_map)

    requires_review = needs_human_review or action == "ESCALATE"
    if action == "ACCEPT":
        status_label = "Auto-approved"
        status_tone = "success"
        outcome_group_key = "ready_to_advance"
        outcome_group_label = "Ready to advance"
    elif action == "REJECT":
        status_label = "Rejected"
        status_tone = "danger"
        outcome_group_key = "do_not_advance"
        outcome_group_label = "Do not advance"
    elif requires_review:
        status_label = "Needs review"
        status_tone = "warning"
        outcome_group_key = "needs_review"
        outcome_group_label = "Needs human review"
    elif action in {"QUEUED", "RUNNING", "PENDING"}:
        status_label = "Pending"
        status_tone = "neutral"
        outcome_group_key = "pending"
        outcome_group_label = "Pending"
    else:
        status_label = "Unknown"
        status_tone = "neutral"
        outcome_group_key = "pending"
        outcome_group_label = "Pending"

    fairness_status_label = (
        "Fairness review required"
        if fairness_routing_reason and fairness_routing_reason != "FAIRNESS_CLEAR"
        else "Fairness clear"
    )

    blocker_summary = ""
    if fairness_status_label == "Fairness review required":
        blocker_summary = fairness_findings[0] if fairness_findings else "Fairness review required before final action."
    elif "LOW_CONFIDENCE" in blockers:
        blocker_summary = "Decision confidence is below the automation threshold."
    elif evidence_status in {"INSUFFICIENT", "MISSING"} or "INSUFFICIENT_EVIDENCE" in blockers:
        blocker_summary = "Evidence is incomplete for automatic approval."
    elif blocking_mandatory_gaps or "BLOCKING_MANDATORY_GAPS" in blockers:
        blocker_summary = "Mandatory requirements still need human confirmation."
    elif "SCORE_BELOW_STRONG_CANDIDATE_MIN" in blockers:
        blocker_summary = "Match score is below the strong-candidate threshold."
    elif action == "REJECT":
        blocker_summary = "Candidate does not meet enough job requirements."
    elif blockers_display:
        blocker_summary = blockers_display[0]
    elif requires_review:
        blocker_summary = "Manual review is required before final action."

    explanation_line = "Decision details are still being prepared."
    if action == "ACCEPT" and bool(decision_map.get("auto_approve_eligible")):
        explanation_line = "Strong match. Cleared fairness and confidence thresholds."
    elif action == "ACCEPT":
        explanation_line = "Candidate is ready to advance based on the current screening evidence."
    elif requires_review and isinstance(score, (int, float)) and float(score) >= 80.0:
        explanation_line = "Strong match, but a reviewer must confirm fairness or confidence concerns."
    elif requires_review:
        explanation_line = "A reviewer must confirm this case before the candidate can move forward."
    elif action == "REJECT" and isinstance(score, (int, float)) and float(score) < 50.0:
        explanation_line = "Low match against job requirements. The system is confident in this rejection."
    elif action == "REJECT":
        explanation_line = "This candidate does not currently meet the job requirements."

    why_escalated = blocker_summary or "Manual review is required before final action."
    if fairness_status_label == "Fairness review required":
        what_needs_review = fairness_findings[0] if fairness_findings else "Confirm whether the fairness signal changes the decision."
        reviewer_action = "Confirm whether the fairness signal changes the hiring outcome."
    elif evidence_status in {"INSUFFICIENT", "MISSING"} or insufficient_evidence_reasons:
        what_needs_review = (
            insufficient_evidence_reasons[0]
            if insufficient_evidence_reasons
            else "Confirm whether the available evidence is sufficient to finalize this case."
        )
        reviewer_action = "Confirm the decision or override it with supporting notes."
    elif blocking_mandatory_gaps:
        what_needs_review = blocking_mandatory_gaps[0]
        reviewer_action = "Decide whether the missing requirement is a true blocker."
    elif blockers_display:
        what_needs_review = blockers_display[0]
        reviewer_action = "Confirm the decision or override it with supporting notes."
    else:
        what_needs_review = "Confirm the system decision before finalizing."
        reviewer_action = "Approve, override, or record a bias incident."

    if status_label == "Needs review":
        next_action_label = "Resolve review" if context == "review" else "Open review"
    elif status_label == "Auto-approved":
        next_action_label = "Advance candidate"
    elif status_label == "Rejected":
        next_action_label = "Review rationale"
    else:
        next_action_label = "Open screening detail"

    return {
        "status_label": status_label,
        "status_tone": status_tone,
        "outcome_group_key": outcome_group_key,
        "outcome_group_label": outcome_group_label,
        "decision_confidence_label": "Decision confidence",
        "fairness_status_label": fairness_status_label,
        "blocker_summary": blocker_summary,
        "explanation_line": explanation_line,
        "why_escalated": why_escalated,
        "what_needs_review": what_needs_review,
        "reviewer_action": reviewer_action,
        "next_action_label": next_action_label,
        "score": score,
        "confidence_pct": confidence_pct,
        "context": context,
    }


def _decision_blocker_display(decision: Dict[str, Any], blockers: list[str]) -> list[str]:
    score = decision.get("score")
    confidence_pct = decision.get("confidence_pct")
    fairness_risk_score = decision.get("fairness_risk_score")
    labels = {
        "FAIRNESS_HARD_GATE": "Fairness hard gate applied",
        "FAIRNESS_SIGNAL_MISSING": "Fairness signal missing",
        "EVIDENCE_SIGNAL_MISSING": "Evidence trace missing",
        "MANDATORY_GAP_SIGNAL_MISSING": "Mandatory-gap signal missing",
        "INSUFFICIENT_EVIDENCE": "Evidence is incomplete for auto-approval",
        "LOW_CONFIDENCE": (
            f"Confidence {float(confidence_pct):.1f}% is below the strong-candidate floor"
            if isinstance(confidence_pct, (int, float))
            else "Confidence is below the strong-candidate floor"
        ),
        "FAIRNESS_SCORE_TOO_HIGH": (
            f"Fairness risk {float(fairness_risk_score):.1f}/100 is above the strong-candidate ceiling"
            if isinstance(fairness_risk_score, (int, float))
            else "Fairness risk is above the strong-candidate ceiling"
        ),
        "BLOCKING_MANDATORY_GAPS": "Blocking mandatory gaps are still open",
        "SCORE_BELOW_STRONG_CANDIDATE_MIN": (
            f"Score {float(score):.1f}/100 is below the strong-candidate floor"
            if isinstance(score, (int, float))
            else "Score is below the strong-candidate floor"
        ),
    }
    return [labels.get(code, code.replace("_", " ").title()) for code in blockers]


def _fallback_why_panel_summary(decision: Dict[str, Any], blockers_display: list[str]) -> str:
    action = str(decision.get("action") or "").strip().upper()
    if not action:
        return ""
    bits = [f"Decision {action}"]
    score = decision.get("score")
    if isinstance(score, (int, float)):
        bits.append(f"score {float(score):.1f}/100")
    confidence_pct = decision.get("confidence_pct")
    if isinstance(confidence_pct, (int, float)):
        bits.append(f"confidence {float(confidence_pct):.1f}%")
    fairness_risk_score = decision.get("fairness_risk_score")
    if isinstance(fairness_risk_score, (int, float)):
        bits.append(f"fairness risk {float(fairness_risk_score):.1f}/100")
    summary = " with ".join([bits[0], ", ".join(bits[1:])]) if len(bits) > 1 else bits[0]
    if blockers_display:
        summary += ". Auto-approval blockers: " + " | ".join(blockers_display[:4]) + "."
    elif bool(decision.get("auto_approve_eligible")) and action == "ACCEPT":
        summary += ". Candidate met the strong-candidate auto-approval policy."
    return summary


def _augment_why_panel_with_decision(why_panel: Dict[str, Any], decision: Dict[str, Any] | None) -> Dict[str, Any]:
    if not isinstance(why_panel, dict):
        why_panel = {}
    if not isinstance(decision, dict) or not decision:
        return why_panel

    augmented = dict(why_panel)
    blockers = _string_list(decision.get("auto_approve_blockers"))
    blockers_display = _decision_blocker_display(decision, blockers)
    fairness_findings = _string_list(decision.get("fairness_findings"))
    fairness_routing_reason = str(decision.get("fairness_routing_reason") or "").strip().upper()
    if not fairness_routing_reason:
        reason_code = str(decision.get("reason_code") or "").strip().upper()
        if reason_code.startswith("FAIRNESS"):
            fairness_routing_reason = reason_code
        elif bool(decision.get("fairness_hard_gate_applied")):
            fairness_routing_reason = "FAIRNESS_HARD_GATE"
        else:
            fairness_routing_reason = "FAIRNESS_CLEAR"
    evidence_status = str(decision.get("evidence_status") or "").strip().upper()
    if evidence_status not in {"SUFFICIENT", "INSUFFICIENT", "MISSING"}:
        if _string_list(decision.get("insufficient_evidence_reasons")):
            evidence_status = "INSUFFICIENT"
        elif decision.get("evidence_signal_available") is False:
            evidence_status = "MISSING"
        elif decision.get("evidence_signal_available") is True:
            evidence_status = "SUFFICIENT"
        else:
            evidence_status = ""
    decision_facts = {
        "policy_version": str(decision.get("policy_version") or ""),
        "action": str(decision.get("action") or "").strip().upper(),
        "reason_code": str(decision.get("reason_code") or "").strip().upper(),
        "fairness_hard_gate_applied": bool(decision.get("fairness_hard_gate_applied")),
        "score": decision.get("score"),
        "confidence_pct": decision.get("confidence_pct"),
        "confidence_ratio": _resolve_decision_confidence_ratio(decision),
        "fairness_risk_score": decision.get("fairness_risk_score"),
        "fairness_findings": fairness_findings,
        "fairness_routing_reason": fairness_routing_reason,
        "evidence_status": evidence_status,
        "auto_approve_eligible": bool(decision.get("auto_approve_eligible")),
        "auto_approve_blockers": blockers,
        "blocking_mandatory_gaps": _string_list(decision.get("blocking_mandatory_gaps")),
        "insufficient_evidence_reasons": _string_list(decision.get("insufficient_evidence_reasons")),
        "reason": str(decision.get("reason") or "").strip(),
    }
    augmented["decision_facts"] = decision_facts
    augmented["canonical_metrics"] = _build_canonical_decision_metrics(decision_facts)
    augmented["auto_approve_blockers_display"] = blockers_display
    score_components = augmented.get("score_components")
    has_score_components = isinstance(score_components, dict) and bool(score_components)
    augmented["score_components_label"] = (
        "Supporting package signals" if has_score_components else ""
    )
    augmented["score_components_note"] = (
        "These recommendation-package components do not override the canonical final decision."
        if has_score_components
        else ""
    )
    if not str(augmented.get("decision") or "").strip():
        augmented["decision"] = decision_facts["action"]
    if not augmented.get("available") and decision_facts["action"]:
        augmented["available"] = True
    if not str(augmented.get("summary_paragraph") or "").strip():
        augmented["summary_paragraph"] = _fallback_why_panel_summary(decision, blockers_display)
        augmented["summary_source"] = str(augmented.get("summary_source") or "decision_facts")
        augmented["summary_policy_ref"] = str(augmented.get("summary_policy_ref") or decision_facts["policy_version"])

    fairness_flags = _string_list(augmented.get("fairness_flags"))
    if not fairness_flags and fairness_findings:
        fairness_flags = fairness_findings
    if not fairness_flags and (
        decision_facts["fairness_hard_gate_applied"]
        or decision_facts["reason_code"].startswith("FAIRNESS")
        or (
            decision_facts["fairness_routing_reason"]
            and decision_facts["fairness_routing_reason"] != "FAIRNESS_CLEAR"
        )
    ):
        risk_score = decision_facts.get("fairness_risk_score")
        risk_text = (
            f"Fairness policy required review at risk {float(risk_score):.1f}/100."
            if isinstance(risk_score, (int, float))
            else "Fairness policy required review."
        )
        fairness_flags = [risk_text]
    if fairness_flags:
        augmented["fairness_flags"] = fairness_flags
        augmented["fairness_badge"] = _fairness_badge(fairness_flags)
    augmented["presentation"] = _build_operator_presentation(
        decision_facts,
        needs_human_review=decision_facts["action"] == "ESCALATE",
        fairness_flags=fairness_flags,
        context="detail",
    )
    return augmented


def _review_response(
    review: Dict[str, Any],
    include_result: bool = False,
    screening_result: Dict[str, Any] | None = None,
    assignment: Dict[str, Any] | None = None,
    final_decision: Dict[str, Any] | None = None,
    assignment_events: list[Dict[str, Any]] | None = None,
    recommendation_package: Dict[str, Any] | None = None,
    approvals: list[Dict[str, Any]] | None = None,
    review_overrides: list[Dict[str, Any]] | None = None,
    bias_incidents: list[Dict[str, Any]] | None = None,
    approval_state: str | None = None,
    current_admin_user_id: int | None = None,
    candidate_display_name: str | None = None,
    requirement_labels: list[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    recommendation = recommendation_package or {}
    recommendation_status = str(recommendation.get("verification_status") or "")
    approvals_list = approvals or []
    original_decision = _merge_decision_context(
        review.get("original_decision") if isinstance(review.get("original_decision"), dict) else {},
        screening_result,
    )
    ai_action = str(original_decision.get("action") or review.get("ai_action") or "").strip().upper()
    ai_score = _resolve_decision_score(
        original_decision,
        screening_result=screening_result,
        fallback_score=review.get("ai_score"),
    )
    ai_confidence_pct = _resolve_decision_confidence_pct(
        original_decision,
        screening_result=screening_result,
        fallback_confidence=review.get("confidence"),
    )
    resolved_final_action = str(
        (final_decision or {}).get("final_action") or review.get("reviewer_action") or ""
    ).strip().upper()
    original_action = ai_action
    level_1_approval = next((item for item in approvals_list if int(item.get("level") or 0) == 1), None)
    same_admin_as_level_1 = bool(
        level_1_approval
        and current_admin_user_id is not None
        and int(level_1_approval.get("admin_user_id") or 0) == int(current_admin_user_id)
    )

    why_panel = _augment_why_panel_with_decision(
        _build_why_panel(recommendation if recommendation else None),
        original_decision,
    )
    fairness_flags = _string_list(why_panel.get("fairness_flags"))
    if not fairness_flags:
        fairness_flags = _string_list(review.get("fairness_flags"))
    fairness_badge = why_panel.get("fairness_badge") if fairness_flags else None
    if not isinstance(fairness_badge, dict):
        fairness_badge = _fairness_badge(fairness_flags)
    presentation = _build_operator_presentation(
        original_decision,
        needs_human_review=str(review.get("status") or "").strip().upper() == "OPEN",
        fairness_flags=fairness_flags,
        context="review",
    )

    payload = {
        "id": review["id"],
        "review_id": review["id"],
        "review_public_id": review.get("public_id"),
        "screening_id": review["screening_id"],
        "job_id": review["job_id"],
        "candidate_id": review["candidate_id"],
        "candidate_display": candidate_display_name or review["candidate_id"],
        "ai_action": ai_action,
        "ai_score": ai_score,
        "ai_confidence_pct": ai_confidence_pct,
        "fairness_flags": fairness_flags,
        "fairness_badge": fairness_badge,
        "presentation": presentation,
        "escalation": {
            "category": review.get("escalation_category"),
            "reason_code": review.get("escalation_reason_code"),
            "decision_path": review.get("escalation_decision_path", []),
            "sla": review.get("escalation_sla", {}),
            "original_decision": original_decision,
        },
        "decision_delta": {
            "original_action": original_action or None,
            "final_action": resolved_final_action or None,
            "changed": bool(original_action and resolved_final_action and original_action != resolved_final_action),
        },
        "status": review["status"],
        "reviewer_action": review.get("reviewer_action"),
        "reviewer_id": review.get("reviewer_id"),
        "created_at": review["created_at"],
        "updated_at": review["updated_at"],
        "resolved_at": review.get("resolved_at"),
        "assignment": assignment,
        "final_decision": final_decision,
        "assignment_events": assignment_events or [],
        "approval_state": approval_state or _approval_state_for_review(int(review["id"])),
        "approvals": approvals_list,
        "overrides": review_overrides or [],
        "bias_incidents": bias_incidents or [],
        "recommendation_package": recommendation if recommendation else None,
        "recommendation_status": recommendation_status,
        "why_panel": why_panel,
        "level2_requires_level1": level_1_approval is None,
        "level2_same_admin_violation": same_admin_as_level_1,
        "is_borderline": False,
        "requirement_labels": requirement_labels if requirement_labels is not None else list_review_requirement_labels(int(review["id"])),
    }
    payload["is_borderline"] = _is_borderline_review_payload(payload)
    if include_result:
        if screening_result is None:
            screening = get_screening_job(review["screening_id"], include_result=True)
            screening_result = screening.get("result") if screening else None
        payload["screening_result"] = screening_result
        payload["reviewer_notes"] = review.get("reviewer_notes", "")
    return payload


def _screening_recommendation_payload(
    recommendation_package: Dict[str, Any] | None,
) -> Dict[str, Any]:
    if not isinstance(recommendation_package, dict):
        return {}
    payload = recommendation_package.get("package")
    return payload if isinstance(payload, dict) else {}


def _screening_terminal_status(status: str | None) -> bool:
    return str(status or "").strip().upper() in {"SUCCEEDED", "FAILED"}


def _screening_presenter(
    screening: Dict[str, Any],
    review: Dict[str, Any] | None = None,
    final_decision: Dict[str, Any] | None = None,
    recommendation_package: Dict[str, Any] | None = None,
    candidate_display_name: str | None = None,
) -> Dict[str, Any]:
    if review is None:
        review = get_review_by_screening_id(screening["id"])

    has_result = screening.get("has_result")
    if has_result is None:
        has_result = screening.get("result") is not None

    if review and final_decision is None and review.get("id") is not None:
        final_decision = get_final_decision_by_review_id(int(review["id"]))
    if review and recommendation_package is None and review.get("id") is not None:
        recommendation_package = get_recommendation_package_by_review_id(int(review["id"]))

    ai_action = _resolve_ai_action(screening, review)
    decision_context = _merge_decision_context(
        review.get("original_decision") if isinstance(review, dict) and isinstance(review.get("original_decision"), dict) else {},
        screening.get("result"),
    )
    package_payload = _screening_recommendation_payload(recommendation_package)
    package_action = str(
        package_payload.get("final_action")
        or package_payload.get("decision")
        or ""
    ).strip().upper()
    final_action = ai_action
    if package_action:
        final_action = package_action
    if review and review.get("status") == "RESOLVED" and review.get("reviewer_action"):
        final_action = str(review["reviewer_action"]).upper()
    elif isinstance(final_decision, dict) and final_decision.get("final_action"):
        final_action = str(final_decision["final_action"]).upper()

    verifier_status = str(
        (recommendation_package or {}).get("verification_status") or ""
    ).strip().upper()
    deliberation_recommendation = str(decision_context.get("action") or "").strip().upper()
    deliberation_confidence = _resolve_decision_confidence_ratio(
        decision_context,
        screening_result=screening.get("result"),
        score_components=package_payload.get("score_components") if isinstance(package_payload.get("score_components"), dict) else None,
    )
    screening_result_payload = _extract_screening_result_payload(screening.get("result"))
    if screening_result_payload:
        reasoning_trace = screening_result_payload.get("reasoning_trace")
        if isinstance(reasoning_trace, dict):
            verifier_audit = reasoning_trace.get("verifier_audit")
            if not verifier_status and isinstance(verifier_audit, dict):
                verifier_status = str(verifier_audit.get("status") or "")
            sse_deliberation = reasoning_trace.get("sse_deliberation")
            if isinstance(sse_deliberation, dict):
                deliberation_recommendation = str(sse_deliberation.get("council_recommendation") or "")
                confidence_raw = sse_deliberation.get("council_confidence")
                if isinstance(confidence_raw, (int, float)):
                    if deliberation_confidence is None:
                        deliberation_confidence = _resolve_decision_confidence_ratio(
                            {},
                            fallback_confidence=confidence_raw,
                        )
    if not deliberation_recommendation and package_action:
        deliberation_recommendation = package_action
    if deliberation_confidence is None:
        deliberation_confidence = _resolve_decision_confidence_ratio(
            decision_context,
            screening_result=screening.get("result"),
            score_components=package_payload.get("score_components") if isinstance(package_payload.get("score_components"), dict) else None,
        )
    final_score = _resolve_decision_score(
        decision_context,
        screening_result=screening.get("result"),
    )
    final_confidence_pct = _resolve_decision_confidence_pct(
        decision_context,
        screening_result=screening.get("result"),
        score_components=package_payload.get("score_components") if isinstance(package_payload.get("score_components"), dict) else None,
    )

    resolved_candidate_display = str(candidate_display_name or "").strip()
    if not resolved_candidate_display:
        candidate_record = get_candidate(str(screening.get("candidate_id") or ""), include_archived=True)
        if isinstance(candidate_record, dict):
            resolved_candidate_display = _candidate_display_name(candidate_record)
    if not resolved_candidate_display:
        resolved_candidate_display = str(screening.get("candidate_id") or "")

    is_pending = not _screening_terminal_status(str(screening.get("status") or ""))
    display_final_action = final_action or ("PENDING" if is_pending else "UNKNOWN")
    display_verifier_status = verifier_status or ("PENDING" if is_pending else "UNKNOWN")
    if recommendation_package:
        verifier_display_detail = (
            f"Package {display_verifier_status.lower().replace('_', ' ')}"
            if display_verifier_status not in {"PENDING", "UNKNOWN"}
            else "Package attached"
        )
    elif is_pending:
        verifier_display_detail = "Package pending"
    else:
        verifier_display_detail = "Package unavailable"
    fairness_flags: list[str] = []
    if screening_result_payload:
        fairness_flags, _, _, _ = _extract_fairness_factors(screening_result_payload)
    presentation = _build_operator_presentation(
        decision_context,
        needs_human_review=bool(review and review.get("status") == "OPEN"),
        fairness_flags=fairness_flags,
        context="screening",
    )

    # ── Fix 3.1: Surface escalation/fairness context at top level ──
    reason_code = str(decision_context.get("reason_code") or "").strip().upper()
    escalation_reason = str(decision_context.get("reason") or "").strip()
    escalation_category = str(decision_context.get("category") or "").strip().upper()
    decision_path = decision_context.get("decision_path") if isinstance(decision_context.get("decision_path"), list) else []
    fairness_risk_score = decision_context.get("fairness_risk_score")
    evidence_status = str(decision_context.get("evidence_status") or "").strip().upper()
    blocking_gaps = decision_context.get("blocking_mandatory_gaps") if isinstance(decision_context.get("blocking_mandatory_gaps"), list) else []

    return {
        "id": screening["id"],
        "screening_id": screening["id"],
        "screening_public_id": screening.get("public_id"),
        "workflow_id": screening.get("workflow_id"),
        "public_workflow_id": screening.get("public_workflow_id") or screening.get("public_id"),
        "workflow_state": screening.get("workflow_state"),
        "job_id": screening["job_id"],
        "candidate_id": screening["candidate_id"],
        "candidate_display": resolved_candidate_display,
        "status": screening["status"],
        "stage": screening["stage"],
        "archived_at": screening.get("archived_at"),
        "created_at": screening["created_at"],
        "started_at": screening["started_at"],
        "finished_at": screening["finished_at"],
        "idempotency_key": screening.get("idempotency_key"),
        "has_result": bool(has_result),
        "needs_human_review": bool(review and review.get("status") == "OPEN"),
        "review_id": review["id"] if review else None,
        "review_public_id": review.get("public_id") if review else None,
        "review_status": review.get("status") if review else None,
        "ai_action": ai_action,
        "final_action": final_action,
        "display_final_action": display_final_action,
        "reason_code": reason_code or None,
        "escalation_reason": escalation_reason or None,
        "escalation_category": escalation_category or None,
        "decision_path": decision_path,
        "fairness_risk_score": fairness_risk_score,
        "evidence_status": evidence_status or None,
        "blocking_mandatory_gaps": blocking_gaps,
        "verifier_status": verifier_status,
        "display_verifier_status": display_verifier_status,
        "verifier_display_detail": verifier_display_detail,
        "deliberation_recommendation": deliberation_recommendation,
        "deliberation_confidence": deliberation_confidence,
        "final_score": final_score,
        "final_confidence_pct": final_confidence_pct,
        "is_pending": is_pending,
        "presentation": presentation,
    }


def _screening_response(
    screening: Dict[str, Any],
    include_result: bool = False,
    review: Dict[str, Any] | None = None,
    final_decision: Dict[str, Any] | None = None,
    recommendation_package: Dict[str, Any] | None = None,
    candidate_display_name: str | None = None,
) -> Dict[str, Any]:
    payload = _screening_presenter(
        screening,
        review=review,
        final_decision=final_decision,
        recommendation_package=recommendation_package,
        candidate_display_name=candidate_display_name,
    )
    if include_result:
        payload["result"] = screening.get("result")
        payload["error"] = screening.get("error")
        payload["trace_id"] = screening.get("trace_id")
    elif screening["status"] == "FAILED":
        payload["error"] = "Screening failed. Check service logs for details."
    return payload


def _match_response(match: Dict[str, Any], include_result: bool = False) -> Dict[str, Any]:
    has_result = match.get("has_result")
    if has_result is None:
        has_result = "screening_result" in match and match["screening_result"] is not None

    payload = {
        "id": match["id"],
        "job_id": match["job_id"],
        "candidate_id": match["candidate_id"],
        "created_at": match["created_at"],
        "has_result": bool(has_result),
    }
    if include_result:
        payload["screening_result"] = match.get("screening_result")
    return payload


def _is_loopback_request(request: Request) -> bool:
    host = (request.client.host if request.client else "").strip().lower()
    return host in {"127.0.0.1", "::1", "localhost", "testclient"}


def _can_access_sensitive_fields(request: Request) -> bool:
    principal = _principal_from_request(request)
    if principal and principal.get("role") == ADMIN_ROLE and principal.get("user_id") is not None:
        return True
    return ALLOW_LOOPBACK_SENSITIVE_ACCESS and _is_loopback_request(request)


def _resolve_timeline_visibility_scope(
    request: Request,
    screening: Dict[str, Any],
) -> str:
    principal = _principal_from_request(request)
    if principal and principal.get("role") == ADMIN_ROLE:
        return TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL
    if principal and principal.get("role") == CANDIDATE_ROLE and principal.get("user_id") is not None:
        context = _candidate_context(request)
        if str(screening.get("candidate_id") or "").strip() != str(context["candidate_id"]).strip():
            _http_error(403, "SCREENING_FORBIDDEN", "Timeline does not belong to current candidate")
        return TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE
    if ALLOW_LOOPBACK_SENSITIVE_ACCESS and _is_loopback_request(request):
        return TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL
    _http_error(403, "SENSITIVE_ACCESS_DENIED", "Timeline requires authenticated access")


def _project_candidate_timeline_payload(event: Dict[str, Any]) -> Dict[str, Any]:
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    safe_payload: Dict[str, Any] = {}
    for key in (
        "stage",
        "status",
        "created_at",
        "manual_review_required",
        "phase_progress",
        "progress_pct",
        "attempt_number",
        "next_attempt_number",
        "max_attempts",
        "backoff_seconds",
    ):
        if key in payload and payload.get(key) not in (None, "", [], {}):
            safe_payload[key] = payload.get(key)
    if event.get("workflow_state"):
        safe_payload["workflow_state"] = event.get("workflow_state")
    if event.get("public_workflow_id"):
        safe_payload["public_workflow_id"] = event.get("public_workflow_id")
    if event.get("progress"):
        safe_payload["progress"] = event.get("progress")
    return safe_payload


def _project_timeline_event_for_scope(
    event: Dict[str, Any],
    *,
    visibility_scope: str,
) -> Dict[str, Any]:
    record = dict(event)
    raw_ciphertext = str(record.pop("raw_ciphertext", None) or "").strip()
    if raw_ciphertext:
        try:
            record["raw_text"] = decrypt_restricted_payload(raw_ciphertext)
        except Exception:
            record["raw_text"] = ""
    else:
        record.setdefault("raw_text", "")
    if visibility_scope != TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE:
        return record

    projected = {
        "id": record.get("id"),
        "screening_id": record.get("screening_id"),
        "seq": record.get("seq"),
        "phase": record.get("phase"),
        "event_type": record.get("event_type"),
        "standard_event_type": record.get("standard_event_type"),
        "event_model_version": record.get("event_model_version"),
        "visibility": record.get("visibility"),
        "visibility_class": record.get("visibility_class"),
        "visible_to": record.get("visible_to"),
        "agent_id": record.get("agent_id"),
        "target_agent": record.get("target_agent"),
        "public_workflow_id": record.get("public_workflow_id"),
        "workflow_state": record.get("workflow_state"),
        "progress": record.get("progress"),
        "payload": _project_candidate_timeline_payload(record),
        "created_at": record.get("created_at"),
    }
    return {key: value for key, value in projected.items() if value is not None}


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


def _normalize_candidate_id(raw: str) -> str:
    candidate_id = (raw or "").strip()
    if not candidate_id:
        _http_error(400, "CANDIDATE_ID_REQUIRED", "candidate_id is required")
    if len(candidate_id) > 100:
        _http_error(400, "CANDIDATE_ID_TOO_LONG", "candidate_id exceeds 100 characters")
    if not CANDIDATE_ID_PATTERN.fullmatch(candidate_id):
        _http_error(
            400,
            "CANDIDATE_ID_INVALID",
            "candidate_id must contain only letters, numbers, dot, colon, dash, or underscore",
        )
    return candidate_id


def _normalize_candidate_ids(raw_values: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in raw_values:
        candidate_id = _normalize_candidate_id(raw)
        if candidate_id in seen:
            _http_error(400, "CANDIDATE_IDS_DUPLICATE", f"candidate_id duplicated in request: {candidate_id}")
        seen.add(candidate_id)
        normalized.append(candidate_id)
    if not normalized:
        _http_error(400, "CANDIDATE_IDS_REQUIRED", "At least one candidate_id is required")
    if len(normalized) > BATCH_SCREENING_MAX_CANDIDATES:
        _http_error(
            400,
            "CANDIDATE_IDS_TOO_MANY",
            f"candidate_ids exceeds maximum of {BATCH_SCREENING_MAX_CANDIDATES}",
        )
    return normalized


def _normalize_idempotency_prefix(raw: str | None) -> str | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if not IDEMPOTENCY_PREFIX_PATTERN.fullmatch(cleaned):
        _http_error(
            400,
            "IDEMPOTENCY_PREFIX_INVALID",
            "idempotency_key_prefix must be 3-80 chars using letters, numbers, dot, colon, dash, or underscore",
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


def _normalize_assignment_note(raw: str | None) -> str:
    cleaned = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > ASSIGNMENT_NOTE_MAX_CHARS:
        _http_error(
            400,
            "ASSIGNMENT_NOTE_TOO_LONG",
            f"assignment note exceeds {ASSIGNMENT_NOTE_MAX_CHARS} characters",
        )
    return cleaned


def _normalize_assignment_version_token(
    raw: str | None,
    *,
    field_name: str = "expected_assignment_updated_at",
) -> str | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if len(cleaned) > 64:
        _http_error(400, "ASSIGNMENT_VERSION_INVALID", f"{field_name} exceeds 64 characters")
    try:
        datetime.fromisoformat(cleaned)
    except ValueError:
        _http_error(400, "ASSIGNMENT_VERSION_INVALID", f"{field_name} must be an ISO-8601 timestamp")
    return cleaned


def _normalize_assignment_version_map(raw: dict[str, str]) -> dict[int, str]:
    normalized: dict[int, str] = {}
    for key, value in (raw or {}).items():
        key_clean = str(key).strip()
        if not key_clean:
            continue
        try:
            review_id = int(key_clean)
        except ValueError:
            _http_error(400, "ASSIGNMENT_VERSION_MAP_INVALID", "assignment version map keys must be review ids")
        if review_id < 1:
            _http_error(400, "ASSIGNMENT_VERSION_MAP_INVALID", "assignment version map keys must be review ids")
        normalized_token = _normalize_assignment_version_token(
            value,
            field_name=f"expected_assignment_updated_at_by_review[{review_id}]",
        )
        if normalized_token is not None:
            normalized[review_id] = normalized_token
    return normalized


def _normalize_resource_ref(raw: Any, *, field_name: str, max_length: int = 80) -> str:
    cleaned = str(raw or "").strip()
    if not cleaned:
        _http_error(400, f"{field_name.upper()}_INVALID", f"{field_name} is required")
    if len(cleaned) > max_length:
        _http_error(400, f"{field_name.upper()}_INVALID", f"{field_name} is invalid")
    return cleaned


def _resolve_job_record(job_ref: int | str, *, include_archived: bool = False) -> Dict[str, Any]:
    cleaned = _normalize_resource_ref(job_ref, field_name="job_id")
    if cleaned.isdigit():
        job = get_job(int(cleaned), include_archived=include_archived)
    elif JOB_PUBLIC_ID_PATTERN.fullmatch(cleaned):
        job = get_job_by_public_id(cleaned, include_archived=include_archived)
    else:
        _http_error(400, "JOB_ID_INVALID", "job_id must be a numeric id or job_<24 hex chars>")
    if not job:
        _http_error(404, "JOB_NOT_FOUND", f"Job not found: {cleaned}")
    return job


def _resolve_screening_record(
    screening_ref: int | str,
    *,
    include_result: bool = True,
    include_archived: bool = False,
) -> Dict[str, Any]:
    cleaned = _normalize_resource_ref(screening_ref, field_name="screening_id")
    if cleaned.isdigit():
        screening = get_screening_job(
            int(cleaned),
            include_result=include_result,
            include_archived=include_archived,
        )
    elif SCREENING_PUBLIC_ID_PATTERN.fullmatch(cleaned):
        screening = get_screening_job_by_public_id(
            cleaned,
            include_result=include_result,
            include_archived=include_archived,
        )
    else:
        _http_error(
            400,
            "SCREENING_ID_INVALID",
            "screening_id must be a numeric id or scr_<24 hex chars>",
        )
    if not screening:
        _http_error(404, "SCREENING_NOT_FOUND", f"Screening job not found: {cleaned}")
    return screening


def _resolve_review_record(review_ref: int | str) -> Dict[str, Any]:
    cleaned = _normalize_resource_ref(review_ref, field_name="review_id")
    if cleaned.isdigit():
        review = get_review(int(cleaned))
    elif REVIEW_PUBLIC_ID_PATTERN.fullmatch(cleaned):
        review = get_review_by_public_id(cleaned)
    else:
        _http_error(400, "REVIEW_ID_INVALID", "review_id must be a numeric id or rev_<24 hex chars>")
    if not review:
        _http_error(404, "REVIEW_NOT_FOUND", f"Review not found: {cleaned}")
    return review


def _resolve_candidate_generation_job_record(job_ref: int | str) -> Dict[str, Any]:
    cleaned = _normalize_resource_ref(job_ref, field_name="candidate_generation_job_id")
    if cleaned.isdigit():
        job = get_candidate_generation_job(int(cleaned))
    elif CANDIDATE_GENERATION_JOB_PUBLIC_ID_PATTERN.fullmatch(cleaned):
        job = get_candidate_generation_job_by_public_id(cleaned)
    else:
        _http_error(
            400,
            "CANDIDATE_GENERATION_JOB_ID_INVALID",
            "candidate generation job id must be numeric or cgen_<24 hex chars>",
        )
    if not job:
        _http_error(404, "CANDIDATE_GENERATION_JOB_NOT_FOUND", f"Candidate generation job not found: {cleaned}")
    return job


def _resolve_job_generation_job_record(job_ref: int | str) -> Dict[str, Any]:
    cleaned = _normalize_resource_ref(job_ref, field_name="job_generation_job_id")
    if cleaned.isdigit():
        job = get_job_generation_job(int(cleaned))
    elif JOB_GENERATION_JOB_PUBLIC_ID_PATTERN.fullmatch(cleaned):
        job = get_job_generation_job_by_public_id(cleaned)
    else:
        _http_error(
            400,
            "JOB_GENERATION_JOB_ID_INVALID",
            "job generation job id must be numeric or jgen_<24 hex chars>",
        )
    if not job:
        _http_error(404, "JOB_GENERATION_JOB_NOT_FOUND", f"Job generation job not found: {cleaned}")
    return job


def _normalize_review_ids(raw_values: list[int | str]) -> list[int]:
    normalized: list[int] = []
    seen: set[int] = set()
    for raw in raw_values:
        value = int(_resolve_review_record(raw)["id"])
        if value in seen:
            _http_error(400, "REVIEW_IDS_DUPLICATE", f"review_id duplicated in request: {value}")
        seen.add(value)
        normalized.append(value)
    if not normalized:
        _http_error(400, "REVIEW_IDS_REQUIRED", "At least one review_id is required")
    return normalized


def _normalize_job_ids(raw_values: list[int | str]) -> list[int]:
    normalized: list[int] = []
    seen: set[int] = set()
    for raw in raw_values:
        value = int(_resolve_job_record(raw)["id"])
        if value in seen:
            _http_error(400, "JOB_IDS_DUPLICATE", f"job_id duplicated in request: {value}")
        seen.add(value)
        normalized.append(value)
    if not normalized:
        _http_error(400, "JOB_IDS_REQUIRED", "At least one job_id is required")
    if len(normalized) > BATCH_SCREENING_MAX_JOBS:
        _http_error(
            400,
            "JOB_IDS_TOO_MANY",
            f"job_ids exceeds maximum of {BATCH_SCREENING_MAX_JOBS}",
        )
    return normalized


def _normalize_final_reason(raw: str | None) -> str:
    cleaned = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        _http_error(400, "FINAL_REASON_REQUIRED", "final reason is required")
    if len(cleaned) > FINAL_REASON_MAX_CHARS:
        _http_error(
            400,
            "FINAL_REASON_TOO_LONG",
            f"final reason exceeds {FINAL_REASON_MAX_CHARS} characters",
        )
    return cleaned


def _normalize_final_summary(raw: str | None) -> str | None:
    cleaned = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return None
    if len(cleaned) > FINAL_SUMMARY_MAX_CHARS:
        _http_error(
            400,
            "FINAL_SUMMARY_TOO_LONG",
            f"final summary exceeds {FINAL_SUMMARY_MAX_CHARS} characters",
        )
    return cleaned


def _parse_semver(version_text: str) -> tuple[int, int, int] | None:
    cleaned = str(version_text or "").strip().lstrip("vV")
    if not cleaned:
        return None
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", cleaned)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _version_at_least(version_text: str, minimum_text: str) -> bool:
    parsed_version = _parse_semver(version_text)
    parsed_minimum = _parse_semver(minimum_text)
    if parsed_version is None or parsed_minimum is None:
        return False
    return parsed_version >= parsed_minimum


def _string_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    output: list[str] = []
    for item in raw:
        text = str(item).strip()
        if text:
            output.append(text)
    return output


def _recommendation_for_review_or_error(review_id: int | str) -> Dict[str, Any]:
    review = _resolve_review_record(review_id)
    resolved_review_id = int(review["id"])
    package = get_recommendation_package_by_review_id(resolved_review_id)
    if not package:
        _http_error(
            409,
            "RECOMMENDATION_REQUIRED",
            "Recommendation package is required before approval.",
        )
    if package.get("verification_status") == RECOMMENDATION_STATUS_UNTRUSTED:
        _http_error(
            409,
            "UNTRUSTED_OUTPUT",
            "Recommendation package validation failed; rerun deliberation or use manual review.",
        )
    package_payload = package.get("package")
    if isinstance(package_payload, dict):
        decision = str(package_payload.get("final_action") or package_payload.get("decision") or "").strip().upper()
        if decision not in REVIEW_ALLOWED_ACTIONS:
            _http_error(409, "RECOMMENDATION_INVALID", "Recommendation package decision is invalid.")
        if not isinstance(package_payload.get("deliberation_v2"), dict):
            _http_error(409, "DELIBERATION_REQUIRED", "Recommendation package is missing deliberation results.")
    return package


def _approval_state_for_review(review_id: int | str) -> str:
    review = _resolve_review_record(review_id)
    resolved_review_id = int(review["id"])
    final_decision = get_final_decision_by_review_id(resolved_review_id)
    if final_decision:
        action = str(final_decision.get("final_action") or "").upper()
        if action == "REJECT":
            return APPROVAL_STATE_REJECTED
        return APPROVAL_STATE_APPROVED

    approvals = list_review_approvals(resolved_review_id)
    if any(int(item.get("level") or 0) == 2 for item in approvals):
        return APPROVAL_STATE_PENDING_2
    if any(int(item.get("level") or 0) == 1 for item in approvals):
        return APPROVAL_STATE_PENDING_2
    return APPROVAL_STATE_PENDING_1


def _normalize_override_notes(raw: str) -> str:
    cleaned = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        _http_error(400, "OVERRIDE_NOTES_REQUIRED", "override_notes is required")
    if len(cleaned) > 4000:
        _http_error(400, "OVERRIDE_NOTES_TOO_LONG", "override_notes exceeds 4000 characters")
    return cleaned


def _normalize_appeal_addendum_type(raw: str) -> str:
    cleaned = (raw or "").strip().upper().replace("-", "_").replace(" ", "_")
    if cleaned not in ALLOWED_APPEAL_ADDENDUM_TYPES:
        _http_error(
            400,
            "APPEAL_ADDENDUM_TYPE_INVALID",
            "addendum_type must be CORRECTED_DATES, WORKING_LINKS, or CLARIFYING_BULLETS",
        )
    return cleaned


def _normalize_appeal_addendum(raw: str) -> str:
    cleaned = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        _http_error(400, "APPEAL_ADDENDUM_REQUIRED", "addendum is required")
    if len(cleaned) > 4000:
        _http_error(400, "APPEAL_ADDENDUM_TOO_LONG", "addendum exceeds 4000 characters")
    return cleaned


def _approval_notes_for_action(action: str, reason: str) -> str:
    return f"ACTION={action}; REASON={reason[:500]}"


def _default_final_summary(
    review: Dict[str, Any],
    screening_result: Dict[str, Any] | None,
    final_action: str,
    final_reason: str,
) -> str:
    score = review.get("ai_score")
    flags = review.get("fairness_flags") or []
    result_payload = screening_result or {}
    screening_payload = (
        result_payload.get("screening_result")
        if isinstance(result_payload.get("screening_result"), dict)
        else result_payload
    )
    explanation = ""
    if isinstance(screening_payload, dict):
        raw_explanation = screening_payload.get("explanation")
        if isinstance(raw_explanation, str):
            explanation = raw_explanation.strip()
    score_text = f"{score:.3f}" if isinstance(score, (int, float)) else "n/a"
    flags_text = ", ".join(str(item) for item in flags) if flags else "none"
    reason_excerpt = final_reason[:240]
    explanation_excerpt = explanation[:280] if explanation else "No model explanation captured."
    summary = (
        f"Final action {final_action}. "
        f"AI suggested {review.get('ai_action', 'UNKNOWN')} at score {score_text}. "
        f"Fairness flags: {flags_text}. "
        f"Admin reason: {reason_excerpt}. "
        f"Evidence: {explanation_excerpt}"
    )
    if len(summary) > FINAL_SUMMARY_MAX_CHARS:
        return summary[:FINAL_SUMMARY_MAX_CHARS]
    return summary


def _classify_openai_summary_error(exc: Exception) -> str:
    text = str(exc).lower()
    if "timeout" in text:
        return "OPENAI_TIMEOUT"
    if "insufficient_quota" in text or "exceeded your current quota" in text:
        return "OPENAI_QUOTA_EXCEEDED"
    if "invalid_api_key" in text or "invalid api key" in text or "authentication" in text:
        return "OPENAI_AUTH_FAILED"
    if "rate limit" in text or "429" in text:
        return "OPENAI_RATE_LIMITED"
    return "OPENAI_FAILED"


def _redact_sensitive_prompt_text(raw: str, *, max_chars: int) -> str:
    cleaned = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return ""
    redacted = EMAIL_REDACTION_PATTERN.sub("[REDACTED_EMAIL]", cleaned)
    redacted = BEARER_TOKEN_REDACTION_PATTERN.sub("Bearer [REDACTED_TOKEN]", redacted)
    redacted = SECRET_ASSIGNMENT_REDACTION_PATTERN.sub("[REDACTED_SECRET_ASSIGNMENT]", redacted)
    redacted = OPENAI_SECRET_REDACTION_PATTERN.sub("[REDACTED_SECRET]", redacted)
    redacted = PHONE_REDACTION_PATTERN.sub("[REDACTED_PHONE]", redacted)
    redacted = re.sub(r"\s+", " ", redacted).strip()
    if len(redacted) > max_chars:
        return redacted[:max_chars]
    return redacted


def _sanitize_final_summary_text(raw: str) -> str:
    return _redact_sensitive_prompt_text(raw, max_chars=FINAL_SUMMARY_MAX_CHARS)


def _sanitize_decision_support_payload(raw_payload: Any) -> Dict[str, Any]:
    if not isinstance(raw_payload, dict):
        return {}
    recommended_action = str(raw_payload.get("recommended_action") or "").strip().upper()
    if recommended_action not in REVIEW_ALLOWED_ACTIONS:
        return {}
    rationale = _redact_sensitive_prompt_text(
        str(raw_payload.get("rationale") or ""),
        max_chars=320,
    )
    return {
        "recommended_action": recommended_action,
        "rationale": rationale,
    }


def _serialize_final_summary_prompt_payload(payload: Dict[str, Any], *, max_chars: int) -> str:
    """Serialize prompt payload with field-level truncation and valid JSON output."""
    normalized_payload = dict(payload)
    fairness_flags = normalized_payload.get("fairness_flags")
    if isinstance(fairness_flags, list):
        normalized_payload["fairness_flags"] = [str(item) for item in fairness_flags]
    else:
        normalized_payload["fairness_flags"] = []

    def _encoded(data: Dict[str, Any]) -> str:
        return json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":"))

    encoded = _encoded(normalized_payload)
    if len(encoded) <= max_chars:
        return encoded

    # Shrink variable-size fields first while preserving payload shape.
    for _ in range(20):
        changed = False
        for key, floor in (("model_explanation_excerpt", 64), ("final_reason", 64)):
            value = normalized_payload.get(key)
            if isinstance(value, str) and len(value) > floor:
                next_len = max(floor, int(len(value) * 0.8))
                if next_len < len(value):
                    normalized_payload[key] = value[:next_len]
                    changed = True

        flags_value = normalized_payload.get("fairness_flags")
        if isinstance(flags_value, list) and flags_value:
            if len(flags_value) > 3:
                normalized_payload["fairness_flags"] = flags_value[:-1]
                changed = True
            else:
                truncated_flags: list[str] = []
                any_flag_changed = False
                for item in flags_value:
                    item_text = str(item)
                    if len(item_text) > 24:
                        item_text = item_text[: max(24, int(len(item_text) * 0.75))]
                        any_flag_changed = True
                    truncated_flags.append(item_text)
                if any_flag_changed:
                    normalized_payload["fairness_flags"] = truncated_flags
                    changed = True

        encoded = _encoded(normalized_payload)
        if len(encoded) <= max_chars:
            return encoded
        if not changed:
            break

    normalized_payload["model_explanation_excerpt"] = str(normalized_payload.get("model_explanation_excerpt") or "")[:64]
    normalized_payload["final_reason"] = str(normalized_payload.get("final_reason") or "")[:64]
    flags_value = normalized_payload.get("fairness_flags")
    if isinstance(flags_value, list):
        normalized_payload["fairness_flags"] = [str(item)[:24] for item in flags_value[:2]]
    encoded = _encoded(normalized_payload)
    if len(encoded) <= max_chars:
        return encoded

    minimal_payload = {
        "review_id": int(normalized_payload.get("review_id") or 0),
        "job_id": int(normalized_payload.get("job_id") or 0),
        "candidate_ref": str(normalized_payload.get("candidate_ref") or ""),
        "ai_action": str(normalized_payload.get("ai_action") or "UNKNOWN"),
        "ai_score": normalized_payload.get("ai_score"),
        "fairness_flags": [],
        "final_action": str(normalized_payload.get("final_action") or ""),
        "final_reason": "",
        "model_explanation_excerpt": "",
    }
    return _encoded(minimal_payload)


def _hash_identifier(value: str, prefix: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def _build_final_summary_ai_prompt_payload(
    *,
    review: Dict[str, Any],
    screening_result: Dict[str, Any] | None,
    final_action: str,
    final_reason: str,
) -> Dict[str, Any]:
    screening_payload = _extract_screening_result_payload(screening_result)
    explanation = _redact_sensitive_prompt_text(
        str(screening_payload.get("explanation") or ""),
        max_chars=500,
    )
    fairness_flags = review.get("fairness_flags") or []
    sanitized_flags: list[str] = []
    for item in fairness_flags:
        redacted_flag = _redact_sensitive_prompt_text(str(item), max_chars=80)
        if redacted_flag:
            sanitized_flags.append(redacted_flag)
    candidate_ref = _hash_identifier(str(review["candidate_id"]), "cand")

    return {
        "review_id": int(review["id"]),
        "job_id": int(review["job_id"]),
        "candidate_ref": candidate_ref,
        "ai_action": str(review.get("ai_action") or "UNKNOWN"),
        "ai_score": review.get("ai_score"),
        "fairness_flags": sanitized_flags,
        "final_action": final_action,
        "final_reason": _redact_sensitive_prompt_text(final_reason, max_chars=500),
        "model_explanation_excerpt": explanation,
    }


async def _generate_final_summary_with_decision_support(
    *,
    review: Dict[str, Any],
    screening_result: Dict[str, Any] | None,
    final_action: str,
    final_reason: str,
) -> tuple[str | None, Dict[str, Any]]:
    run_id = str(uuid.uuid4())
    settings = get_openai_settings()
    metadata: Dict[str, Any] = {
        "provider": "openai",
        "model": settings.get("model") or "",
        "latency_ms": 0.0,
        "error_code": "",
        "run_id": run_id,
        "used_fallback": False,
        "decision_support": {},
    }

    if not FINAL_SUMMARY_AI_ENABLED:
        metadata["error_code"] = "FINAL_SUMMARY_AI_DISABLED"
        return None, metadata

    client = get_openai_client()
    if client is None:
        metadata["error_code"] = "OPENAI_NOT_CONFIGURED"
        return None, metadata

    payload = _build_final_summary_ai_prompt_payload(
        review=review,
        screening_result=screening_result,
        final_action=final_action,
        final_reason=final_reason,
    )
    user_text = _serialize_final_summary_prompt_payload(
        payload,
        max_chars=FINAL_SUMMARY_AI_MAX_INPUT_CHARS,
    )

    schema = {
        "type": "object",
        "properties": {
            "final_summary": {"type": "string", "maxLength": FINAL_SUMMARY_MAX_CHARS},
            "decision_support": {
                "type": "object",
                "properties": {
                    "recommended_action": {"type": "string", "enum": ["ACCEPT", "REJECT", "ESCALATE"]},
                    "rationale": {"type": "string", "maxLength": 320},
                },
                "required": ["recommended_action", "rationale"],
                "additionalProperties": False,
            },
        },
        "required": ["final_summary", "decision_support"],
        "additionalProperties": False,
    }
    started = time.perf_counter()
    try:
        response = await asyncio.wait_for(
            create_model_response(
                client=client,
                model=str(settings.get("model") or "gpt-5.4-2026-03-05"),
                system_prompt=(
                    "You produce concise final hiring review summaries for audit trails. "
                    "Return JSON matching the schema exactly. Keep content factual, concise, and non-sensitive."
                ),
                user_text=user_text,
                schema_name="final_review_summary",
                schema=schema,
                temperature=FINAL_SUMMARY_AI_TEMPERATURE,
                max_output_tokens=FINAL_SUMMARY_AI_MAX_OUTPUT_TOKENS,
            ),
            timeout=float(FINAL_SUMMARY_AI_TIMEOUT_SECONDS),
        )
        raw_text = extract_response_text(response)
        if not raw_text:
            metadata["error_code"] = "OPENAI_INVALID_RESPONSE"
            return None, metadata
        parsed = safe_json_loads(raw_text)
        if not parsed:
            metadata["error_code"] = "OPENAI_INVALID_RESPONSE"
            return None, metadata
        summary_text = _sanitize_final_summary_text(str(parsed.get("final_summary") or ""))
        if not summary_text:
            metadata["error_code"] = "OPENAI_OUTPUT_REDACTED"
            return None, metadata

        metadata["decision_support"] = _sanitize_decision_support_payload(parsed.get("decision_support"))
        return summary_text, metadata
    except asyncio.TimeoutError:
        metadata["error_code"] = "OPENAI_TIMEOUT"
        return None, metadata
    except OpenAIError as exc:
        metadata["error_code"] = _classify_openai_summary_error(exc)
        return None, metadata
    except Exception as exc:
        metadata["error_code"] = _classify_openai_summary_error(exc)
        return None, metadata
    finally:
        metadata["latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        logger.info(
            "final_summary_ai_attempt",
            extra={
                "review_id": review.get("id"),
                "run_id": run_id,
                "model": metadata.get("model"),
                "latency_ms": metadata.get("latency_ms"),
                "error_code": metadata.get("error_code"),
            },
        )


async def _resolve_final_summary_with_metadata(
    *,
    review: Dict[str, Any],
    screening_result: Dict[str, Any] | None,
    final_action: str,
    final_reason: str,
    summary: str | None,
) -> tuple[str, Dict[str, Any]]:
    normalized_summary = _normalize_final_summary(summary)
    summary_requested_generation = summary is None or not summary.strip()
    if normalized_summary:
        return normalized_summary, {
            "summary_generated": False,
            "summary_source": "manual",
            "summary_model_metadata": {
                "model": "",
                "latency_ms": 0.0,
                "error_code": "",
                "run_id": "",
            },
            "decision_support": {},
        }

    generated_summary, ai_metadata = await _generate_final_summary_with_decision_support(
        review=review,
        screening_result=screening_result,
        final_action=final_action,
        final_reason=final_reason,
    )
    sanitized_decision_support = _sanitize_decision_support_payload(ai_metadata.get("decision_support"))
    if generated_summary:
        sanitized_summary = _sanitize_final_summary_text(generated_summary)
        if not sanitized_summary:
            if not ai_metadata.get("error_code"):
                ai_metadata["error_code"] = "OPENAI_OUTPUT_REDACTED"
        else:
            return sanitized_summary, {
                "summary_generated": summary_requested_generation,
                "summary_source": "gpt-5.4",
                "summary_model_metadata": {
                    "model": ai_metadata.get("model", ""),
                    "latency_ms": ai_metadata.get("latency_ms", 0.0),
                    "error_code": ai_metadata.get("error_code", ""),
                    "run_id": ai_metadata.get("run_id", ""),
                },
                "decision_support": sanitized_decision_support,
            }

    fallback_summary = _default_final_summary(
        review,
        screening_result,
        final_action,
        final_reason,
    )
    return fallback_summary, {
        "summary_generated": summary_requested_generation,
        "summary_source": "fallback_template",
        "summary_model_metadata": {
            "model": ai_metadata.get("model", ""),
            "latency_ms": ai_metadata.get("latency_ms", 0.0),
            "error_code": ai_metadata.get("error_code", ""),
            "run_id": ai_metadata.get("run_id", ""),
        },
        "decision_support": sanitized_decision_support,
    }


def _empty_verifier_summary() -> Dict[str, Any]:
    return {
        "available": False,
        "summary": "",
        "key_findings": [],
        "escalation_reason": "",
        "recommended_operator_focus": "",
        "claim_refs": [],
        "source": "",
        "generated_at": "",
        "model_metadata": {
            "model": "",
            "latency_ms": 0.0,
            "error_code": "",
            "run_id": "",
        },
        "used_fallback": False,
    }


def _run_async_for_sync_ui(factory: Callable[[], Awaitable[_AsyncResultT]]) -> _AsyncResultT:
    """Run async-only helpers from sync render paths without assuming loop ownership."""

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())

    result: dict[str, _AsyncResultT] = {}
    error: dict[str, BaseException] = {}

    def _worker() -> None:
        try:
            result["value"] = asyncio.run(factory())
        except BaseException as exc:  # pragma: no cover - re-raised on caller thread
            error["value"] = exc

    thread = threading.Thread(
        target=_worker,
        name="screening-verifier-summary",
        daemon=True,
    )
    thread.start()
    thread.join()
    if "value" in error:
        raise error["value"]
    return cast(_AsyncResultT, result["value"])


def _sanitize_verifier_summary_lines(raw_items: Any, *, max_items: int, max_chars: int) -> list[str]:
    if not isinstance(raw_items, list):
        return []
    cleaned: list[str] = []
    for item in raw_items:
        normalized = _redact_sensitive_prompt_text(str(item or ""), max_chars=max_chars)
        if not normalized:
            continue
        cleaned.append(normalized)
        if len(cleaned) >= max_items:
            break
    return cleaned


def _build_verifier_summary_fallback(
    *,
    why_panel: Dict[str, Any] | None,
    source: str = "fallback_template",
    model_metadata: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    panel = why_panel if isinstance(why_panel, dict) else {}
    decision_facts = panel.get("decision_facts") if isinstance(panel.get("decision_facts"), dict) else {}
    presentation = panel.get("presentation") if isinstance(panel.get("presentation"), dict) else {}
    summary_text = _redact_sensitive_prompt_text(
        str(panel.get("summary_paragraph") or presentation.get("explanation_line") or ""),
        max_chars=FINAL_SUMMARY_MAX_CHARS,
    )
    if not summary_text and decision_facts:
        summary_text = _redact_sensitive_prompt_text(
            _fallback_why_panel_summary(
                decision_facts,
                list(panel.get("auto_approve_blockers_display") or []),
            ),
            max_chars=FINAL_SUMMARY_MAX_CHARS,
        )

    escalation_reason = _redact_sensitive_prompt_text(
        str(presentation.get("blocker_summary") or ""),
        max_chars=240,
    )
    if not escalation_reason and decision_facts:
        action = str(decision_facts.get("action") or "").strip().upper()
        if action == "ACCEPT" and bool(decision_facts.get("auto_approve_eligible")):
            escalation_reason = "Candidate met the strong-candidate auto-approval policy."
        elif action == "REJECT":
            escalation_reason = "Candidate does not meet enough job requirements."

    operator_focus = _redact_sensitive_prompt_text(
        str(
            presentation.get("reviewer_action")
            or presentation.get("next_action_label")
            or "Inspect the detailed timeline only if the decision still appears inconsistent."
        ),
        max_chars=240,
    )

    key_findings: list[str] = []
    canonical_metrics = panel.get("canonical_metrics") if isinstance(panel.get("canonical_metrics"), dict) else {}
    score_display = str(canonical_metrics.get("score_display") or "").strip()
    confidence_display = str(canonical_metrics.get("confidence_display") or "").strip()
    fairness_display = str(canonical_metrics.get("fairness_risk_display") or "").strip()
    if score_display or confidence_display or fairness_display:
        metric_bits = [
            bit
            for bit in [
                score_display and f"Score {score_display}",
                confidence_display and f"Decision confidence {confidence_display}",
                fairness_display and f"Fairness risk {fairness_display}",
            ]
            if bit
        ]
        if metric_bits:
            key_findings.append("Canonical metrics: " + " · ".join(metric_bits))
    blocker_summary = _redact_sensitive_prompt_text(str(presentation.get("blocker_summary") or ""), max_chars=180)
    if blocker_summary:
        key_findings.append(blocker_summary)
    fairness_label = _redact_sensitive_prompt_text(
        str(presentation.get("fairness_status_label") or ""),
        max_chars=120,
    )
    if fairness_label:
        key_findings.append(fairness_label)
    evidence_status = _redact_sensitive_prompt_text(
        str(decision_facts.get("evidence_status") or ""),
        max_chars=80,
    )
    if evidence_status:
        key_findings.append(f"Evidence status: {evidence_status.title()}")
    key_findings.extend(
        _sanitize_verifier_summary_lines(
            list(panel.get("auto_approve_blockers_display") or []),
            max_items=2,
            max_chars=180,
        )
    )

    claim_refs = _sanitize_verifier_summary_lines(
        list(panel.get("summary_claim_refs") or list(panel.get("verifier_refs") or [])),
        max_items=5,
        max_chars=60,
    )
    available = bool(summary_text or key_findings or escalation_reason)
    now_text = datetime.now(timezone.utc).isoformat()
    metadata = {
        "model": str((model_metadata or {}).get("model") or ""),
        "latency_ms": float((model_metadata or {}).get("latency_ms") or 0.0),
        "error_code": str((model_metadata or {}).get("error_code") or ""),
        "run_id": str((model_metadata or {}).get("run_id") or ""),
    }
    return {
        "available": available,
        "summary": summary_text or "Verifier analysis summary unavailable; review the structured decision evidence below.",
        "key_findings": key_findings[:5],
        "escalation_reason": escalation_reason,
        "recommended_operator_focus": operator_focus,
        "claim_refs": claim_refs,
        "source": source,
        "generated_at": now_text,
        "model_metadata": metadata,
        "used_fallback": True,
    }


def _extract_verifier_timeline_text(event: Dict[str, Any]) -> str:
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    fragments: list[str] = []
    for key in ("summary", "rationale", "reason", "recommendation", "decision", "status", "severity"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            fragments.append(f"{key}: {value.strip()}")
    reason_codes = payload.get("reason_codes")
    if isinstance(reason_codes, list) and reason_codes:
        fragments.append(
            "reason_codes: " + ", ".join(_sanitize_verifier_summary_lines(reason_codes, max_items=5, max_chars=40))
        )
    raw_text = str(event.get("raw_text") or "").strip()
    if raw_text:
        fragments.append(raw_text)
    if not fragments and payload:
        fragments.append(json.dumps(payload, ensure_ascii=True, sort_keys=True))
    return _redact_sensitive_prompt_text(
        " | ".join(fragment for fragment in fragments if fragment),
        max_chars=VERIFIER_SUMMARY_AI_MAX_EVENT_TEXT_CHARS,
    )


def _build_verifier_timeline_prompt_events(screening_id: int) -> list[Dict[str, str]]:
    raw_events = list_screening_timeline_events(
        screening_id=screening_id,
        after_seq=0,
        limit=max(VERIFIER_SUMMARY_AI_MAX_TIMELINE_EVENTS * 4, 12),
        visibility_scope=TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL,
    )
    relevant_event_types = {
        "agent_assessment",
        "challenge",
        "rebuttal",
        "recommendation_revision",
        "conflict_recorded",
        "conflict_resolved",
        "consensus",
        "verifier_persisted",
        "verifier_summary",
        "package_ready",
    }
    relevant: list[Dict[str, str]] = []
    for event in reversed(raw_events):
        event_type = str(event.get("event_type") or "").strip()
        phase = str(event.get("phase") or "").strip()
        if event_type not in relevant_event_types and phase not in {
            "conflict_resolution",
            "consensus",
            "recommendation_revision",
            "initial_analysis",
        }:
            continue
        projected = _project_timeline_event_for_scope(
            event,
            visibility_scope=TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL,
        )
        text = _extract_verifier_timeline_text(projected)
        if not text:
            continue
        relevant.append(
            {
                "ref": f"seq-{int(projected.get('seq') or 0)}",
                "event_type": event_type,
                "phase": phase,
                "text": text,
            }
        )
        if len(relevant) >= VERIFIER_SUMMARY_AI_MAX_TIMELINE_EVENTS:
            break
    relevant.reverse()
    return relevant


def _serialize_verifier_summary_prompt_payload(payload: Dict[str, Any], *, max_chars: int) -> str:
    normalized = dict(payload)
    timeline_events = list(normalized.get("timeline_events") or [])
    encoded = json.dumps(normalized, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    if len(encoded) <= max_chars:
        return encoded

    for _ in range(20):
        changed = False
        if timeline_events:
            for item in timeline_events:
                text = str(item.get("text") or "")
                if len(text) > 96:
                    item["text"] = text[: max(96, int(len(text) * 0.8))]
                    changed = True
            if len(timeline_events) > 4:
                timeline_events = timeline_events[-max(4, len(timeline_events) - 1) :]
                changed = True
            normalized["timeline_events"] = timeline_events
        for key, floor in (("summary_paragraph", 120), ("operator_explanation", 120), ("escalation_reason", 80)):
            value = normalized.get(key)
            if isinstance(value, str) and len(value) > floor:
                normalized[key] = value[: max(floor, int(len(value) * 0.8))]
                changed = True
        encoded = json.dumps(normalized, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        if len(encoded) <= max_chars:
            return encoded
        if not changed:
            break

    normalized["timeline_events"] = [
        {
            "ref": str(item.get("ref") or ""),
            "event_type": str(item.get("event_type") or ""),
            "phase": str(item.get("phase") or ""),
            "text": str(item.get("text") or "")[:96],
        }
        for item in list(normalized.get("timeline_events") or [])[:4]
    ]
    normalized["summary_paragraph"] = str(normalized.get("summary_paragraph") or "")[:120]
    normalized["operator_explanation"] = str(normalized.get("operator_explanation") or "")[:120]
    normalized["escalation_reason"] = str(normalized.get("escalation_reason") or "")[:80]
    return json.dumps(normalized, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _build_verifier_summary_prompt_payload(
    *,
    screening: Dict[str, Any],
    why_panel: Dict[str, Any],
    timeline_events: list[Dict[str, str]],
) -> Dict[str, Any]:
    decision_facts = why_panel.get("decision_facts") if isinstance(why_panel.get("decision_facts"), dict) else {}
    canonical_metrics = why_panel.get("canonical_metrics") if isinstance(why_panel.get("canonical_metrics"), dict) else {}
    presentation = why_panel.get("presentation") if isinstance(why_panel.get("presentation"), dict) else {}
    return {
        "screening_ref": str(screening.get("public_id") or screening.get("id") or ""),
        "summary_paragraph": _redact_sensitive_prompt_text(str(why_panel.get("summary_paragraph") or ""), max_chars=400),
        "operator_explanation": _redact_sensitive_prompt_text(str(presentation.get("explanation_line") or ""), max_chars=220),
        "escalation_reason": _redact_sensitive_prompt_text(str(presentation.get("blocker_summary") or ""), max_chars=220),
        "decision_facts": {
            "action": str(decision_facts.get("action") or ""),
            "reason_code": str(decision_facts.get("reason_code") or ""),
            "policy_version": str(decision_facts.get("policy_version") or ""),
            "auto_approve_eligible": bool(decision_facts.get("auto_approve_eligible")),
            "auto_approve_blockers": _sanitize_verifier_summary_lines(
                list(decision_facts.get("auto_approve_blockers") or []),
                max_items=5,
                max_chars=64,
            ),
            "blocking_mandatory_gaps": _sanitize_verifier_summary_lines(
                list(decision_facts.get("blocking_mandatory_gaps") or []),
                max_items=3,
                max_chars=120,
            ),
            "insufficient_evidence_reasons": _sanitize_verifier_summary_lines(
                list(decision_facts.get("insufficient_evidence_reasons") or []),
                max_items=3,
                max_chars=120,
            ),
            "fairness_findings": _sanitize_verifier_summary_lines(
                list(decision_facts.get("fairness_findings") or []),
                max_items=3,
                max_chars=120,
            ),
            "fairness_routing_reason": str(decision_facts.get("fairness_routing_reason") or ""),
            "evidence_status": str(decision_facts.get("evidence_status") or ""),
        },
        "canonical_metrics": {
            "score_display": str(canonical_metrics.get("score_display") or ""),
            "confidence_display": str(canonical_metrics.get("confidence_display") or ""),
            "fairness_risk_display": str(canonical_metrics.get("fairness_risk_display") or ""),
        },
        "verifier_refs": _sanitize_verifier_summary_lines(
            list(why_panel.get("verifier_refs") or []),
            max_items=5,
            max_chars=60,
        ),
        "claim_refs": _sanitize_verifier_summary_lines(
            list(why_panel.get("summary_claim_refs") or []),
            max_items=5,
            max_chars=60,
        ),
        "timeline_events": timeline_events,
    }


def _sanitize_verifier_summary_payload(raw_payload: Any) -> Dict[str, Any]:
    if not isinstance(raw_payload, dict):
        return {}
    summary = _redact_sensitive_prompt_text(str(raw_payload.get("summary") or ""), max_chars=FINAL_SUMMARY_MAX_CHARS)
    key_findings = _sanitize_verifier_summary_lines(raw_payload.get("key_findings"), max_items=5, max_chars=180)
    escalation_reason = _redact_sensitive_prompt_text(
        str(raw_payload.get("escalation_reason") or ""),
        max_chars=240,
    )
    recommended_operator_focus = _redact_sensitive_prompt_text(
        str(raw_payload.get("recommended_operator_focus") or ""),
        max_chars=240,
    )
    claim_refs = _sanitize_verifier_summary_lines(raw_payload.get("claim_refs"), max_items=5, max_chars=60)
    if not summary:
        return {}
    return {
        "summary": summary,
        "key_findings": key_findings,
        "escalation_reason": escalation_reason,
        "recommended_operator_focus": recommended_operator_focus,
        "claim_refs": claim_refs,
    }


async def _generate_screening_verifier_summary(
    *,
    screening: Dict[str, Any],
    why_panel: Dict[str, Any],
) -> tuple[Dict[str, Any] | None, Dict[str, Any]]:
    run_id = str(uuid.uuid4())
    settings = get_openai_settings()
    metadata: Dict[str, Any] = {
        "provider": "openai",
        "model": str(settings.get("model") or "gpt-5.4-2026-03-05"),
        "latency_ms": 0.0,
        "error_code": "",
        "run_id": run_id,
        "used_fallback": False,
    }
    if not VERIFIER_SUMMARY_AI_ENABLED:
        metadata["error_code"] = "VERIFIER_SUMMARY_AI_DISABLED"
        return None, metadata

    client = get_openai_client()
    if client is None:
        metadata["error_code"] = "OPENAI_NOT_CONFIGURED"
        return None, metadata

    screening_id = int(screening.get("id") or 0)
    timeline_events = _build_verifier_timeline_prompt_events(screening_id) if screening_id > 0 else []
    payload = _build_verifier_summary_prompt_payload(
        screening=screening,
        why_panel=why_panel,
        timeline_events=timeline_events,
    )
    user_text = _serialize_verifier_summary_prompt_payload(
        payload,
        max_chars=VERIFIER_SUMMARY_AI_MAX_INPUT_CHARS,
    )
    schema = {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "maxLength": FINAL_SUMMARY_MAX_CHARS},
            "key_findings": {
                "type": "array",
                "items": {"type": "string", "maxLength": 180},
                "maxItems": 5,
            },
            "escalation_reason": {"type": "string", "maxLength": 240},
            "recommended_operator_focus": {"type": "string", "maxLength": 240},
            "claim_refs": {
                "type": "array",
                "items": {"type": "string", "maxLength": 60},
                "maxItems": 5,
            },
        },
        "required": [
            "summary",
            "key_findings",
            "escalation_reason",
            "recommended_operator_focus",
            "claim_refs",
        ],
        "additionalProperties": False,
    }
    started = time.perf_counter()
    try:
        response = await asyncio.wait_for(
            create_model_response(
                client=client,
                model=metadata["model"],
                system_prompt=(
                    "You summarize verifier reasoning for an internal hiring admin page. "
                    "Return strict JSON that explains the final decision in concise, factual language. "
                    "Do not expose secrets, credentials, or raw sensitive identifiers."
                ),
                user_text=user_text,
                schema_name="screening_verifier_summary",
                schema=schema,
                # This summary is a short, structured admin explanation. Using the
                # default xhigh reasoning budget here wastes output tokens and can
                # starve the visible JSON response before it is emitted.
                reasoning_effort="none",
                allow_reasoning_override=True,
                temperature=VERIFIER_SUMMARY_AI_TEMPERATURE,
                max_output_tokens=VERIFIER_SUMMARY_AI_MAX_OUTPUT_TOKENS,
            ),
            timeout=float(VERIFIER_SUMMARY_AI_TIMEOUT_SECONDS),
        )
        raw_text = extract_response_text(response)
        if not raw_text:
            metadata["error_code"] = "OPENAI_INVALID_RESPONSE"
            return None, metadata
        parsed = safe_json_loads(raw_text)
        sanitized = _sanitize_verifier_summary_payload(parsed)
        if not sanitized:
            metadata["error_code"] = "OPENAI_INVALID_RESPONSE"
            return None, metadata
        return sanitized, metadata
    except asyncio.TimeoutError:
        metadata["error_code"] = "OPENAI_TIMEOUT"
        return None, metadata
    except OpenAIError as exc:
        metadata["error_code"] = _classify_openai_summary_error(exc)
        return None, metadata
    except Exception as exc:
        metadata["error_code"] = _classify_openai_summary_error(exc)
        return None, metadata
    finally:
        metadata["latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        logger.info(
            "verifier_summary_ai_attempt",
            extra={
                "screening_id": screening.get("id"),
                "run_id": run_id,
                "model": metadata.get("model"),
                "latency_ms": metadata.get("latency_ms"),
                "error_code": metadata.get("error_code"),
                "used_fallback": metadata.get("used_fallback"),
            },
        )


async def _resolve_screening_verifier_summary(
    *,
    screening: Dict[str, Any] | None,
    why_panel: Dict[str, Any] | None,
) -> Dict[str, Any]:
    if not isinstance(screening, dict) or not screening:
        return _empty_verifier_summary()

    fallback_source = "disabled" if not VERIFIER_SUMMARY_AI_ENABLED else "fallback_template"
    fallback_summary = _build_verifier_summary_fallback(
        why_panel=why_panel,
        source=fallback_source,
    )
    generated_summary, metadata = await _generate_screening_verifier_summary(
        screening=screening,
        why_panel=why_panel if isinstance(why_panel, dict) else {},
    )
    if generated_summary:
        return {
            "available": True,
            "summary": str(generated_summary.get("summary") or ""),
            "key_findings": list(generated_summary.get("key_findings") or []),
            "escalation_reason": str(generated_summary.get("escalation_reason") or ""),
            "recommended_operator_focus": str(generated_summary.get("recommended_operator_focus") or ""),
            "claim_refs": list(generated_summary.get("claim_refs") or []),
            "source": "gpt-5.4",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "model_metadata": {
                "model": str(metadata.get("model") or ""),
                "latency_ms": float(metadata.get("latency_ms") or 0.0),
                "error_code": str(metadata.get("error_code") or ""),
                "run_id": str(metadata.get("run_id") or ""),
            },
            "used_fallback": False,
        }

    fallback_summary["model_metadata"] = {
        "model": str(metadata.get("model") or ""),
        "latency_ms": float(metadata.get("latency_ms") or 0.0),
        "error_code": str(metadata.get("error_code") or ""),
        "run_id": str(metadata.get("run_id") or ""),
    }
    fallback_summary["source"] = (
        "disabled" if metadata.get("error_code") == "VERIFIER_SUMMARY_AI_DISABLED" else "fallback_template"
    )
    return fallback_summary


def _clamp_float(value: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    if value < minimum:
        return minimum
    if value > maximum:
        return maximum
    return value


def _normalize_false_negative_target_scope(raw_scope: str) -> str:
    cleaned = str(raw_scope or "").strip().upper()
    if cleaned not in FALSE_NEGATIVE_FEEDBACK_ALLOWED_SCOPES:
        allowed = ", ".join(sorted(FALSE_NEGATIVE_FEEDBACK_ALLOWED_SCOPES))
        _http_error(400, "FALSE_NEGATIVE_SCOPE_INVALID", f"target_scope must be one of: {allowed}")
    return cleaned


def _normalize_false_negative_skill(raw_value: str, *, field_name: str) -> str:
    cleaned = str(raw_value or "").strip()
    if not cleaned:
        _http_error(400, "FALSE_NEGATIVE_SKILL_INVALID", f"{field_name} is required")
    canonical = normalize_skill(cleaned)
    if not canonical:
        _http_error(400, "FALSE_NEGATIVE_SKILL_INVALID", f"{field_name} is invalid")
    if len(canonical) > 80:
        _http_error(400, "FALSE_NEGATIVE_SKILL_INVALID", f"{field_name} exceeds 80 characters after normalization")
    return canonical


def _normalize_false_negative_note(raw_note: str) -> str:
    normalized = str(raw_note or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        _http_error(400, "FALSE_NEGATIVE_NOTE_REQUIRED", "evidence_note is required")
    if len(normalized) > FALSE_NEGATIVE_FEEDBACK_MAX_NOTE_CHARS:
        _http_error(
            400,
            "FALSE_NEGATIVE_NOTE_TOO_LONG",
            f"evidence_note must be <= {FALSE_NEGATIVE_FEEDBACK_MAX_NOTE_CHARS} characters",
        )
    return normalized


def _normalize_requirement_label_skill(raw_skill: str) -> str:
    cleaned = normalize_skill(str(raw_skill or "").strip())
    if not cleaned:
        _http_error(400, "REQUIREMENT_LABEL_SKILL_INVALID", "requirement_skill is invalid")
    if len(cleaned) > REQUIREMENT_LABEL_MAX_SKILL_CHARS:
        _http_error(
            400,
            "REQUIREMENT_LABEL_SKILL_INVALID",
            f"requirement_skill must be <= {REQUIREMENT_LABEL_MAX_SKILL_CHARS} characters after normalization",
        )
    return cleaned


def _normalize_requirement_label(raw_label: str) -> str:
    cleaned = str(raw_label or "").strip().upper()
    if cleaned not in REQUIREMENT_LABEL_ALLOWED:
        allowed = ", ".join(sorted(REQUIREMENT_LABEL_ALLOWED))
        _http_error(400, "REQUIREMENT_LABEL_INVALID", f"label must be one of: {allowed}")
    return cleaned


def _normalize_requirement_label_note(raw_note: str) -> str:
    cleaned = str(raw_note or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > REQUIREMENT_LABEL_MAX_NOTE_CHARS:
        _http_error(
            400,
            "REQUIREMENT_LABEL_NOTE_TOO_LONG",
            f"note must be <= {REQUIREMENT_LABEL_MAX_NOTE_CHARS} characters",
        )
    return cleaned


def _scope_current_transferable_credit(scope: str) -> float:
    if scope == "MATCHING":
        return float(MATCHING_TRANSFERABLE_CREDIT)
    if scope == "AUTO_REVIEW":
        return float(AUTO_REVIEW_TRANSFERABLE_CREDIT)
    if scope == "BOTH":
        return max(float(MATCHING_TRANSFERABLE_CREDIT), float(AUTO_REVIEW_TRANSFERABLE_CREDIT))
    _http_error(400, "FALSE_NEGATIVE_SCOPE_INVALID", "target_scope is invalid")


def _normalize_false_negative_credit(raw_credit: float, *, scope: str) -> float:
    credit = _clamp_float(float(raw_credit))
    min_credit = _scope_current_transferable_credit(scope)
    # This loop is dedicated to false negatives; it must not propose lower transferability credit.
    if credit + 1e-9 < min_credit:
        _http_error(
            400,
            "FALSE_NEGATIVE_CREDIT_TOO_LOW",
            f"recommended_credit must be >= current {scope.lower()} transferable credit ({min_credit:.2f})",
        )
    return round(credit, 6)


def _resolved_false_negative_outcome_action(
    *,
    review: Dict[str, Any],
    review_id: int,
    payload_outcome: str | None,
) -> str:
    final_decision = get_final_decision_by_review_id(review_id)
    if final_decision:
        final_action = str(final_decision.get("final_action") or "").strip().upper()
        if final_action in FALSE_NEGATIVE_FEEDBACK_ALLOWED_OUTCOMES:
            return final_action

    reviewer_action = str(review.get("reviewer_action") or "").strip().upper()
    if reviewer_action in FALSE_NEGATIVE_FEEDBACK_ALLOWED_OUTCOMES:
        return reviewer_action

    payload_action = str(payload_outcome or "").strip().upper()
    if payload_action in FALSE_NEGATIVE_FEEDBACK_ALLOWED_OUTCOMES:
        return payload_action

    _http_error(
        409,
        "FALSE_NEGATIVE_OUTCOME_REQUIRED",
        "Submit outcome_action=ACCEPT|ESCALATE or finalize the review before recording feedback.",
    )


def _trimmed_mean(values: list[float], trim_ratio: float) -> float:
    if not values:
        return 0.0
    sorted_values = sorted(float(value) for value in values)
    if len(sorted_values) < 3 or trim_ratio <= 0:
        return sum(sorted_values) / float(len(sorted_values))
    trim_count = int(len(sorted_values) * trim_ratio)
    max_trim = max(0, (len(sorted_values) - 1) // 2)
    trim_count = min(trim_count, max_trim)
    if trim_count <= 0:
        return sum(sorted_values) / float(len(sorted_values))
    trimmed = sorted_values[trim_count: len(sorted_values) - trim_count]
    if not trimmed:
        trimmed = sorted_values
    return sum(trimmed) / float(len(trimmed))


def _false_negative_scope_values(rows: list[Dict[str, Any]], scope: str) -> list[float]:
    values: list[float] = []
    for row in rows:
        target_scope = str(row.get("target_scope") or "").upper()
        if target_scope not in {scope, "BOTH"}:
            continue
        if str(row.get("outcome_action") or "").upper() not in FALSE_NEGATIVE_FEEDBACK_ALLOWED_OUTCOMES:
            continue
        raw_credit = row.get("recommended_credit")
        if isinstance(raw_credit, (int, float)):
            values.append(_clamp_float(float(raw_credit)))
    return values


def _false_negative_scope_summary(
    *,
    rows: list[Dict[str, Any]],
    scope: str,
) -> Dict[str, Any]:
    scope_values = _false_negative_scope_values(rows, scope)
    sample_size = len(scope_values)
    current_credit = (
        float(MATCHING_TRANSFERABLE_CREDIT)
        if scope == "MATCHING"
        else float(AUTO_REVIEW_TRANSFERABLE_CREDIT)
    )
    if sample_size < FALSE_NEGATIVE_REVIEW_MIN_SAMPLES:
        return {
            "scope": scope,
            "sample_size": sample_size,
            "min_samples_required": FALSE_NEGATIVE_REVIEW_MIN_SAMPLES,
            "ready": False,
            "current_credit": round(current_credit, 6),
            "proposed_credit": round(current_credit, 6),
            "delta": 0.0,
            "trimmed_mean_credit": round(_trimmed_mean(scope_values, FALSE_NEGATIVE_REVIEW_TRIM_RATIO), 6)
            if scope_values
            else round(current_credit, 6),
            "confidence": round(min(1.0, sample_size / float(max(1, FALSE_NEGATIVE_REVIEW_MIN_SAMPLES))), 6),
            "reason": "Insufficient reviewed false-negative samples to propose a safe change.",
        }

    trimmed_mean_credit = _trimmed_mean(scope_values, FALSE_NEGATIVE_REVIEW_TRIM_RATIO)
    bounded_credit = _clamp_float(
        trimmed_mean_credit,
        minimum=FALSE_NEGATIVE_REVIEW_LOWER_BOUND,
        maximum=FALSE_NEGATIVE_REVIEW_UPPER_BOUND,
    )
    bounded_delta = max(0.0, min(FALSE_NEGATIVE_REVIEW_MAX_STEP, bounded_credit - current_credit))
    proposed_credit = _clamp_float(
        current_credit + bounded_delta,
        minimum=FALSE_NEGATIVE_REVIEW_LOWER_BOUND,
        maximum=FALSE_NEGATIVE_REVIEW_UPPER_BOUND,
    )
    confidence = min(
        1.0,
        (
            (sample_size / float(max(1, FALSE_NEGATIVE_REVIEW_MIN_SAMPLES * 2))) * 0.7
            + (
                len(
                    {
                        str(row.get("transfer_group") or "")
                        for row in rows
                        if str(row.get("target_scope") or "").upper() in {scope, "BOTH"}
                    }
                )
                / float(max(1, len(transferable_groups())))
            )
            * 0.3
        ),
    )
    reason = "Bounded update from reviewed false-negative evidence."
    if abs(proposed_credit - current_credit) < 1e-9:
        reason = "Existing transferable credit already aligns with bounded feedback aggregate."
    return {
        "scope": scope,
        "sample_size": sample_size,
        "min_samples_required": FALSE_NEGATIVE_REVIEW_MIN_SAMPLES,
        "ready": True,
        "current_credit": round(current_credit, 6),
        "proposed_credit": round(proposed_credit, 6),
        "delta": round(proposed_credit - current_credit, 6),
        "trimmed_mean_credit": round(trimmed_mean_credit, 6),
        "confidence": round(confidence, 6),
        "reason": reason,
    }


def _false_negative_tuning_summary(*, lookback_limit: int = FALSE_NEGATIVE_FEEDBACK_TUNING_LOOKBACK) -> Dict[str, Any]:
    rows = list_false_negative_feedback(limit=max(10, int(lookback_limit)))
    groups = Counter(str(row.get("transfer_group") or "") for row in rows if row.get("transfer_group"))
    by_group = [
        {"group": group, "count": int(total)}
        for group, total in sorted(groups.items(), key=lambda item: (-item[1], item[0]))
    ]

    matching = _false_negative_scope_summary(rows=rows, scope="MATCHING")
    auto_review = _false_negative_scope_summary(rows=rows, scope="AUTO_REVIEW")
    return {
        "lookback_limit": max(10, int(lookback_limit)),
        "total_feedback": len(rows),
        "safeguards": {
            "min_samples_required": FALSE_NEGATIVE_REVIEW_MIN_SAMPLES,
            "trim_ratio": FALSE_NEGATIVE_REVIEW_TRIM_RATIO,
            "max_step": FALSE_NEGATIVE_REVIEW_MAX_STEP,
            "lower_bound": FALSE_NEGATIVE_REVIEW_LOWER_BOUND,
            "upper_bound": FALSE_NEGATIVE_REVIEW_UPPER_BOUND,
        },
        "scopes": {
            "matching": matching,
            "auto_review": auto_review,
        },
        "recommendation_ready": bool(matching.get("ready") or auto_review.get("ready")),
        "env_patch": {
            "MATCHING_TRANSFERABLE_CREDIT": matching["proposed_credit"],
            "AUTO_REVIEW_TRANSFERABLE_CREDIT": auto_review["proposed_credit"],
        },
        "group_coverage": by_group,
        "recent_feedback": rows[:10],
    }


def _record_false_negative_feedback(
    *,
    review_id: int,
    payload: AdminFalseNegativeFeedbackRequest,
    actor_user_id: int,
) -> Dict[str, Any]:
    review = get_review(int(review_id))
    if not review:
        _http_error(404, "REVIEW_NOT_FOUND", "Review case not found")

    ai_action = str(review.get("ai_action") or "").strip().upper()
    if ai_action == "ACCEPT":
        _http_error(409, "FALSE_NEGATIVE_AI_ACTION_INVALID", "False-negative feedback requires a non-ACCEPT model action.")

    normalized_scope = _normalize_false_negative_target_scope(payload.target_scope)
    requirement_skill = _normalize_false_negative_skill(payload.requirement_skill, field_name="requirement_skill")
    candidate_skill = _normalize_false_negative_skill(payload.candidate_skill, field_name="candidate_skill")
    transfer_group = transferable_pair_group(requirement_skill, candidate_skill)
    if not transfer_group:
        _http_error(
            400,
            "FALSE_NEGATIVE_TRANSFER_PAIR_INVALID",
            "requirement_skill and candidate_skill must be different transferable skills in the same group.",
        )

    resolved_outcome = _resolved_false_negative_outcome_action(
        review=review,
        review_id=int(review_id),
        payload_outcome=payload.outcome_action,
    )
    normalized_note = _normalize_false_negative_note(payload.evidence_note)
    normalized_credit = _normalize_false_negative_credit(payload.recommended_credit, scope=normalized_scope)

    return create_false_negative_feedback(
        review_id=int(review_id),
        screening_id=int(review["screening_id"]),
        job_id=int(review["job_id"]),
        candidate_id=str(review["candidate_id"]),
        ai_action=ai_action or "UNKNOWN",
        outcome_action=resolved_outcome,
        requirement_skill=requirement_skill,
        candidate_skill=candidate_skill,
        transfer_group=transfer_group,
        target_scope=normalized_scope,
        recommended_credit=normalized_credit,
        evidence_note=normalized_note,
        actor_user_id=int(actor_user_id),
    )


def _record_requirement_label(
    *,
    review_id: int,
    payload: AdminRequirementLabelRequest,
    actor_user_id: int,
) -> Dict[str, Any]:
    review = get_review(int(review_id))
    if not review:
        _http_error(404, "REVIEW_NOT_FOUND", "Review case not found")
    requirement_skill = _normalize_requirement_label_skill(payload.requirement_skill)
    label = _normalize_requirement_label(payload.label)
    note = _normalize_requirement_label_note(payload.note)
    entry = upsert_review_requirement_label(
        review_id=int(review_id),
        requirement_skill=requirement_skill,
        label=label,
        note=note,
        actor_user_id=int(actor_user_id),
    )
    append_audit_chain_event(
        # Upserts reuse row IDs, so event IDs include a nonce to preserve chain appendability.
        event_id=f"requirement-label-{review_id}-{entry['id']}-{uuid.uuid4().hex[:10]}",
        event_type="REVIEW_REQUIREMENT_LABEL_SET",
        payload={
            "review_id": int(review_id),
            "label_id": int(entry["id"]),
            "requirement_skill": requirement_skill,
            "label": label,
            "actor_user_id": int(actor_user_id),
        },
    )
    return entry


def _normalize_top_candidates_limit(raw_limit: int | None) -> int:
    if raw_limit is None:
        return TOP_CANDIDATES_DEFAULT_LIMIT
    limit = int(raw_limit)
    if limit not in TOP_CANDIDATES_ALLOWED_LIMITS:
        allowed = ", ".join(str(item) for item in sorted(TOP_CANDIDATES_ALLOWED_LIMITS))
        _http_error(400, "TOP_CANDIDATES_LIMIT_INVALID", f"limit must be one of: {allowed}")
    return limit


def _extract_screening_result_payload(result_payload: Dict[str, Any] | None) -> Dict[str, Any]:
    if not isinstance(result_payload, dict):
        return {}
    nested = result_payload.get("screening_result")
    if isinstance(nested, dict):
        return nested
    return result_payload


def _build_deliberation_release_summary() -> Dict[str, Any]:
    window_start = (datetime.now(timezone.utc) - timedelta(days=DELIBERATION_ROLLOUT_WINDOW_DAYS)).isoformat()
    rows = list_screening_results_since(since_created_at=window_start)

    shadow_sample_count = 0
    critical_mismatch_count = 0
    fairness_regression_count = 0
    v2_total = 0
    v2_fail_count = 0

    for row in rows:
        screening_result = _extract_screening_result_payload(row.get("result"))
        if not isinstance(screening_result, dict) or not screening_result:
            continue
        trace = screening_result.get("reasoning_trace")
        if not isinstance(trace, dict):
            continue
        trust_payload = trace.get("recommendation_trust")
        if not isinstance(trust_payload, dict):
            continue

        primary_engine = str(trust_payload.get("primary_engine") or "").strip().lower()
        if primary_engine == "v2":
            v2_total += 1
            if not bool(trust_payload.get("trusted")):
                v2_fail_count += 1

        shadow_payload = trust_payload.get("shadow_comparison")
        if not isinstance(shadow_payload, dict) or not shadow_payload.get("enabled"):
            continue

        primary_action = str(shadow_payload.get("primary_action") or "").strip().upper()
        shadow_action = str(shadow_payload.get("shadow_action") or "").strip().upper()
        if primary_action and shadow_action:
            shadow_sample_count += 1

        if bool(shadow_payload.get("critical_mismatch")):
            critical_mismatch_count += 1
            fairness_flags, _, _, _ = _extract_fairness_factors(screening_result)
            if fairness_flags:
                fairness_regression_count += 1

    critical_mismatch_rate = (
        critical_mismatch_count / float(shadow_sample_count)
        if shadow_sample_count > 0
        else 0.0
    )
    fairness_regression_rate = (
        fairness_regression_count / float(shadow_sample_count)
        if shadow_sample_count > 0
        else 0.0
    )
    v2_failure_rate = v2_fail_count / float(v2_total) if v2_total > 0 else 0.0

    sample_gate_passed = shadow_sample_count >= DELIBERATION_CUTOVER_MIN_SAMPLES
    mismatch_gate_passed = critical_mismatch_rate <= DELIBERATION_CUTOVER_MAX_CRITICAL_MISMATCH_RATE
    fairness_gate_passed = (
        fairness_regression_count == 0
        if DELIBERATION_CUTOVER_REQUIRE_NO_FAIRNESS_REGRESSION
        else True
    )
    v2_failure_gate_passed = v2_failure_rate <= DELIBERATION_V2_FAILURE_ALERT_RATE

    alert_events = list_audit_chain_events(
        since_created_at=window_start,
        event_types=[
            "DELIBERATION_STREAM_LAG",
            "TIMELINE_WRITE_RETRIED",
            "DELIBERATION_V2_TRUST_FAILURE",
            "DELIBERATION_SHADOW_CRITICAL_MISMATCH",
        ],
        limit=2000,
    )
    alert_counts = {
        "stream_lag": 0,
        "timeline_write_retry": 0,
        "v2_trust_failure": 0,
        "shadow_critical_mismatch": 0,
    }
    max_stream_lag_seconds = 0.0
    for event in alert_events:
        event_type = str(event.get("event_type") or "").strip().upper()
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if event_type == "DELIBERATION_STREAM_LAG":
            alert_counts["stream_lag"] += 1
            lag_value = payload.get("lag_seconds")
            if isinstance(lag_value, (int, float)):
                max_stream_lag_seconds = max(max_stream_lag_seconds, float(lag_value))
        elif event_type == "TIMELINE_WRITE_RETRIED":
            alert_counts["timeline_write_retry"] += 1
        elif event_type == "DELIBERATION_V2_TRUST_FAILURE":
            alert_counts["v2_trust_failure"] += 1
        elif event_type == "DELIBERATION_SHADOW_CRITICAL_MISMATCH":
            alert_counts["shadow_critical_mismatch"] += 1

    ready_for_cutover = bool(
        sample_gate_passed
        and mismatch_gate_passed
        and fairness_gate_passed
        and v2_failure_gate_passed
    )
    status = "READY" if ready_for_cutover else "HOLD"

    release_guardrails = {
        "sample_gate": {
            "passed": sample_gate_passed,
            "actual": int(shadow_sample_count),
            "required": int(DELIBERATION_CUTOVER_MIN_SAMPLES),
        },
        "mismatch_gate": {
            "passed": mismatch_gate_passed,
            "actual": float(critical_mismatch_rate),
            "required_max": float(DELIBERATION_CUTOVER_MAX_CRITICAL_MISMATCH_RATE),
        },
        "fairness_gate": {
            "passed": fairness_gate_passed,
            "actual": int(fairness_regression_count),
            "required_zero": bool(DELIBERATION_CUTOVER_REQUIRE_NO_FAIRNESS_REGRESSION),
        },
        "v2_failure_gate": {
            "passed": v2_failure_gate_passed,
            "actual": float(v2_failure_rate),
            "required_max": float(DELIBERATION_V2_FAILURE_ALERT_RATE),
        },
    }

    return {
        "status": status,
        "window_days": DELIBERATION_ROLLOUT_WINDOW_DAYS,
        "sample_count": int(shadow_sample_count),
        "critical_mismatch_count": int(critical_mismatch_count),
        "critical_mismatch_rate": float(critical_mismatch_rate),
        "fairness_regression_count": int(fairness_regression_count),
        "fairness_regression_rate": float(fairness_regression_rate),
        "v2_total": int(v2_total),
        "v2_fail_count": int(v2_fail_count),
        "v2_failure_rate": float(v2_failure_rate),
        "release_guardrails": release_guardrails,
        "cutover_gates": release_guardrails,
        "alerts": {
            "counts": alert_counts,
            "max_stream_lag_seconds": float(max_stream_lag_seconds),
            "stream_lag_threshold_seconds": float(DELIBERATION_STREAM_LAG_ALERT_SECS),
            "timeline_write_retry_threshold": int(TIMELINE_WRITE_RETRY_ALERT_THRESHOLD),
            "v2_failure_rate_threshold": float(DELIBERATION_V2_FAILURE_ALERT_RATE),
        },
    }


def _build_deliberation_rollout_summary() -> Dict[str, Any]:
    return _build_deliberation_release_summary()


def _normalize_match_score(raw_score: Any) -> float:
    if not isinstance(raw_score, (int, float)):
        return 0.0
    score_value = float(raw_score)
    if score_value > 1.0:
        score_value = score_value / 100.0
    return _clamp_float(score_value)


def _extract_raw_fairness_audit(screening_result: Dict[str, Any]) -> Dict[str, Any]:
    trace = screening_result.get("reasoning_trace", {})
    fairness_block = {}
    if isinstance(trace, dict):
        fairness_review = trace.get("fairness_review")
        if isinstance(fairness_review, dict):
            fairness_audit = fairness_review.get("fairness_audit")
            if isinstance(fairness_audit, dict):
                fairness_block = fairness_audit
    return fairness_block if isinstance(fairness_block, dict) else {}


def _extract_fairness_factors(screening_result: Dict[str, Any]) -> tuple[list[str], bool, float, str]:
    decision = _merge_decision_context({}, screening_result)
    fairness_block = _extract_raw_fairness_audit(screening_result)

    raw_flags = fairness_block.get("flags", []) if isinstance(fairness_block, dict) else []
    flags: list[str] = []
    if isinstance(raw_flags, list):
        for item in raw_flags:
            cleaned = str(item).strip()
            if cleaned:
                flags.append(cleaned[:160])

    fairness_routing_reason = str(decision.get("fairness_routing_reason") or "").strip().upper()
    if not fairness_routing_reason:
        reason_code = str(decision.get("reason_code") or "").strip().upper()
        if reason_code.startswith("FAIRNESS"):
            fairness_routing_reason = reason_code
        elif bool(decision.get("fairness_hard_gate_applied")):
            fairness_routing_reason = "FAIRNESS_HARD_GATE"
        elif flags or bool(fairness_block.get("bias_detected")):
            fairness_routing_reason = "FAIRNESS_REVIEW_REQUIRED"
        else:
            fairness_routing_reason = "FAIRNESS_CLEAR"

    canonical_findings = _string_list(decision.get("fairness_findings"))
    if canonical_findings:
        flags = canonical_findings
    elif fairness_routing_reason == "FAIRNESS_CLEAR":
        flags = []

    bias_detected = bool(fairness_block.get("bias_detected")) if isinstance(fairness_block, dict) else False
    if fairness_routing_reason and fairness_routing_reason != "FAIRNESS_CLEAR":
        bias_detected = True

    fairness_risk_raw = decision.get("fairness_risk_score")
    if isinstance(fairness_risk_raw, (int, float)):
        fairness_risk = float(fairness_risk_raw)
        if fairness_risk > 1.0:
            fairness_risk = fairness_risk / 100.0
        fairness_risk = _clamp_float(fairness_risk)
    else:
        fairness_risk = min(1.0, len(flags) / float(TOP_CANDIDATES_FAIRNESS_FLAG_CAP))
        if bias_detected:
            fairness_risk = 1.0
    return flags, bias_detected, fairness_risk, fairness_routing_reason


def _extract_confidence(screening_result: Dict[str, Any]) -> float:
    decision = _merge_decision_context({}, screening_result)
    confidence = _resolve_decision_confidence_ratio(decision, screening_result=screening_result)
    if isinstance(confidence, (int, float)):
        return _clamp_float(confidence)

    action = str(screening_result.get("action") or "").strip().upper()
    should_escalate = bool(screening_result.get("should_escalate")) or action == "ESCALATE"

    # Conservative default when model confidence is unavailable.
    return 0.55 if should_escalate else 0.75


def _top_candidates_config_fingerprint() -> str:
    payload = {
        "algorithm_version": TOP_CANDIDATES_ALGORITHM_VERSION,
        "fairness_source": "canonical_decision_v2",
        "weights": {
            "match_score": TOP_CANDIDATES_SCORE_WEIGHT_NORM,
            "fairness": TOP_CANDIDATES_FAIRNESS_WEIGHT_NORM,
            "confidence": TOP_CANDIDATES_CONFIDENCE_WEIGHT_NORM,
        },
        "fairness_flag_cap": TOP_CANDIDATES_FAIRNESS_FLAG_CAP,
        "allowed_limits": sorted(TOP_CANDIDATES_ALLOWED_LIMITS),
    }
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _build_top_candidates_input_hash(
    *,
    job_id: int,
    limit: int,
    candidate_rank_inputs: list[Dict[str, Any]],
) -> str:
    canonical_items = sorted(
        candidate_rank_inputs,
        key=lambda item: (str(item["candidate_id"]), -int(item["screening_id"])),
    )
    payload = {
        "job_id": int(job_id),
        "limit": int(limit),
        "algorithm_version": TOP_CANDIDATES_ALGORITHM_VERSION,
        "fairness_source": "canonical_decision_v2",
        "weights": {
            "match_score": TOP_CANDIDATES_SCORE_WEIGHT_NORM,
            "fairness": TOP_CANDIDATES_FAIRNESS_WEIGHT_NORM,
            "confidence": TOP_CANDIDATES_CONFIDENCE_WEIGHT_NORM,
        },
        "fairness_flag_cap": TOP_CANDIDATES_FAIRNESS_FLAG_CAP,
        "items": canonical_items,
    }
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _build_top_candidates_result(
    *,
    job: Dict[str, Any],
    limit: int,
    screenings: list[Dict[str, Any]],
) -> tuple[dict[str, Any], str, int]:
    latest_by_candidate: dict[str, Dict[str, Any]] = {}
    for screening in screenings:
        candidate_id = str(screening.get("candidate_id") or "").strip()
        if not candidate_id or candidate_id in latest_by_candidate:
            continue
        latest_by_candidate[candidate_id] = screening
    candidate_display_map = _candidate_display_names(list(latest_by_candidate.keys()))

    ranked_items: list[Dict[str, Any]] = []
    rank_inputs: list[Dict[str, Any]] = []
    for candidate_id, screening in latest_by_candidate.items():
        screening_result = _extract_screening_result_payload(screening.get("result"))
        if not screening_result:
            continue

        decision = _merge_decision_context({}, screening_result)
        match_score = _normalize_match_score(screening_result.get("score"))
        confidence = _extract_confidence(screening_result)
        confidence_pct = _resolve_decision_confidence_pct(decision, screening_result=screening_result)
        if confidence_pct is None:
            confidence_pct = round(confidence * 100.0, 3)
        fairness_flags, bias_detected, fairness_risk, fairness_routing_reason = _extract_fairness_factors(
            screening_result
        )
        fairness_risk_pct = round(fairness_risk * 100.0, 3)
        ai_action = str(screening_result.get("action") or "").strip().upper() or "UNKNOWN"
        should_escalate = bool(screening_result.get("should_escalate")) or ai_action == "ESCALATE"
        presentation = _build_operator_presentation(
            decision,
            needs_human_review=should_escalate,
            fairness_flags=fairness_flags,
            context="top_candidates",
        )

        composite_score = (
            (TOP_CANDIDATES_SCORE_WEIGHT_NORM * match_score)
            + (TOP_CANDIDATES_FAIRNESS_WEIGHT_NORM * (1.0 - fairness_risk))
            + (TOP_CANDIDATES_CONFIDENCE_WEIGHT_NORM * confidence)
        )
        composite_score = round(_clamp_float(composite_score), 6)

        rank_inputs.append(
            {
                "candidate_id": candidate_id,
                "screening_id": int(screening["id"]),
                "match_score": match_score,
                "fairness_risk": fairness_risk,
                "fairness_risk_pct": fairness_risk_pct,
                "confidence": confidence,
                "confidence_pct": round(confidence_pct, 3),
                "ai_action": ai_action,
                "should_escalate": should_escalate,
                "fairness_flags": fairness_flags,
                "fairness_routing_reason": fairness_routing_reason,
                "bias_detected": bias_detected,
            }
        )

        ranked_items.append(
            {
                "candidate_id": candidate_id,
                "candidate_display": candidate_display_map.get(candidate_id, candidate_id),
                "screening_id": int(screening["id"]),
                "screening_created_at": screening.get("created_at"),
                "screening_finished_at": screening.get("finished_at"),
                "composite_score": composite_score,
                "composite_score_percent": round(composite_score * 100.0, 3),
                "presentation": presentation,
                "factors": {
                    "match_score": round(match_score, 6),
                    "match_score_percent": round(match_score * 100.0, 3),
                    "fairness_risk": round(fairness_risk, 6),
                    "fairness_risk_pct": fairness_risk_pct,
                    "fairness_flags_count": len(fairness_flags),
                    "fairness_flags": fairness_flags,
                    "fairness_badge": _fairness_badge(fairness_flags),
                    "fairness_routing_reason": fairness_routing_reason,
                    "bias_detected": bias_detected,
                    "confidence": round(confidence, 6),
                    "confidence_pct": round(confidence_pct, 3),
                    "ai_action": ai_action,
                    "should_escalate": should_escalate,
                },
            }
        )

    ranked_items.sort(
        key=lambda item: (
            -float(item["composite_score"]),
            -float(item["factors"]["match_score"]),
            float(item["factors"]["fairness_risk"]),
            -float(item["factors"]["confidence"]),
            str(item["candidate_id"]),
            -int(item["screening_id"]),
        )
    )
    top_items = ranked_items[:limit]
    for idx, item in enumerate(top_items, start=1):
        item["rank"] = idx

    grouped_items: dict[str, list[Dict[str, Any]]] = {
        "ready_to_advance": [],
        "needs_review": [],
        "do_not_advance": [],
        "pending": [],
    }
    for item in top_items:
        group_key = str(item.get("presentation", {}).get("outcome_group_key") or "pending")
        grouped_items.setdefault(group_key, []).append(item)
    groups = [
        {
            "key": "ready_to_advance",
            "label": "Ready to advance",
            "description": "Candidates who cleared the automation policy and can move forward.",
            "count": len(grouped_items.get("ready_to_advance", [])),
            "items": grouped_items.get("ready_to_advance", []),
        },
        {
            "key": "needs_review",
            "label": "Needs human review",
            "description": "Candidates with strong or ambiguous signals that still require a reviewer.",
            "count": len(grouped_items.get("needs_review", [])),
            "items": grouped_items.get("needs_review", []),
        },
        {
            "key": "do_not_advance",
            "label": "Do not advance",
            "description": "Candidates who do not currently meet the job requirements.",
            "count": len(grouped_items.get("do_not_advance", [])),
            "items": grouped_items.get("do_not_advance", []),
        },
        {
            "key": "pending",
            "label": "Pending",
            "description": "Candidates whose screening is still in progress or incomplete.",
            "count": len(grouped_items.get("pending", [])),
            "items": grouped_items.get("pending", []),
        },
    ]

    response = {
        "job_id": int(job["id"]),
        "job_title": str(job.get("title") or ""),
        "limit": int(limit),
        "algorithm_version": TOP_CANDIDATES_ALGORITHM_VERSION,
        "weights": {
            "match_score": TOP_CANDIDATES_SCORE_WEIGHT_NORM,
            "fairness": TOP_CANDIDATES_FAIRNESS_WEIGHT_NORM,
            "confidence": TOP_CANDIDATES_CONFIDENCE_WEIGHT_NORM,
        },
        "total_candidates_considered": len(ranked_items),
        "groups": groups,
        "items": top_items,
    }
    input_hash = _build_top_candidates_input_hash(
        job_id=int(job["id"]),
        limit=limit,
        candidate_rank_inputs=rank_inputs,
    )
    return response, input_hash, len(ranked_items)


def _rank_top_candidates_for_job(
    *,
    job_id: int,
    limit: int,
    actor_user_id: int | None,
) -> Dict[str, Any]:
    if int(job_id) < 1:
        _http_error(400, "JOB_ID_INVALID", "job_id must be >= 1")
    job = get_job(job_id, include_archived=True)
    if not job:
        _http_error(404, "JOB_NOT_FOUND", "Job not found")
    normalized_limit = _normalize_top_candidates_limit(limit)
    config_fingerprint = _top_candidates_config_fingerprint()

    watermark_state = get_rankable_screenings_watermark(job_id)
    watermark = str(watermark_state.get("watermark") or "")
    if watermark:
        cached_by_watermark = get_ranking_snapshot_by_watermark(
            job_id=job_id,
            limit_value=normalized_limit,
            algorithm_version=TOP_CANDIDATES_ALGORITHM_VERSION,
            config_fingerprint=config_fingerprint,
            watermark=watermark,
        )
        if cached_by_watermark and isinstance(cached_by_watermark.get("result"), dict):
            payload = dict(cached_by_watermark["result"])
            payload["snapshot"] = {
                "id": int(cached_by_watermark["id"]),
                "cache_hit": True,
                "watermark_hit": True,
                "input_hash": cached_by_watermark.get("input_hash"),
                "config_fingerprint": config_fingerprint,
                "created_at": cached_by_watermark["created_at"],
                "created_by_user_id": cached_by_watermark.get("created_by_user_id"),
            }
            logger.info(
                "top_candidates_ranked",
                extra={
                    "job_id": int(job_id),
                    "limit": normalized_limit,
                    "candidate_count": int(payload.get("total_candidates_considered") or 0),
                    "cache_mode": "watermark_hit",
                    "snapshot_id": int(cached_by_watermark["id"]),
                    "config_fingerprint": config_fingerprint,
                },
            )
            return payload

    screenings = list_rankable_screenings_for_job(job_id)
    ranking_result, input_hash, candidate_count = _build_top_candidates_result(
        job=job,
        limit=normalized_limit,
        screenings=screenings,
    )

    snapshot = get_ranking_snapshot(
        job_id=job_id,
        limit_value=normalized_limit,
        algorithm_version=TOP_CANDIDATES_ALGORITHM_VERSION,
        config_fingerprint=config_fingerprint,
        input_hash=input_hash,
    )
    cache_hit = snapshot is not None
    if not snapshot:
        snapshot = create_ranking_snapshot(
            job_id=job_id,
            limit_value=normalized_limit,
            algorithm_version=TOP_CANDIDATES_ALGORITHM_VERSION,
            config_fingerprint=config_fingerprint,
            watermark=watermark,
            input_hash=input_hash,
            candidate_count=candidate_count,
            result=ranking_result,
            created_by_user_id=actor_user_id,
        )

    payload = dict(snapshot["result"]) if isinstance(snapshot.get("result"), dict) else dict(ranking_result)
    payload["snapshot"] = {
        "id": int(snapshot["id"]),
        "cache_hit": cache_hit,
        "watermark_hit": False,
        "input_hash": input_hash,
        "config_fingerprint": config_fingerprint,
        "created_at": snapshot["created_at"],
        "created_by_user_id": snapshot.get("created_by_user_id"),
    }
    logger.info(
        "top_candidates_ranked",
        extra={
            "job_id": int(job_id),
            "limit": normalized_limit,
            "candidate_count": candidate_count,
            "cache_mode": "snapshot_hit" if cache_hit else "computed",
            "snapshot_id": int(snapshot["id"]),
            "config_fingerprint": config_fingerprint,
        },
    )
    return payload


def _resolve_ui_state(
    *,
    job_page: str | int | None = 1,
    job_page_size: str | int | None = 10,
    candidate_page: str | int | None = 1,
    candidate_page_size: str | int | None = 10,
    screening_page: str | int | None = 1,
    screening_page_size: str | int | None = 10,
    review_page: str | int | None = 1,
    review_page_size: str | int | None = 10,
    screening_cursor: str | None = "",
    screening_cursor_stack: str | None = "",
    review_cursor: str | None = "",
    review_cursor_stack: str | None = "",
    ui_page_mode: str | None = "dashboard",
) -> dict[str, Any]:
    (
        resolved_screening_cursor,
        resolved_screening_cursor_stack,
        resolved_review_cursor,
        resolved_review_cursor_stack,
        ui_warnings,
    ) = _parse_ui_cursor_context(
        screening_cursor,
        screening_cursor_stack,
        review_cursor,
        review_cursor_stack,
    )
    return {
        "job_page": _safe_int(str(job_page), 1),
        "job_page_size": _safe_int(str(job_page_size), 10),
        "candidate_page": _safe_int(str(candidate_page), 1),
        "candidate_page_size": _safe_int(str(candidate_page_size), 10),
        "screening_page": _safe_int(str(screening_page), 1),
        "screening_page_size": _safe_int(str(screening_page_size), 10),
        "review_page": _safe_int(str(review_page), 1),
        "review_page_size": _safe_int(str(review_page_size), 10),
        "screening_cursor": resolved_screening_cursor,
        "screening_cursor_stack": resolved_screening_cursor_stack,
        "review_cursor": resolved_review_cursor,
        "review_cursor_stack": resolved_review_cursor_stack,
        "ui_page_mode": _normalize_ui_page_mode(ui_page_mode),
        "warnings": ui_warnings,
    }


def _ui_state_redirect_params(
    ui_state: dict[str, Any],
    *,
    message: str | None = None,
    error: str | None = None,
    screening_id: int | None = None,
) -> dict[str, str | int | None]:
    return {
        "job_page": ui_state.get("job_page"),
        "job_page_size": ui_state.get("job_page_size"),
        "candidate_page": ui_state.get("candidate_page"),
        "candidate_page_size": ui_state.get("candidate_page_size"),
        "screening_page": ui_state.get("screening_page"),
        "screening_page_size": ui_state.get("screening_page_size"),
        "review_page": ui_state.get("review_page"),
        "review_page_size": ui_state.get("review_page_size"),
        "screening_cursor": ui_state.get("screening_cursor"),
        "screening_cursor_stack": _encode_cursor_stack(
            list(ui_state.get("screening_cursor_stack") or [])
        ),
        "review_cursor": ui_state.get("review_cursor"),
        "review_cursor_stack": _encode_cursor_stack(list(ui_state.get("review_cursor_stack") or [])),
        "ui_page_mode": "screenings",
        "screening_id": screening_id,
        "message": message,
        "error": error,
    }


def _resolve_jobs_ui_state(
    *,
    job_page: str | int | None = 1,
    job_page_size: str | int | None = 10,
) -> dict[str, int]:
    return {
        "job_page": _safe_int(str(job_page), 1),
        "job_page_size": _safe_int(str(job_page_size), 10),
    }


def _resolve_candidates_ui_state(
    *,
    candidate_page: str | int | None = 1,
    candidate_page_size: str | int | None = 10,
) -> dict[str, int]:
    return {
        "candidate_page": _safe_int(str(candidate_page), 1),
        "candidate_page_size": _safe_int(str(candidate_page_size), 10),
    }


def _render_ui_with_state(
    request: Request,
    ui_state: dict[str, Any],
    *,
    message: str | None = None,
    error: str | None = None,
    screening: Dict[str, Any] | None = None,
    top_candidates_result: dict[str, Any] | None = None,
    top_candidates_form: dict[str, Any] | None = None,
    active_nav: str | None = None,
    ui_focus: str = "",
    ui_page_mode: str | None = None,
    log_id: str | None = None
) -> HTMLResponse:
    resolved_ui_page_mode = _normalize_ui_page_mode(
        ui_page_mode if ui_page_mode is not None else str(ui_state.get("ui_page_mode") or "")
    )
    resolved_active_nav = active_nav or _active_nav_for_ui_page_mode(resolved_ui_page_mode)
    resolved_ui_focus = ui_focus or (resolved_ui_page_mode if resolved_ui_page_mode in {"screenings", "reviews"} else "")
    return _render_ui(
        request,
        message=message,
        error=error,
        screening=screening,
        top_candidates_result=top_candidates_result,
        top_candidates_form=top_candidates_form,
        job_page=int(ui_state["job_page"]),
        job_page_size=int(ui_state["job_page_size"]),
        candidate_page=int(ui_state["candidate_page"]),
        candidate_page_size=int(ui_state["candidate_page_size"]),
        screening_page=int(ui_state["screening_page"]),
        screening_page_size=int(ui_state["screening_page_size"]),
        review_page=int(ui_state["review_page"]),
        review_page_size=int(ui_state["review_page_size"]),
        screening_cursor=ui_state["screening_cursor"],
        screening_cursor_stack=ui_state["screening_cursor_stack"],
        review_cursor=ui_state["review_cursor"],
        review_cursor_stack=ui_state["review_cursor_stack"],
        warnings=list(ui_state.get("warnings") or []),
        active_nav=resolved_active_nav,
        ui_focus=resolved_ui_focus,
        ui_page_mode=resolved_ui_page_mode,
        log_id = log_id
    )


@app.get("/health")
@limiter.exempt
async def health_check():
    return {"status": "healthy", "service": "orchestrator"}


@app.get("/ui/login", response_class=HTMLResponse)
async def ui_login_page(request: Request):
    principal = _principal_from_request(request)
    if principal and principal.get("role") in {ADMIN_ROLE, CANDIDATE_ROLE}:
        ui_variant, _ = _resolve_ui_variant(request, principal)
        return _redirect_ui_portal_for_role(str(principal["role"]), ui_variant=ui_variant)
    return _render_ui_login(request)


@app.post("/ui/login", response_class=HTMLResponse)
async def ui_login_submit(
    request: Request,
    csrf_token: str = Form(default=""),
    email: str = Form(default=""),
    password: str = Form(default=""),
):
    try:
        _require_csrf(request, csrf_token)
        payload = AuthLoginRequest(email=email, password=password)
        session = _login_account_user(payload, request)
        variant_principal = {
            "role": str(session["user"]["role"]),
            "user_id": int(session["user"]["id"]),
            "email": str(session["user"]["email"]),
            "session_id": str(session["session_id"]),
        }
        ui_variant, should_set_variant_cookie = _resolve_ui_variant(request, variant_principal)
        redirect = _redirect_ui_portal_for_role(str(session["user"]["role"]), ui_variant=ui_variant)
        _set_ui_access_cookie(redirect, str(session["access_token"]))
        _set_ui_variant_cookie_if_needed(
            redirect,
            variant=ui_variant,
            should_set_cookie=should_set_variant_cookie,
        )
        return redirect
    except ValidationError:
        return _render_ui_login(
            request,
            email=email,
            error="Email and password are required.",
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _render_ui_login(
            request,
            email=email,
            error=str(detail.get("message") or exc.detail),
        )


@app.post("/ui/logout")
async def ui_logout_submit(
    request: Request,
    csrf_token: str = Form(default=""),
):
    try:
        _require_csrf(request, csrf_token)
        try:
            _logout_account_session(request, refresh_token=None, all_sessions=False)
        except HTTPException:
            # Missing active account session should not block logout UX.
            pass
        redirect = RedirectResponse(url="/ui/login", status_code=303)
        _clear_ui_access_cookie(redirect)
        return redirect
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _render_ui_login(
            request,
            error=str(detail.get("message") or exc.detail),
        )


@app.get("/ui/admin", response_class=HTMLResponse)
async def ui_admin_home(request: Request, match_id: Optional[int] = None):
    return await ui_home(request, match_id=match_id)


@app.get("/ui/admin/screenings", response_class=HTMLResponse)
async def ui_admin_screenings_page(request: Request, log_id: str = ""):
    ui_state = _resolve_ui_state(
        job_page=request.query_params.get("job_page"),
        job_page_size=request.query_params.get("job_page_size"),
        candidate_page=request.query_params.get("candidate_page"),
        candidate_page_size=request.query_params.get("candidate_page_size"),
        screening_page=request.query_params.get("screening_page"),
        screening_page_size=request.query_params.get("screening_page_size"),
        review_page=request.query_params.get("review_page"),
        review_page_size=request.query_params.get("review_page_size"),
        screening_cursor=request.query_params.get("screening_cursor"),
        screening_cursor_stack=request.query_params.get("screening_cursor_stack"),
        review_cursor=request.query_params.get("review_cursor"),
        review_cursor_stack=request.query_params.get("review_cursor_stack"),
    )
    selected_screening: Dict[str, Any] | None = None
    raw_screening_id = request.query_params.get("screening_id")
    selected_screening_id = _safe_int(raw_screening_id, 0) if raw_screening_id is not None else 0
    if selected_screening_id > 0:
        selected_screening = get_screening_job(
            selected_screening_id,
            include_result=True,
            include_archived=True,
        )
        if not selected_screening:
            warnings = list(ui_state.get("warnings") or [])
            warnings.append(f"Screening #{selected_screening_id} not found.")
            ui_state["warnings"] = warnings
    return _render_ui_with_state(
        request,
        ui_state,
        screening=selected_screening,
        message=(request.query_params.get("message") or "").strip() or None,
        error=(request.query_params.get("error") or "").strip() or None,
        active_nav="screenings",
        ui_page_mode="screenings",
        log_id = log_id
    )


@app.get("/ui/admin/screenings/{screening_id}", response_class=HTMLResponse)
async def ui_admin_screening_detail_page(request: Request, screening_id: str, log_id: str = ""):
    ui_state = _resolve_ui_state(
        job_page=request.query_params.get("job_page"),
        job_page_size=request.query_params.get("job_page_size"),
        candidate_page=request.query_params.get("candidate_page"),
        candidate_page_size=request.query_params.get("candidate_page_size"),
        screening_page=request.query_params.get("screening_page"),
        screening_page_size=request.query_params.get("screening_page_size"),
        review_page=request.query_params.get("review_page"),
        review_page_size=request.query_params.get("review_page_size"),
        screening_cursor=request.query_params.get("screening_cursor"),
        screening_cursor_stack=request.query_params.get("screening_cursor_stack"),
        review_cursor=request.query_params.get("review_cursor"),
        review_cursor_stack=request.query_params.get("review_cursor_stack"),
    )
    selected_screening = _resolve_screening_record(
        screening_id,
        include_result=True,
        include_archived=True,
    )
    if not selected_screening:
        warnings = list(ui_state.get("warnings") or [])
        warnings.append(f"Screening {screening_id} not found.")
        ui_state["warnings"] = warnings

    return _render_ui_with_state(
        request,
        ui_state,
        screening=selected_screening,
        active_nav="screenings",
        ui_page_mode="screening_detail",
        ui_focus="screenings",
        log_id= log_id
    )


@app.get("/ui/screenings/{screening_id}", response_class=HTMLResponse)
async def ui_screening_detail_alias(request: Request, screening_id: str):
    return await ui_admin_screening_detail_page(request, screening_id)


@app.get("/ui/admin/reviews", response_class=HTMLResponse)
async def ui_admin_reviews_page(request: Request):
    ui_state = _resolve_ui_state(
        job_page=request.query_params.get("job_page"),
        job_page_size=request.query_params.get("job_page_size"),
        candidate_page=request.query_params.get("candidate_page"),
        candidate_page_size=request.query_params.get("candidate_page_size"),
        screening_page=request.query_params.get("screening_page"),
        screening_page_size=request.query_params.get("screening_page_size"),
        review_page=request.query_params.get("review_page"),
        review_page_size=request.query_params.get("review_page_size"),
        screening_cursor=request.query_params.get("screening_cursor"),
        screening_cursor_stack=request.query_params.get("screening_cursor_stack"),
        review_cursor=request.query_params.get("review_cursor"),
        review_cursor_stack=request.query_params.get("review_cursor_stack"),
    )
    return _render_ui_with_state(
        request,
        ui_state,
        active_nav="reviews",
        ui_page_mode="reviews",
    )


@app.get("/ui/admin/jobs", response_class=HTMLResponse)
async def ui_admin_jobs_page(request: Request):
    jobs_state = _resolve_jobs_ui_state(
        job_page=request.query_params.get("job_page"),
        job_page_size=request.query_params.get("job_page_size"),
    )
    job_filters = {
        "query": request.query_params.get("job_query"),
        "skill": request.query_params.get("job_skill"),
        "date_from": request.query_params.get("job_date_from"),
        "date_to": request.query_params.get("job_date_to"),
        "sort_order": request.query_params.get("job_sort_order"),
    }
    return _render_admin_jobs(
        request,
        message=(request.query_params.get("message") or "").strip() or None,
        job_page=int(jobs_state["job_page"]),
        job_page_size=int(jobs_state["job_page_size"]),
        job_filters=job_filters,
    )


@app.get("/ui/admin/candidates", response_class=HTMLResponse)
async def ui_admin_candidates_page(request: Request):
    candidates_state = _resolve_candidates_ui_state(
        candidate_page=request.query_params.get("candidate_page"),
        candidate_page_size=request.query_params.get("candidate_page_size"),
    )
    candidate_filters = {
        "query": request.query_params.get("candidate_query"),
        "skill": request.query_params.get("candidate_skill"),
        "source": request.query_params.get("candidate_source"),
        "date_from": request.query_params.get("candidate_date_from"),
        "date_to": request.query_params.get("candidate_date_to"),
        "sort_order": request.query_params.get("candidate_sort_order"),
    }
    return _render_admin_candidates(
        request,
        message=(request.query_params.get("message") or "").strip() or None,
        candidate_page=int(candidates_state["candidate_page"]),
        candidate_page_size=int(candidates_state["candidate_page_size"]),
        candidate_filters=candidate_filters,
    )


@app.get("/ui/admin/ux", response_class=HTMLResponse)
async def ui_admin_ux_page(request: Request):
    return _render_admin_ux_analytics(
        request,
        days=_safe_int(request.query_params.get("days"), 7),
        route_filter=request.query_params.get("route"),
        flow_id_filter=request.query_params.get("flow_id"),
        user_role_filter=request.query_params.get("user_role"),
        steps=request.query_params.get("steps"),
    )


@app.post("/ui/admin/ux/feedback", response_class=HTMLResponse)
async def ui_admin_ux_feedback(
    request: Request,
    csrf_token: str = Form(...),
    route: str = Form(""),
    rating: str = Form(""),
    comment: str = Form(""),
    ui_variant: str = Form("control"),
):
    try:
        _require_csrf(request, csrf_token)
        principal = _require_admin_account_principal(request)
        allowed_ratings = {"very_useful", "somewhat_useful", "not_useful", "confusing"}
        sanitized_rating = rating.strip().lower()
        if sanitized_rating not in allowed_ratings:
            return _render_admin_ux_analytics(request, error="Invalid rating value.")
        sanitized_route = route.strip()[:200]
        sanitized_comment = comment.strip()[:2000]
        sanitized_variant = ui_variant.strip()[:20] if ui_variant else "control"
        create_ux_feedback(
            route=sanitized_route,
            rating=sanitized_rating,
            comment=sanitized_comment,
            user_role=str(principal.get("role", "ADMIN")),
            user_id=int(principal["user_id"]),
            ui_variant=sanitized_variant,
        )
        return _render_admin_ux_analytics(request, message="Feedback submitted. Thank you!")
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_ux_analytics(request, error=detail.get("message"))
        return _render_admin_ux_analytics(request, error=str(detail))


@app.get("/ui/admin/settings", response_class=HTMLResponse)
async def ui_admin_settings_page(request: Request):
    return _render_admin_settings(request)


@app.get("/ui/candidate", response_class=HTMLResponse)
async def ui_candidate_home(request: Request):
    requested_variant = request.query_params.get("ui_variant")
    if requested_variant:
        return RedirectResponse(
            url=_ui_href_with_variant("/ui/candidate/jobs", ui_variant=_normalize_ui_variant(requested_variant)),
            status_code=303,
        )
    return RedirectResponse(url="/ui/candidate/jobs", status_code=303)


@app.get("/ui/candidate/jobs", response_class=HTMLResponse)
async def ui_candidate_jobs(request: Request):
    return _render_candidate_home(
        request,
        active_tab="jobs",
        message=(request.query_params.get("message") or "").strip() or None,
    )


@app.get("/ui/candidate/applications", response_class=HTMLResponse)
async def ui_candidate_applications(request: Request):
    return _render_candidate_home(
        request,
        active_tab="applications",
        message=(request.query_params.get("message") or "").strip() or None,
    )


@app.post("/ui/candidate/applications/appeal", response_class=HTMLResponse)
async def ui_candidate_appeal(
    request: Request,
    csrf_token: str = Form(...),
    application_id: int = Form(...),
    addendum_type: str = Form(...),
    addendum: str = Form(...),
):
    try:
        _require_csrf(request, csrf_token)
        await api_candidate_appeal_application(
            request,
            application_id=application_id,
            payload=SharedAppealRequest(
                addendum_type=addendum_type,
                addendum=addendum,
            ),
        )
        return _redirect_ui_get(
            request,
            "/ui/candidate/applications",
            params={"message": "Appeal submitted successfully"},
        )
    except ValidationError:
        return _render_candidate_home(
            request,
            active_tab="applications",
            error="Appeal payload is invalid.",
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _render_candidate_home(
            request,
            active_tab="applications",
            error=str(detail.get("message") or exc.detail),
        )


def _render_candidate_home(
    request: Request,
    *,
    active_tab: str = "jobs",
    message: str | None = None,
    error: str | None = None,
    resume_text: str = "",
) -> HTMLResponse:
    principal = _principal_from_request(request) or {}
    ui_variant, _ = _resolve_ui_variant(request, principal)
    csrf_token, should_set_cookie = _get_csrf_token(request)
    candidate_nav_items = [
        {
            "id": "jobs",
            "label": "Jobs",
            "href": _ui_href_with_variant("/ui/candidate/jobs", ui_variant=ui_variant),
            "active": "true" if active_tab != "applications" else "false",
        },
        {
            "id": "applications",
            "label": "Applications",
            "href": _ui_href_with_variant("/ui/candidate/applications", ui_variant=ui_variant),
            "active": "true" if active_tab == "applications" else "false",
        },
    ]
    breadcrumbs = [
        {"label": "Candidate", "href": _ui_href_with_variant("/ui/candidate/jobs", ui_variant=ui_variant)},
        {
            "label": "Applications" if active_tab == "applications" else "Jobs",
            "href": _ui_href_with_variant(
                "/ui/candidate/applications" if active_tab == "applications" else "/ui/candidate/jobs",
                ui_variant=ui_variant,
            ),
        },
    ]
    jobs_page = _safe_int(request.query_params.get("jobs_page"), 1)
    jobs_page_size = min(max(1, _safe_int(request.query_params.get("jobs_page_size"), 10)), 50)
    applications_page = _safe_int(request.query_params.get("applications_page"), 1)
    applications_page_size = min(max(1, _safe_int(request.query_params.get("applications_page_size"), 10)), 50)

    raw_status = request.query_params.get("status")
    raw_mode = request.query_params.get("mode")
    raw_job_id = (request.query_params.get("job_id") or "").strip()
    raw_date_from = (request.query_params.get("date_from") or "").strip()
    raw_date_to = (request.query_params.get("date_to") or "").strip()
    raw_sort_order = request.query_params.get("sort_order")

    has_candidate_identity = (
        bool(principal)
        and principal.get("role") == CANDIDATE_ROLE
        and principal.get("user_id") is not None
    )

    candidate_id = None
    jobs: list[Dict[str, Any]] = []
    jobs_total = 0
    jobs_pages = 0
    applications: list[Dict[str, Any]] = []
    applications_total = 0
    applications_pages = 0
    auto_review_runs: list[Dict[str, Any]] = []
    auto_review_pending: Dict[str, Any] | None = None
    auto_review_run_total = 0
    resolved_error = error

    normalized_status: str | None = None
    normalized_mode: str | None = None
    normalized_job_id: int | None = None
    normalized_date_from: str | None = None
    normalized_date_to_exclusive: str | None = None
    normalized_sort_order = "desc"

    mock_skills = [
        {
            "skill": "python",
            "evidence_quote": "Built and maintained Python backend services for production workflows.",
        },
        {
            "skill": "fastapi",
            "evidence_quote": "Implemented REST APIs using FastAPI and integrated automated tests.",
        },
    ]
    skills: list[Dict[str, str]] = []
    audit_trail: Dict[str, Any] = {
        "security_flag": None,
        "final_confidence": 82.0,
        "loops_taken": 1,
        "bias_score": 0.0,
        "fairness_report": "No material fairness issues detected.",
    }

    if has_candidate_identity:
        candidate_context = _candidate_context(request)
        candidate_id = str(candidate_context["candidate_id"])
        if not resume_text:
            resume_text = str(candidate_context["candidate"].get("extracted_text") or "")
        jobs_total = count_open_jobs()
        jobs = []
        for job in list_open_jobs_for_candidate_paginated(candidate_id, jobs_page, jobs_page_size):
            job_row = _candidate_portal_job_row(job)
            job_row["applicant_count"] = count_job_applications(int(job["id"]))
            jobs.append(job_row)
        jobs_pages = (jobs_total + jobs_page_size - 1) // jobs_page_size if jobs_total else 0

        try:
            normalized_status = _normalize_application_status_filter(raw_status)
            normalized_mode = _normalize_application_mode_filter(raw_mode)
            normalized_date_from = _normalize_date_filter(raw_date_from, name="date_from")
            normalized_date_to_exclusive = _normalize_date_filter(
                raw_date_to,
                name="date_to",
                end_exclusive=True,
            )
            normalized_sort_order = _normalize_sort_order(raw_sort_order)
            if raw_job_id:
                normalized_job_id = int(raw_job_id)
                if normalized_job_id <= 0:
                    _http_error(400, "APPLICATION_JOB_FILTER_INVALID", "job_id must be >= 1")
            if (
                normalized_date_from
                and normalized_date_to_exclusive
                and normalized_date_from >= normalized_date_to_exclusive
            ):
                _http_error(
                    400,
                    "APPLICATION_DATE_RANGE_INVALID",
                    "date_from must be on or before date_to",
                )
        except (HTTPException, ValueError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) and isinstance(exc.detail, dict) else {}
            resolved_error = resolved_error or str(detail.get("message") or "Invalid filters")
            normalized_status = None
            normalized_mode = None
            normalized_job_id = None
            normalized_date_from = None
            normalized_date_to_exclusive = None
            normalized_sort_order = "desc"
            raw_status = ""
            raw_mode = ""
            raw_job_id = ""
            raw_date_from = ""
            raw_date_to = ""

        applications_total = count_candidate_applications(
            candidate_id,
            status=normalized_status,
            mode=normalized_mode,
            job_id=normalized_job_id,
            created_at_from=normalized_date_from,
            created_at_to_exclusive=normalized_date_to_exclusive,
        )
        applications = list_candidate_applications_paginated(
            candidate_id,
            applications_page,
            applications_page_size,
            status=normalized_status,
            mode=normalized_mode,
            job_id=normalized_job_id,
            created_at_from=normalized_date_from,
            created_at_to_exclusive=normalized_date_to_exclusive,
            sort_order=normalized_sort_order,
        )
        for application in applications:
            appeal_meta = _appeal_eligibility_for_application(application)
            sla_meta = _sla_countdown_for_application(application)
            recommendation_package = None
            decision_package_id = str(application.get("decision_package_id") or "").strip()
            if decision_package_id:
                recommendation_package = get_recommendation_package(decision_package_id)
            decision_payload = recommendation_package.get("package") if isinstance(recommendation_package, dict) else {}
            decision_summary = (
                dict(decision_payload.get("decision_summary") or {})
                if isinstance(decision_payload, dict)
                else {}
            )
            why_panel = _build_why_panel(recommendation_package) if recommendation_package else {}
            application["appeal"] = appeal_meta
            application["sla"] = sla_meta
            application["decision_narrative"] = str(
                decision_summary.get("paragraph")
                or application.get("decision_reason")
                or ""
            ).strip()
            application["decision_outcome"] = str(
                decision_payload.get("decision")
                or application.get("status")
                or ""
            ).strip().upper()
            application["decision_support_refs"] = list(decision_summary.get("claim_refs") or [])
            application["final_decision_narrative"] = (
                str((why_panel or {}).get("summary_paragraph") or "").strip()
                or application["decision_narrative"]
                or "No automated decision narrative is available for this application yet."
            )
            application["final_action"] = application["decision_outcome"]
            if application["final_action"] == "ESCALATE":
                consensus = why_panel.get("council_consensus") if isinstance(why_panel, dict) else {}
                application["escalated_review_explanation"] = str(
                    (consensus or {}).get("next_step")
                    or (consensus or {}).get("escalate_justification")
                    or "This application was routed to human review because the automated council could not close the case safely."
                ).strip()
            else:
                application["escalated_review_explanation"] = ""
        applications_pages = (
            (applications_total + applications_page_size - 1) // applications_page_size
            if applications_total
            else 0
        )

        auto_review_runs = list_auto_match_runs_for_candidate(candidate_id, limit=5)
        auto_review_run_total = count_auto_match_runs_for_candidate(candidate_id)
        pending_run = next(
            (run for run in auto_review_runs if run.get("status") == AUTO_MATCH_RUN_STATUS_PENDING),
            None,
        )
        if pending_run:
            auto_review_pending = _auto_match_run_response(
                pending_run,
                list_auto_match_suggestions(int(pending_run["id"])),
            )

        recent_screenings = list_screening_jobs_paginated(page=1, page_size=100, include_result=True)
        screening = next(
            (
                item
                for item in recent_screenings
                if item.get("candidate_id") == candidate_id and bool(item.get("result"))
            ),
            None,
        )
        screening_result_payload = {}
        if screening and isinstance(screening.get("result"), dict):
            screening_result_payload = screening["result"].get("screening_result", {})

        reasoning_trace = (
            screening_result_payload.get("reasoning_trace", {})
            if isinstance(screening_result_payload, dict)
            else {}
        )
        resume_trace = reasoning_trace.get("resume_analysis", {}) if isinstance(reasoning_trace, dict) else {}
        candidate_profile = (
            resume_trace.get("candidate_profile", {}) if isinstance(resume_trace, dict) else {}
        )

        profile_skills = candidate_profile.get("skills", []) if isinstance(candidate_profile, dict) else []
        experience_summary = (
            candidate_profile.get("experience_summary", "") if isinstance(candidate_profile, dict) else ""
        )
        for skill in profile_skills:
            if not isinstance(skill, str) or not skill.strip():
                continue
            skills.append(
                {
                    "skill": skill,
                    "evidence_quote": experience_summary
                    or "Matched from candidate resume/profile extraction.",
                }
            )

        fairness_audit = (
            reasoning_trace.get("fairness_review", {}).get("fairness_audit", {})
            if isinstance(reasoning_trace.get("fairness_review", {}), dict)
            else {}
        )
        fairness_flags = fairness_audit.get("flags", []) if isinstance(fairness_audit, dict) else []
        escalation_decision = (
            reasoning_trace.get("escalation_decision", {}).get("escalation_decision", {})
            if isinstance(reasoning_trace.get("escalation_decision", {}), dict)
            else {}
        )
        confidence = escalation_decision.get("confidence", screening_result_payload.get("score", 82.0))
        if isinstance(confidence, (int, float)) and float(confidence) <= 1:
            confidence = float(confidence) * 100.0

        resume_audit = resume_trace.get("audit_trail", {}) if isinstance(resume_trace, dict) else {}
        loops_taken = resume_audit.get("loops_taken", 1)

        if fairness_flags:
            fairness_report = "Fairness flags: " + ", ".join(str(flag) for flag in fairness_flags)
        else:
            fairness_report = "No material fairness issues detected."

        security_flag = None
        if fairness_flags:
            security_flag = str(fairness_flags[0])

        audit_trail = {
            "security_flag": security_flag,
            "final_confidence": float(confidence) if isinstance(confidence, (int, float)) else 82.0,
            "loops_taken": int(loops_taken) if isinstance(loops_taken, (int, float)) else 1,
            "bias_score": float(min(1.0, len(fairness_flags) / 10.0)),
            "fairness_report": fairness_report,
        }

    if not skills:
        skills = mock_skills

    context = {
        "request": request,
        "csrf_token": csrf_token,
        "principal": principal,
        "ui_variant": ui_variant,
        "ui_telemetry_enabled": UI_TELEMETRY_ENABLED,
        "ui_surface": "candidate_applications" if active_tab == "applications" else "candidate_jobs",
        "candidate_nav_items": candidate_nav_items,
        "breadcrumbs": breadcrumbs,
        "active_tab": "applications" if active_tab == "applications" else "jobs",
        "message": message,
        "error": resolved_error,
        "candidate_per_job_ai_decision_enabled": CANDIDATE_PER_JOB_AI_DECISION_ENABLED,
        "candidate_identity_enabled": has_candidate_identity,
        "candidate_id": candidate_id,
        "jobs": jobs,
        "jobs_page": jobs_page,
        "jobs_page_size": jobs_page_size,
        "jobs_total": jobs_total,
        "jobs_pages": jobs_pages,
        "applications": applications,
        "applications_page": applications_page,
        "applications_page_size": applications_page_size,
        "applications_total": applications_total,
        "applications_pages": applications_pages,
        "application_statuses": [item.value for item in ApplicationStatus],
        "application_modes": [item.value for item in ApplicationMode],
        "application_filters": {
            "status": (raw_status or "").strip().upper(),
            "mode": (raw_mode or "").strip().upper(),
            "job_id": raw_job_id,
            "date_from": raw_date_from,
            "date_to": raw_date_to,
            "sort_order": normalized_sort_order,
        },
        "auto_review_pending": auto_review_pending,
        "auto_review_runs": auto_review_runs,
        "auto_review_run_total": auto_review_run_total,
        "skills": skills,
        "audit_trail": audit_trail,
        "resume_text": resume_text,
    }
    response = TEMPLATES.TemplateResponse(request, "candidate.html", context)
    if should_set_cookie:
        response.set_cookie(
            CSRF_COOKIE_NAME,
            csrf_token,
            httponly=True,
            samesite="Lax",
            secure=CSRF_COOKIE_SECURE,
        )
    _set_ui_variant_cookie_from_request_if_needed(request, response)
    return response


@app.post("/ui/candidate/apply", response_class=HTMLResponse)
async def ui_candidate_apply(
    request: Request,
    csrf_token: str = Form(...),
    job_id: int = Form(...),
):
    try:
        _require_csrf(request, csrf_token)
        candidate_context = _candidate_context(request)
        application = _create_candidate_application_or_error(
            candidate_context["candidate_id"],
            job_id,
            mode=APPLICATION_MODE_MANUAL,
        )
        return _redirect_ui_get(
            request,
            "/ui/candidate/applications",
            params={
                "message": f"Application submitted for {application.get('job_title') or f'job #{job_id}'}",
                "job_id": job_id,
            },
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _render_candidate_home(
            request,
            error=str(detail.get("message") or exc.detail),
        )


@app.post("/ui/candidate/upload", response_class=HTMLResponse)
@limiter.limit(os.getenv("RATE_LIMIT_UPLOAD", "30/minute"))
async def ui_candidate_upload_resume(
    request: Request,
    csrf_token: str = Form(...),
    resume_file: UploadFile | None = File(None),
):
    try:
        _require_csrf(request, csrf_token)
        candidate_context = _candidate_context(request)
        if resume_file is None:
            _http_error(400, "RESUME_REQUIRED", "Resume file is required.")
        try:
            extracted_upload_text = extract_text_from_upload(resume_file)
        except ResumeParseError as exc:
            _http_error(400, "RESUME_PARSE_FAILED", str(exc))

        summarized_resume_text = await _summarize_resume_upload_text(extracted_upload_text)
        updated = update_candidate_resume(
            candidate_context["candidate_id"],
            "candidate_upload_ai_summary",
            summarized_resume_text,
        )
        if not updated:
            _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
        return _redirect_ui_get(
            request,
            "/ui/candidate/jobs",
            params={
                "message": f"Uploaded resume and updated profile {candidate_context['candidate_id']}.",
            },
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _render_candidate_home(
            request,
            error=str(detail.get("message") or exc.detail),
        )


@app.post("/ui/candidate/auto-review", response_class=HTMLResponse)
async def ui_candidate_auto_review(
    request: Request,
    csrf_token: str = Form(...),
    resume_text: str = Form(...),
):
    try:
        _require_csrf(request, csrf_token)
        candidate_context = _candidate_context(request)
        run = _create_candidate_auto_review_run(candidate_context["candidate_id"], resume_text)
        return _render_candidate_home(
            request,
            message=f"Auto-review run #{run['run_id']} is ready for decision.",
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _render_candidate_home(
            request,
            error=str(detail.get("message") or exc.detail),
            resume_text=resume_text,
        )


@app.post("/ui/candidate/auto-review/decision", response_class=HTMLResponse)
async def ui_candidate_auto_review_decision(
    request: Request,
    csrf_token: str = Form(...),
    run_id: int = Form(...),
    decision: str = Form(...),
):
    try:
        _require_csrf(request, csrf_token)
        candidate_context = _candidate_context(request)
        cleaned_decision = (decision or "").strip().upper()
        if cleaned_decision not in {AUTO_MATCH_DECISION_ACCEPT, AUTO_MATCH_DECISION_REJECT}:
            _http_error(400, "AUTO_REVIEW_DECISION_INVALID", "Decision must be ACCEPT_ALL or REJECT_ALL")
        result = _resolve_candidate_auto_review_decision(
            candidate_id=candidate_context["candidate_id"],
            user_id=int(candidate_context["principal"]["user_id"]),
            run_id=run_id,
            decision=cleaned_decision,
        )
        if cleaned_decision == AUTO_MATCH_DECISION_ACCEPT:
            message = (
                f"Accepted auto-review run #{run_id}. "
                f"Created {result['created_application_count']} application(s)."
            )
        else:
            message = f"Rejected auto-review run #{run_id}. Resume returned to pool."
        return _render_candidate_home(request, message=message)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _render_candidate_home(
            request,
            error=str(detail.get("message") or exc.detail),
        )


@app.post("/ui/candidate/auto-review/decision-per-job", response_class=HTMLResponse)
async def ui_candidate_auto_review_decision_per_job(
    request: Request,
    csrf_token: str = Form(...),
    run_id: int = Form(...),
    selection_job_id: list[int] = Form(...),
    selection_decision: list[str] = Form(...),
    require_complete_selection: str = Form("true"),
):
    try:
        _require_csrf(request, csrf_token)
        _require_candidate_per_job_ai_decision_enabled()
        candidate_context = _candidate_context(request)
        if len(selection_job_id) != len(selection_decision):
            _http_error(
                400,
                "AUTO_REVIEW_PER_JOB_PAYLOAD_INVALID",
                "Per-job decisions payload is mismatched.",
            )

        require_complete = str(require_complete_selection).strip().lower() not in {
            "0",
            "false",
            "no",
            "off",
        }
        raw_payload: Dict[str, Any] = {
            "selections": [
                {
                    "job_id": int(job_id),
                    "decision": str(decision).strip().upper(),
                }
                for job_id, decision in zip(selection_job_id, selection_decision)
            ],
            "require_complete_selection": require_complete,
        }
        parsed_payload = _validate_candidate_auto_review_per_job_payload(raw_payload)

        result = _resolve_candidate_auto_review_per_job_decision(
            candidate_id=candidate_context["candidate_id"],
            user_id=int(candidate_context["principal"]["user_id"]),
            run_id=run_id,
            selections=parsed_payload.selections,
            require_complete_selection=parsed_payload.require_complete_selection,
        )
        message = (
            f"Per-job auto-review run #{run_id} submitted. "
            f"Created {result['created_application_count']} application(s)."
        )
        if int(result["created_application_count"]) == 0:
            message = (
                f"Per-job auto-review run #{run_id} submitted. "
                "No applications were created and the resume was returned to pool."
            )
        return _render_candidate_home(request, message=message)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _render_candidate_home(
            request,
            error=str(detail.get("message") or exc.detail),
        )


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
    (
        screening_cursor,
        screening_cursor_stack,
        review_cursor,
        review_cursor_stack,
        ui_warnings,
    ) = _parse_ui_cursor_context(
        request.query_params.get("screening_cursor"),
        request.query_params.get("screening_cursor_stack"),
        request.query_params.get("review_cursor"),
        request.query_params.get("review_cursor_stack"),
    )
    raw_focus = str(request.query_params.get("focus") or "").strip().lower()
    focus_to_nav = {
        "screenings": "screenings",
        "reviews": "reviews",
    }
    resolved_focus = raw_focus if raw_focus in focus_to_nav else ""
    active_nav = focus_to_nav.get(resolved_focus, "dashboard")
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
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        warnings=ui_warnings,
        active_nav=active_nav,
        ui_focus=resolved_focus,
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
    submitted_job_form = {
        "title": title.strip(),
        "description": description.strip(),
        "mandatory_skills": mandatory_skills.strip(),
        "preferred_skills": preferred_skills.strip(),
    }
    try:
        _require_csrf(request, csrf_token)
        job_desc = JobDescription(
            title=title.strip(),
            description=description.strip(),
            mandatory_skills=_parse_skills(mandatory_skills),
            preferred_skills=_parse_skills(preferred_skills),
        )
        principal = _principal_from_request(request) or {}
        created_by_user_id = int(principal["user_id"]) if principal.get("user_id") is not None else None
        created = await _create_job(job_desc, created_by_user_id=created_by_user_id)
        return _redirect_ui_get(
            request,
            "/ui/admin/jobs",
            params={"message": f"Created job #{created['id']}"},
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_jobs(
                request,
                error=detail.get("message"),
                job_form=submitted_job_form,
            )
        return _render_admin_jobs(
            request,
            error=str(detail),
            job_form=submitted_job_form,
        )


@app.post("/ui/jobs/generate", response_class=HTMLResponse)
async def ui_generate_job_draft(
    request: Request,
    csrf_token: str = Form(...),
):
    try:
        _require_csrf(request, csrf_token)
        job_form, warning = await _build_fictional_job_form()
        warnings = [warning] if warning else None
        return _render_admin_jobs(
            request,
            message="Generated fictional job draft.",
            job_form=job_form,
            warnings=warnings,
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_jobs(request, error=detail.get("message"))
        return _render_admin_jobs(request, error=str(detail))


@app.post("/ui/jobs/generate-bulk", response_class=HTMLResponse)
@limiter.limit(lambda: os.getenv("RATE_LIMIT_UI_JOB_BULK_GENERATE", "2/minute"))
async def ui_generate_job_draft_bulk(
    request: Request,
    csrf_token: str = Form(...),
    count: int = Form(1),
    title_prefix: str = Form(""),
):
    try:
        _require_csrf(request, csrf_token)
        generate_request = JobBulkGenerateRequest(
            count=count,
            title_prefix=title_prefix.strip() or None,
        )
        job = _enqueue_job_generation_job(generate_request)
        return _render_admin_jobs(
            request,
            message=(
                f"Queued bulk fictional job generation job #{job['id']} "
                f"for {generate_request.count} job(s)."
            ),
        )
    except ValidationError:
        return _render_admin_jobs(request, error="Job generation input is invalid.")
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_jobs(request, error=detail.get("message"))
        return _render_admin_jobs(request, error=str(detail))


@app.post("/ui/jobs/generation-jobs/cancel", response_class=HTMLResponse)
@limiter.limit(os.getenv("RATE_LIMIT_UI_BULK_CANCEL", "30/minute"))
async def ui_cancel_job_generation_job(
    request: Request,
    csrf_token: str = Form(...),
    job_id: int = Form(...),
):
    try:
        _require_csrf(request, csrf_token)
        job = get_job_generation_job(int(job_id))
        if not job:
            return _render_admin_jobs(
                request,
                error=f"Bulk fictional job generation job #{int(job_id)} was not found.",
            )
        if cancel_job_generation_job(
            int(job_id),
            "Cancelled by admin user from jobs management.",
        ):
            return _render_admin_jobs(
                request,
                message=f"Cancelled bulk fictional job generation job #{int(job_id)}.",
            )
        refreshed = get_job_generation_job(int(job_id)) or job
        status = str(refreshed.get("status") or "").strip().upper()
        if status == JOB_GENERATION_JOB_STATUS_CANCELLED:
            return _render_admin_jobs(
                request,
                message=f"Bulk fictional job generation job #{int(job_id)} is already cancelled.",
            )
        return _render_admin_jobs(
            request,
            error=f"Bulk fictional job generation job #{int(job_id)} is already {status} and cannot be cancelled.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_jobs(request, error=detail.get("message"))
        return _render_admin_jobs(request, error=str(detail))


@app.post("/ui/jobs/edit", response_class=HTMLResponse)
async def ui_update_job(
    request: Request,
    csrf_token: str = Form(...),
    job_id: int = Form(...),
    title: str = Form(...),
    description: str = Form(...),
    mandatory_skills: str = Form(""),
    preferred_skills: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    job_query: str = Form(""),
    job_skill: str = Form(""),
    job_date_from: str = Form(""),
    job_date_to: str = Form(""),
    job_sort_order: str = Form("desc"),
):
    submitted_job_form = {
        "title": title.strip(),
        "description": description.strip(),
        "mandatory_skills": mandatory_skills.strip(),
        "preferred_skills": preferred_skills.strip(),
    }
    jobs_state = _resolve_jobs_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
    )
    job_filters = {
        "query": job_query,
        "skill": job_skill,
        "date_from": job_date_from,
        "date_to": job_date_to,
        "sort_order": job_sort_order,
    }
    try:
        _require_csrf(request, csrf_token)
        updated = await _update_job(
            job_id=job_id,
            title=title,
            description=description,
            mandatory_skills=mandatory_skills,
            preferred_skills=preferred_skills,
        )
        return _render_admin_jobs(
            request,
            message=f"Updated job #{updated['id']}.",
            job_page=int(jobs_state["job_page"]),
            job_page_size=int(jobs_state["job_page_size"]),
            job_filters=job_filters,
            job_form={
                "title": updated["title"],
                "description": updated["description"],
                "mandatory_skills": _skills_to_csv(updated["mandatory_skills"]),
                "preferred_skills": _skills_to_csv(updated["preferred_skills"]),
            },
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_jobs(
                request,
                error=detail.get("message"),
                job_page=int(jobs_state["job_page"]),
                job_page_size=int(jobs_state["job_page_size"]),
                job_filters=job_filters,
                job_form=submitted_job_form,
            )
        return _render_admin_jobs(
            request,
            error=str(detail),
            job_page=int(jobs_state["job_page"]),
            job_page_size=int(jobs_state["job_page_size"]),
            job_filters=job_filters,
            job_form=submitted_job_form,
        )


@app.post("/ui/candidates", response_class=HTMLResponse)
@limiter.limit(os.getenv("RATE_LIMIT_UPLOAD", "30/minute"))
async def ui_create_candidate(
    request: Request,
    csrf_token: str = Form(...),
    candidate_id: str = Form(...),
    resume_text: str = Form(""),
    resume_file: UploadFile | None = File(None),
):
    submitted_candidate_form = {
        "candidate_id": candidate_id.strip(),
        "resume_text": resume_text,
    }
    try:
        _require_csrf(request, csrf_token)
        created = await _create_candidate(candidate_id, resume_text, resume_file)
        return _redirect_ui_get(
            request,
            "/ui/admin/candidates",
            params={"message": f"Created candidate {created['candidate_id']}"},
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(
                request,
                error=detail.get("message"),
                candidate_form=submitted_candidate_form,
            )
        return _render_admin_candidates(
            request,
            error=str(detail),
            candidate_form=submitted_candidate_form,
        )


@app.post("/ui/candidates/upload", response_class=HTMLResponse)
@limiter.limit(os.getenv("RATE_LIMIT_UPLOAD", "30/minute"))
async def ui_upload_candidate_resume(
    request: Request,
    csrf_token: str = Form(...),
    resume_file: UploadFile | None = File(None),
):
    try:
        _require_csrf(request, csrf_token)
        if resume_file is None:
            _http_error(400, "RESUME_REQUIRED", "Resume file is required.")
        try:
            extracted_upload_text = extract_text_from_upload(resume_file)
        except ResumeParseError as exc:
            _http_error(400, "RESUME_PARSE_FAILED", str(exc))

        summarized_resume_text = await _summarize_resume_upload_text(extracted_upload_text)
        created = _create_candidate_with_generated_id(
            source_type="admin_upload_ai_summary",
            extracted_text=summarized_resume_text,
        )
        return _redirect_ui_get(
            request,
            "/ui/admin/candidates",
            params={
                "message": f"Uploaded resume and created candidate {created['candidate_id']}.",
            },
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(request, error=detail.get("message"))
        return _render_admin_candidates(request, error=str(detail))


@app.post("/ui/candidates/generate-resume", response_class=HTMLResponse)
@limiter.limit(lambda: os.getenv("RATE_LIMIT_UI_FICTIONAL_RESUME_GENERATE", "20/minute"))
async def ui_generate_candidate_resume_draft(
    request: Request,
    csrf_token: str = Form(...),
    candidate_id: str = Form(""),
):
    try:
        _require_csrf(request, csrf_token)
        candidate_form, warning = await _build_fictional_candidate_form(candidate_id)
        warnings = [warning] if warning else None
        return _render_admin_candidates(
            request,
            message="Generated fictional candidate resume draft.",
            candidate_form=candidate_form,
            warnings=warnings,
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(request, error=detail.get("message"))
        return _render_admin_candidates(request, error=str(detail))


@app.post("/ui/candidates/generate-resume-bulk", response_class=HTMLResponse)
@limiter.limit(lambda: os.getenv("RATE_LIMIT_UI_BULK_GENERATE", "3/minute"))
async def ui_generate_fictional_resume_bulk(
    request: Request,
    csrf_token: str = Form(...),
    count: int = Form(1),
    candidate_id_prefix: str = Form(""),
):
    try:
        _require_csrf(request, csrf_token)
        generate_request = CandidateBulkGenerateRequest(
            role_target="Product Data Analyst",
            seniority="mid",
            experience_years=4,
            skills=["SQL", "Python", "A/B Testing", "Data Visualization"],
            location="Remote",
            count=count,
            candidate_id_prefix=candidate_id_prefix.strip() or None,
        )
        job = _enqueue_candidate_generation_job(generate_request)
        return _render_admin_candidates(
            request,
            message=(
                f"Queued bulk fictional resume generation job #{job['id']} "
                f"for {generate_request.count} candidate(s)."
            ),
        )
    except ValidationError:
        return _render_admin_candidates(request, error="Candidate generation input is invalid.")
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(request, error=detail.get("message"))
        return _render_admin_candidates(request, error=str(detail))


@app.post("/ui/candidates/generate", response_class=HTMLResponse)
@limiter.limit(os.getenv("RATE_LIMIT_UPLOAD", "30/minute"))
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
    generation_mode: str = Form("sync"),
):
    resolved_mode = str(generation_mode or CANDIDATE_GENERATION_SYNC_MODE).strip().lower()
    if resolved_mode not in {CANDIDATE_GENERATION_SYNC_MODE, CANDIDATE_GENERATION_BULK_MODE}:
        resolved_mode = CANDIDATE_GENERATION_SYNC_MODE
    try:
        _require_csrf(request, csrf_token)
        if resolved_mode == CANDIDATE_GENERATION_BULK_MODE:
            return _render_admin_candidates(
                request,
                error=(
                    "Use Generate Bulk Async (Up to 100) to submit bulk fictional resume generation."
                ),
            )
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
        return _render_admin_candidates(request, message=f"Generated {len(created)} candidate(s).")
    except ValidationError:
        if resolved_mode != CANDIDATE_GENERATION_BULK_MODE and count > 10:
            return _render_admin_candidates(
                request,
                error="Synchronous generation supports up to 10. Use Generate Bulk Async (Up to 100) for larger runs.",
            )
        return _render_admin_candidates(request, error="Candidate generation input is invalid.")
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(request, error=detail.get("message"))
        return _render_admin_candidates(request, error=str(detail))


@app.post("/ui/candidates/generate-bulk", response_class=HTMLResponse)
@limiter.limit(lambda: os.getenv("RATE_LIMIT_UI_BULK_GENERATE", "3/minute"))
async def ui_generate_candidate_bulk(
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
        generate_request = CandidateBulkGenerateRequest(
            role_target=role_target.strip(),
            seniority=seniority.strip() or "mid",
            experience_years=experience_years,
            skills=_parse_skills(skills),
            location=location.strip() or "Remote",
            count=count,
            candidate_id_prefix=candidate_id_prefix.strip() or None,
        )
        job = _enqueue_candidate_generation_job(generate_request)
        return _render_admin_candidates(
            request,
            message=(
                f"Queued bulk fictional resume generation job #{job['id']} "
                f"for {generate_request.count} candidate(s)."
            ),
        )
    except ValidationError:
        return _render_admin_candidates(request, error="Candidate generation input is invalid.")
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(request, error=detail.get("message"))
        return _render_admin_candidates(request, error=str(detail))


@app.post("/ui/candidates/generation-jobs/cancel", response_class=HTMLResponse)
@limiter.limit(os.getenv("RATE_LIMIT_UI_BULK_CANCEL", "30/minute"))
async def ui_cancel_candidate_generation_job(
    request: Request,
    csrf_token: str = Form(...),
    job_id: int = Form(...),
):
    try:
        _require_csrf(request, csrf_token)
        job = get_candidate_generation_job(int(job_id))
        if not job:
            return _render_admin_candidates(
                request,
                error=f"Bulk fictional resume generation job #{int(job_id)} was not found.",
            )
        if cancel_candidate_generation_job(
            int(job_id),
            "Cancelled by admin user from candidate management.",
        ):
            return _render_admin_candidates(
                request,
                message=f"Cancelled bulk fictional resume generation job #{int(job_id)}.",
            )
        refreshed = get_candidate_generation_job(int(job_id)) or job
        status = str(refreshed.get("status") or "").strip().upper()
        if status == CANDIDATE_GENERATION_JOB_STATUS_CANCELLED:
            return _render_admin_candidates(
                request,
                message=f"Bulk fictional resume generation job #{int(job_id)} is already cancelled.",
            )
        return _render_admin_candidates(
            request,
            error=f"Bulk fictional resume generation job #{int(job_id)} is already {status} and cannot be cancelled.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(request, error=detail.get("message"))
        return _render_admin_candidates(request, error=str(detail))


@app.post("/ui/candidates/edit", response_class=HTMLResponse)
@limiter.limit(os.getenv("RATE_LIMIT_UPLOAD", "30/minute"))
async def ui_update_candidate(
    request: Request,
    csrf_token: str = Form(...),
    candidate_id: str = Form(...),
    resume_text: str = Form(""),
    resume_file: UploadFile | None = File(None),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    candidate_query: str = Form(""),
    candidate_skill: str = Form(""),
    candidate_source: str = Form(""),
    candidate_date_from: str = Form(""),
    candidate_date_to: str = Form(""),
    candidate_sort_order: str = Form("desc"),
):
    submitted_candidate_form = {
        "candidate_id": candidate_id.strip(),
        "resume_text": resume_text,
    }
    candidates_state = _resolve_candidates_ui_state(
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
    )
    candidate_filters = {
        "query": candidate_query,
        "skill": candidate_skill,
        "source": candidate_source,
        "date_from": candidate_date_from,
        "date_to": candidate_date_to,
        "sort_order": candidate_sort_order,
    }
    try:
        _require_csrf(request, csrf_token)
        updated = await _update_candidate(candidate_id, resume_text, resume_file)
        return _render_admin_candidates(
            request,
            message=f"Updated candidate {updated['candidate_id']}.",
            candidate_page=int(candidates_state["candidate_page"]),
            candidate_page_size=int(candidates_state["candidate_page_size"]),
            candidate_filters=candidate_filters,
            candidate_form={
                "candidate_id": updated["candidate_id"],
                "resume_text": updated.get("extracted_text", ""),
            },
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(
                request,
                error=detail.get("message"),
                candidate_page=int(candidates_state["candidate_page"]),
                candidate_page_size=int(candidates_state["candidate_page_size"]),
                candidate_filters=candidate_filters,
                candidate_form=submitted_candidate_form,
            )
        return _render_admin_candidates(
            request,
            error=str(detail),
            candidate_page=int(candidates_state["candidate_page"]),
            candidate_page_size=int(candidates_state["candidate_page_size"]),
            candidate_filters=candidate_filters,
            candidate_form=submitted_candidate_form,
        )


@app.post("/ui/candidates/delete", response_class=HTMLResponse)
@app.post("/ui/candidates/archive", response_class=HTMLResponse)
async def ui_archive_candidate_route(
    request: Request,
    csrf_token: str = Form(...),
    candidate_id: str = Form(...),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    candidate_query: str = Form(""),
    candidate_skill: str = Form(""),
    candidate_source: str = Form(""),
    candidate_date_from: str = Form(""),
    candidate_date_to: str = Form(""),
    candidate_sort_order: str = Form("desc"),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
):
    candidates_state = _resolve_candidates_ui_state(
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
    )
    candidate_filters = {
        "query": candidate_query,
        "skill": candidate_skill,
        "source": candidate_source,
        "date_from": candidate_date_from,
        "date_to": candidate_date_to,
        "sort_order": candidate_sort_order,
    }
    try:
        _require_csrf(request, csrf_token)
        archived = _archive_candidate(candidate_id)
        return _render_admin_candidates(
            request,
            message=f"Archived candidate {archived['candidate_id']}.",
            candidate_page=int(candidates_state["candidate_page"]),
            candidate_page_size=int(candidates_state["candidate_page_size"]),
            candidate_filters=candidate_filters,
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(
                request,
                error=detail.get("message"),
                candidate_page=int(candidates_state["candidate_page"]),
                candidate_page_size=int(candidates_state["candidate_page_size"]),
                candidate_filters=candidate_filters,
            )
        return _render_admin_candidates(
            request,
            error=str(detail),
            candidate_page=int(candidates_state["candidate_page"]),
            candidate_page_size=int(candidates_state["candidate_page_size"]),
            candidate_filters=candidate_filters,
        )


@app.post("/ui/candidates/purge", response_class=HTMLResponse)
async def ui_purge_candidate_route(
    request: Request,
    csrf_token: str = Form(...),
    candidate_id: str = Form(...),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    candidate_query: str = Form(""),
    candidate_skill: str = Form(""),
    candidate_source: str = Form(""),
    candidate_date_from: str = Form(""),
    candidate_date_to: str = Form(""),
    candidate_sort_order: str = Form("desc"),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
):
    candidates_state = _resolve_candidates_ui_state(
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
    )
    candidate_filters = {
        "query": candidate_query,
        "skill": candidate_skill,
        "source": candidate_source,
        "date_from": candidate_date_from,
        "date_to": candidate_date_to,
        "sort_order": candidate_sort_order,
    }
    try:
        _require_csrf(request, csrf_token)
        normalized_candidate_id = _normalize_candidate_id(candidate_id)
        _purge_candidate(normalized_candidate_id)
        return _render_admin_candidates(
            request,
            message=f"Purged candidate {normalized_candidate_id}.",
            candidate_page=int(candidates_state["candidate_page"]),
            candidate_page_size=int(candidates_state["candidate_page_size"]),
            candidate_filters=candidate_filters,
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_candidates(
                request,
                error=detail.get("message"),
                candidate_page=int(candidates_state["candidate_page"]),
                candidate_page_size=int(candidates_state["candidate_page_size"]),
                candidate_filters=candidate_filters,
            )
        return _render_admin_candidates(
            request,
            error=str(detail),
            candidate_page=int(candidates_state["candidate_page"]),
            candidate_page_size=int(candidates_state["candidate_page_size"]),
            candidate_filters=candidate_filters,
        )


@app.post("/ui/jobs/archive", response_class=HTMLResponse)
async def ui_archive_job_route(
    request: Request,
    csrf_token: str = Form(...),
    job_id: int = Form(...),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    job_query: str = Form(""),
    job_skill: str = Form(""),
    job_date_from: str = Form(""),
    job_date_to: str = Form(""),
    job_sort_order: str = Form("desc"),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
):
    jobs_state = _resolve_jobs_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
    )
    job_filters = {
        "query": job_query,
        "skill": job_skill,
        "date_from": job_date_from,
        "date_to": job_date_to,
        "sort_order": job_sort_order,
    }
    try:
        _require_csrf(request, csrf_token)
        archived = _archive_job(job_id)
        return _render_admin_jobs(
            request,
            message=f"Archived job #{archived['id']}.",
            job_page=int(jobs_state["job_page"]),
            job_page_size=int(jobs_state["job_page_size"]),
            job_filters=job_filters,
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_jobs(
                request,
                error=detail.get("message"),
                job_page=int(jobs_state["job_page"]),
                job_page_size=int(jobs_state["job_page_size"]),
                job_filters=job_filters,
            )
        return _render_admin_jobs(
            request,
            error=str(detail),
            job_page=int(jobs_state["job_page"]),
            job_page_size=int(jobs_state["job_page_size"]),
            job_filters=job_filters,
        )


@app.post("/ui/jobs/delete", response_class=HTMLResponse)
async def ui_purge_job_route(
    request: Request,
    csrf_token: str = Form(...),
    job_id: int = Form(...),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    job_query: str = Form(""),
    job_skill: str = Form(""),
    job_date_from: str = Form(""),
    job_date_to: str = Form(""),
    job_sort_order: str = Form("desc"),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
):
    jobs_state = _resolve_jobs_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
    )
    job_filters = {
        "query": job_query,
        "skill": job_skill,
        "date_from": job_date_from,
        "date_to": job_date_to,
        "sort_order": job_sort_order,
    }
    try:
        _require_csrf(request, csrf_token)
        _purge_job(job_id)
        return _render_admin_jobs(
            request,
            message=f"Purged job #{job_id}.",
            job_page=int(jobs_state["job_page"]),
            job_page_size=int(jobs_state["job_page_size"]),
            job_filters=job_filters,
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_admin_jobs(
                request,
                error=detail.get("message"),
                job_page=int(jobs_state["job_page"]),
                job_page_size=int(jobs_state["job_page_size"]),
                job_filters=job_filters,
            )
        return _render_admin_jobs(
            request,
            error=str(detail),
            job_page=int(jobs_state["job_page"]),
            job_page_size=int(jobs_state["job_page_size"]),
            job_filters=job_filters,
        )


@app.post("/ui/screenings/archive", response_class=HTMLResponse)
async def ui_archive_screening_route(
    request: Request,
    csrf_token: str = Form(...),
    screening_id: int = Form(...),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        archived = _archive_screening(screening_id)
        return _redirect_ui_get(
            request,
            "/ui/admin/screenings",
            params=_ui_state_redirect_params(
                ui_state,
                message=f"Archived screening job #{archived['id']}.",
            ),
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _redirect_ui_get(
                request,
                "/ui/admin/screenings",
                params=_ui_state_redirect_params(ui_state, error=detail.get("message")),
            )
        return _redirect_ui_get(
            request,
            "/ui/admin/screenings",
            params=_ui_state_redirect_params(ui_state, error=str(detail)),
        )


@app.post("/ui/screenings/delete", response_class=HTMLResponse)
async def ui_purge_screening_route(
    request: Request,
    csrf_token: str = Form(...),
    screening_id: int = Form(...),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        _purge_screening(screening_id)
        return _redirect_ui_get(
            request,
            "/ui/admin/screenings",
            params=_ui_state_redirect_params(
                ui_state,
                message=f"Purged screening job #{screening_id}.",
            ),
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _redirect_ui_get(
                request,
                "/ui/admin/screenings",
                params=_ui_state_redirect_params(ui_state, error=detail.get("message")),
            )
        return _redirect_ui_get(
            request,
            "/ui/admin/screenings",
            params=_ui_state_redirect_params(ui_state, error=str(detail)),
        )


@app.post("/ui/matches", response_class=HTMLResponse)
async def ui_create_match(
    request: Request,
    csrf_token: str = Form(...),
    job_id: int = Form(...),
    candidate_id: str = Form(""),
    candidate_ids: list[str] = Form([]),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        log_id = str(uuid.uuid4())
        submitted_candidate_ids = [value for value in candidate_ids if (value or "").strip()]
        if (candidate_id or "").strip():
            submitted_candidate_ids.append(candidate_id)
        screenings = await _create_screenings_batch(job_id, submitted_candidate_ids, None, log_id)
        focus_screening = screenings[0] if screenings else None
        message = (
            f"Queued screening job #{focus_screening['id']}"
            if len(screenings) == 1 and focus_screening
            else f"Queued {len(screenings)} screening job(s)."
        )
        return _redirect_ui_get(
            request,
            "/ui/admin/screenings",
            params={
                "message": message,
                "screening_id": focus_screening["id"] if focus_screening else None,
                "log_id": log_id,
            },
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(request, ui_state, error=detail.get("message"))
        return _render_ui_with_state(request, ui_state, error=str(detail))


@app.post("/ui/screenings/candidate-batch", response_class=HTMLResponse)
async def ui_create_candidate_screenings_batch(
    request: Request,
    csrf_token: str = Form(...),
    candidate_id: str = Form(...),
    job_ids: list[int] = Form([]),
    job_id: int | None = Form(None),
    idempotency_key_prefix: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        log_id = str(uuid.uuid4())
        submitted_job_ids = [value for value in job_ids if int(value) > 0]
        if job_id and int(job_id) > 0:
            submitted_job_ids.append(int(job_id))
        create_kwargs = {
            "candidate_id": candidate_id,
            "job_ids": submitted_job_ids,
            "idempotency_key_prefix": idempotency_key_prefix.strip() or None,
        }
        import inspect

        create_signature = inspect.signature(_create_screenings_for_candidate_jobs)
        if "log_id" in create_signature.parameters:
            screenings = await _create_screenings_for_candidate_jobs(
                **create_kwargs,
                log_id=log_id,
            )
        else:
            screenings = await _create_screenings_for_candidate_jobs(**create_kwargs)
        focus_screening = screenings[0] if screenings else None
        message = (
            f"Queued screening job #{focus_screening['id']}"
            if len(screenings) == 1 and focus_screening
            else f"Queued {len(screenings)} candidate-to-job screening(s)."
        )
        return _redirect_ui_get(
            request,
            "/ui/admin/screenings",
            params={
                "message": message,
                "screening_id": focus_screening["id"] if focus_screening else None,
            },
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(request, ui_state, error=detail.get("message"))
        return _render_ui_with_state(request, ui_state, error=str(detail))


@app.post("/ui/top-candidates", response_class=HTMLResponse)
async def ui_top_candidates(
    request: Request,
    csrf_token: str = Form(...),
    job_id: int = Form(...),
    limit: int = Form(TOP_CANDIDATES_DEFAULT_LIMIT),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    form_state = {"job_id": str(job_id), "limit": str(limit)}
    try:
        _require_csrf(request, csrf_token)
        principal = _require_role(request, ADMIN_ROLE)
        ranking = _rank_top_candidates_for_job(
            job_id=job_id,
            limit=limit,
            actor_user_id=(
                int(principal["user_id"])
                if principal.get("user_id") is not None
                else None
            ),
        )
        form_state["limit"] = str(ranking.get("limit", limit))
        return _render_ui_with_state(
            request,
            ui_state,
            message=f"Computed top {ranking.get('limit')} candidates for job #{job_id}.",
            top_candidates_result=ranking,
            top_candidates_form=form_state,
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(
                request,
                ui_state,
                error=detail.get("message"),
                top_candidates_form=form_state,
            )
        return _render_ui_with_state(
            request,
            ui_state,
            error=str(detail),
            top_candidates_form=form_state,
        )


@app.post("/ui/reviews/assign", response_class=HTMLResponse)
async def ui_assign_review(
    request: Request,
    csrf_token: str = Form(...),
    review_id: int = Form(...),
    assignee_user_id: int = Form(...),
    assignment_note: str = Form(""),
    expected_assignment_updated_at: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        principal = _require_admin_account_principal(request)
        assignment = _assign_review_to_admin(
            review_id=review_id,
            assignee_user_id=assignee_user_id,
            actor_user_id=int(principal["user_id"]),
            note=assignment_note,
            expected_assignment_updated_at=expected_assignment_updated_at,
        )
        assignee_email = assignment["assignment"].get("assignee_email")
        message = (
            f"Assigned review #{review_id} to {assignee_email}."
            if assignee_email
            else f"Assigned review #{review_id}."
        )
        return _render_ui_with_state(request, ui_state, message=message)
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(request, ui_state, error=detail.get("message"))
        return _render_ui_with_state(request, ui_state, error=str(detail))


@app.post("/ui/reviews/finalize", response_class=HTMLResponse)
async def ui_finalize_review(
    request: Request,
    csrf_token: str = Form(...),
    review_id: int = Form(...),
    final_action: str = Form(...),
    final_reason: str = Form(...),
    final_summary: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        approval_result = await api_admin_approve_level_2(
            request,
            review_id=review_id,
            payload=AdminReviewFinalizeRequest(
                action=final_action,
                reason=final_reason,
                summary=final_summary,
            ),
        )
        final_action_value = (
            approval_result.get("final_decision", {}).get("final_action")
            if isinstance(approval_result, dict)
            else ""
        )
        return _render_ui_with_state(
            request,
            ui_state,
            message=(
                f"Completed level-2 approval for review #{review_id}. "
                f"Final action: {final_action_value or 'UNKNOWN'}."
            ),
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(request, ui_state, error=detail.get("message"))
        return _render_ui_with_state(request, ui_state, error=str(detail))


@app.post("/ui/reviews/approve-level-1", response_class=HTMLResponse)
async def ui_approve_review_level_1(
    request: Request,
    csrf_token: str = Form(...),
    review_id: int = Form(...),
    level_1_notes: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        response_payload = await api_admin_approve_level_1(
            request,
            review_id=review_id,
            payload=AdminReviewApproveLevel1Request(notes=level_1_notes),
        )
        state = str(response_payload.get("approval_state") or APPROVAL_STATE_PENDING_2)
        return _render_ui_with_state(
            request,
            ui_state,
            message=f"Level-1 approval recorded for review #{review_id}. State: {state}.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(request, ui_state, error=detail.get("message"))
        return _render_ui_with_state(request, ui_state, error=str(detail))


@app.post("/ui/reviews/approve-level-2", response_class=HTMLResponse)
async def ui_approve_review_level_2(
    request: Request,
    csrf_token: str = Form(...),
    review_id: int = Form(...),
    final_action: str = Form(...),
    final_reason: str = Form(...),
    final_summary: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    return await ui_finalize_review(
        request=request,
        csrf_token=csrf_token,
        review_id=review_id,
        final_action=final_action,
        final_reason=final_reason,
        final_summary=final_summary,
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )


@app.post("/ui/reviews/override", response_class=HTMLResponse)
async def ui_review_override(
    request: Request,
    csrf_token: str = Form(...),
    review_id: int = Form(...),
    override_type: str = Form(...),
    override_notes: str = Form(...),
    evidence_refs: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    evidence_list = [item.strip() for item in (evidence_refs or "").split(",") if item.strip()]
    try:
        _require_csrf(request, csrf_token)
        await api_admin_override_review(
            request,
            review_id=review_id,
            payload=SharedOverrideRequest(
                override_type=override_type,
                override_notes=override_notes,
                evidence_refs=evidence_list,
            ),
        )
        return _render_ui_with_state(
            request,
            ui_state,
            message=f"Override recorded for review #{review_id}.",
        )
    except ValidationError:
        return _render_ui_with_state(
            request,
            ui_state,
            error="Override payload is invalid.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(request, ui_state, error=detail.get("message"))
        return _render_ui_with_state(request, ui_state, error=str(detail))


@app.post("/ui/reviews/report-bias", response_class=HTMLResponse)
async def ui_review_report_bias(
    request: Request,
    csrf_token: str = Form(...),
    review_id: int = Form(...),
    alleged_category: str = Form(...),
    notes: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        await api_admin_report_bias_incident(
            request,
            review_id=review_id,
            payload=SharedBiasIncidentRequest(
                alleged_category=alleged_category,
                notes=notes,
            ),
        )
        return _render_ui_with_state(
            request,
            ui_state,
            message=f"Bias incident reported for review #{review_id}.",
        )
    except ValidationError:
        return _render_ui_with_state(
            request,
            ui_state,
            error="Bias incident payload is invalid.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(request, ui_state, error=detail.get("message"))
        return _render_ui_with_state(request, ui_state, error=str(detail))


@app.post("/ui/reviews/false-negative-feedback", response_class=HTMLResponse)
async def ui_review_false_negative_feedback(
    request: Request,
    csrf_token: str = Form(...),
    review_id: int = Form(...),
    requirement_skill: str = Form(...),
    candidate_skill: str = Form(...),
    target_scope: str = Form("BOTH"),
    recommended_credit: float = Form(...),
    evidence_note: str = Form(...),
    outcome_action: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        resolved_outcome = str(outcome_action or "").strip().upper() or None
        payload = AdminFalseNegativeFeedbackRequest(
            requirement_skill=requirement_skill,
            candidate_skill=candidate_skill,
            target_scope=target_scope,
            recommended_credit=recommended_credit,
            evidence_note=evidence_note,
            outcome_action=resolved_outcome,
        )
        response_payload = await api_admin_record_false_negative_feedback(
            request=request,
            review_id=review_id,
            payload=payload,
        )
        tuning_summary = response_payload.get("tuning_summary", {}) if isinstance(response_payload, dict) else {}
        env_patch = tuning_summary.get("env_patch", {}) if isinstance(tuning_summary, dict) else {}
        return _render_ui_with_state(
            request,
            ui_state,
            message=(
                "Recorded false-negative feedback for review "
                f"#{review_id}. Suggested credits: matching={env_patch.get('MATCHING_TRANSFERABLE_CREDIT')} "
                f"auto-review={env_patch.get('AUTO_REVIEW_TRANSFERABLE_CREDIT')}."
            ),
        )
    except ValidationError:
        return _render_ui_with_state(
            request,
            ui_state,
            error="False-negative feedback payload is invalid.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(request, ui_state, error=detail.get("message"))
        return _render_ui_with_state(request, ui_state, error=str(detail))


@app.post("/ui/reviews/requirement-label", response_class=HTMLResponse)
async def ui_review_requirement_label(
    request: Request,
    csrf_token: str = Form(...),
    review_id: int = Form(...),
    requirement_skill: str = Form(...),
    requirement_label: str = Form(...),
    note: str = Form(""),
    job_page: int = Form(1),
    job_page_size: int = Form(10),
    candidate_page: int = Form(1),
    candidate_page_size: int = Form(10),
    screening_page: int = Form(1),
    screening_page_size: int = Form(10),
    review_page: int = Form(1),
    review_page_size: int = Form(10),
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        payload = AdminRequirementLabelRequest(
            requirement_skill=requirement_skill,
            label=str(requirement_label or "").strip().upper(),
            note=note,
        )
        response_payload = await api_admin_set_requirement_label(
            request=request,
            review_id=review_id,
            payload=payload,
        )
        latest = response_payload.get("requirement_label", {}) if isinstance(response_payload, dict) else {}
        return _render_ui_with_state(
            request,
            ui_state,
            message=(
                f"Requirement label saved for review #{review_id}: "
                f"{latest.get('requirement_skill', requirement_skill)} -> {latest.get('label', requirement_label)}."
            ),
        )
    except ValidationError:
        return _render_ui_with_state(
            request,
            ui_state,
            error="Requirement label payload is invalid.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(request, ui_state, error=detail.get("message"))
        return _render_ui_with_state(request, ui_state, error=str(detail))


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
    screening_cursor: str = Form(""),
    screening_cursor_stack: str = Form(""),
    review_cursor: str = Form(""),
    review_cursor_stack: str = Form(""),
    ui_page_mode: str = Form("dashboard"),
):
    ui_state = _resolve_ui_state(
        job_page=job_page,
        job_page_size=job_page_size,
        candidate_page=candidate_page,
        candidate_page_size=candidate_page_size,
        screening_page=screening_page,
        screening_page_size=screening_page_size,
        review_page=review_page,
        review_page_size=review_page_size,
        screening_cursor=screening_cursor,
        screening_cursor_stack=screening_cursor_stack,
        review_cursor=review_cursor,
        review_cursor_stack=review_cursor_stack,
        ui_page_mode=ui_page_mode,
    )
    try:
        _require_csrf(request, csrf_token)
        resolved = _resolve_review(review_id, reviewer_action, reviewer_id, reviewer_notes)
        return _render_ui_with_state(
            request,
            ui_state,
            message=f"Resolved review #{resolved['id']} with action {resolved['reviewer_action']}.",
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            return _render_ui_with_state(
                request,
                ui_state,
                error=detail.get("message"),
            )
        return _render_ui_with_state(
            request,
            ui_state,
            error=str(detail),
        )


@app.post("/api/auth/register")
@limiter.limit(os.getenv("RATE_LIMIT_AUTH_REGISTER", "15/minute"))
async def api_auth_register(request: Request, payload: AuthRegisterRequest):
    user = _register_account_user(payload)
    return {"user": user}


@app.post("/api/auth/login")
@limiter.limit(os.getenv("RATE_LIMIT_AUTH_LOGIN", "30/minute"))
async def api_auth_login(request: Request, payload: AuthLoginRequest):
    session = _login_account_user(payload, request)
    response = JSONResponse({"session": session, "user": session["user"]})
    if UI_ACCOUNT_AUTH_ENABLED:
        _set_ui_access_cookie(response, session["access_token"])
    return response


@app.post("/api/auth/refresh")
@limiter.limit(os.getenv("RATE_LIMIT_AUTH_REFRESH", "60/minute"))
async def api_auth_refresh(request: Request, payload: AuthRefreshRequest):
    session = _refresh_account_session(payload.refresh_token, request)
    response = JSONResponse({"session": session, "user": session["user"]})
    if UI_ACCOUNT_AUTH_ENABLED:
        _set_ui_access_cookie(response, session["access_token"])
    return response


@app.post("/api/auth/logout")
@limiter.limit(os.getenv("RATE_LIMIT_AUTH_LOGOUT", "60/minute"))
async def api_auth_logout(
    request: Request,
    payload: AuthLogoutRequest = Body(default_factory=AuthLogoutRequest),
):
    result = _logout_account_session(
        request,
        refresh_token=payload.refresh_token,
        all_sessions=bool(payload.all_sessions),
    )
    response = JSONResponse(result)
    if UI_ACCOUNT_AUTH_ENABLED:
        _clear_ui_access_cookie(response)
    return response


@app.get("/api/auth/me")
async def api_auth_me(request: Request):
    principal = _require_account_principal(request)
    user = get_user_by_id(int(principal["user_id"]))
    if not user:
        _http_error(404, "USER_NOT_FOUND", "User not found")
    return {"user": _public_user_payload(user)}


@app.get("/api/auth/sessions")
async def api_auth_sessions(
    request: Request,
    include_revoked: bool = Query(False),
):
    return _list_account_sessions(request, include_revoked=include_revoked)


@app.post("/api/auth/sessions/{session_id}/revoke")
@limiter.limit(os.getenv("RATE_LIMIT_AUTH_LOGOUT", "60/minute"))
async def api_auth_revoke_session(request: Request, session_id: str):
    return _revoke_account_session_by_id(request, session_id)


@app.post("/api/auth/password/update")
@limiter.limit(os.getenv("RATE_LIMIT_AUTH_LOGIN", "30/minute"))
async def api_auth_password_update(request: Request, payload: AuthPasswordUpdateRequest):
    result = _update_account_password(request, payload)
    response = JSONResponse(result)
    if UI_ACCOUNT_AUTH_ENABLED:
        _set_ui_access_cookie(response, result["session"]["access_token"])
    return response


@app.post("/api/ui/events")
@limiter.limit(os.getenv("RATE_LIMIT_UI_EVENTS", "120/minute"))
async def api_ui_events(request: Request, payload: UiEventBatchRequest):
    if not UI_TELEMETRY_ENABLED:
        return {"enabled": False, "accepted": 0}

    csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
    csrf_header = request.headers.get("X-CSRF-Token", "").strip()
    if not csrf_cookie:
        _http_error(403, "CSRF_FAILED", "Missing CSRF token")
    if not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
        _http_error(403, "CSRF_FAILED", "Invalid CSRF token")

    principal = _principal_from_request(request) or {}
    records: list[dict[str, Any]] = []
    for event in payload.events:
        records.append(
            _build_ui_event_record(
                event=event,
                principal=principal,
                request=request,
            )
        )
    accepted = create_ui_events(records)
    return {"enabled": True, "accepted": accepted}


@app.get("/api/admin/ui-analytics/funnels")
async def api_admin_ui_analytics_funnels(
    request: Request,
    days: int = Query(7, ge=1, le=30),
    route: str | None = Query(default=None, max_length=160),
    flow_id: str | None = Query(default=None, max_length=120),
    user_role: str | None = Query(default=None, max_length=20),
    steps: str = Query("deep_link_open,form_start,form_submit,task_completed"),
):
    _require_role(request, ADMIN_ROLE)
    normalized_role = str(user_role or "").strip().upper()
    if normalized_role and normalized_role not in UI_TELEMETRY_ALLOWED_ROLES:
        _http_error(400, "UI_ROLE_INVALID", "user_role filter is invalid")
    normalized_route = str(route or "").strip()
    if normalized_route and not normalized_route.startswith("/"):
        _http_error(400, "UI_ROUTE_INVALID", "route filter must start with '/'")

    start_at, end_at = _ui_analytics_window(days)
    step_list = [_sanitize_ui_event_text(part, max_length=60).lower() for part in steps.split(",")]
    step_list = [step for step in step_list if step in UI_TELEMETRY_ALLOWED_EVENTS]
    if not step_list:
        _http_error(400, "UI_STEPS_INVALID", "steps must contain at least one allowed event name")

    events = list_ui_events_window(
        start_at=start_at,
        end_at=end_at,
        route=normalized_route or None,
        flow_id=(flow_id or "").strip() or None,
        user_role=normalized_role or None,
        limit=20000,
    )
    totals = list_ui_event_totals_by_name(
        start_at=start_at,
        end_at=end_at,
        route=normalized_route or None,
        flow_id=(flow_id or "").strip() or None,
        user_role=normalized_role or None,
        limit=300,
    )
    funnel = _build_ui_funnel_metrics(events=events, steps=step_list)
    return {
        "window": {"start_at": start_at, "end_at": end_at, "days": days},
        "filters": {
            "route": normalized_route or None,
            "flow_id": (flow_id or "").strip() or None,
            "user_role": normalized_role or None,
        },
        "funnel": funnel,
        "event_totals": totals,
    }


@app.get("/api/admin/ui-analytics/paths")
async def api_admin_ui_analytics_paths(
    request: Request,
    days: int = Query(7, ge=1, le=30),
    route: str | None = Query(default=None, max_length=160),
    flow_id: str | None = Query(default=None, max_length=120),
    user_role: str | None = Query(default=None, max_length=20),
    limit: int = Query(10, ge=1, le=50),
):
    _require_role(request, ADMIN_ROLE)
    normalized_role = str(user_role or "").strip().upper()
    if normalized_role and normalized_role not in UI_TELEMETRY_ALLOWED_ROLES:
        _http_error(400, "UI_ROLE_INVALID", "user_role filter is invalid")
    normalized_route = str(route or "").strip()
    if normalized_route and not normalized_route.startswith("/"):
        _http_error(400, "UI_ROUTE_INVALID", "route filter must start with '/'")

    start_at, end_at = _ui_analytics_window(days)
    events = list_ui_events_window(
        start_at=start_at,
        end_at=end_at,
        route=normalized_route or None,
        flow_id=(flow_id or "").strip() or None,
        user_role=normalized_role or None,
        limit=25000,
    )
    paths = _build_ui_path_metrics(events=events, limit=limit)
    totals = list_ui_event_totals_by_name(
        start_at=start_at,
        end_at=end_at,
        route=normalized_route or None,
        flow_id=(flow_id or "").strip() or None,
        user_role=normalized_role or None,
        limit=400,
    )
    totals_map = {item["event_name"]: item["total"] for item in totals}
    friction = {
        "rage_click": int(totals_map.get("rage_click", 0)),
        "backtrack": int(totals_map.get("backtrack", 0)),
        "repeat_action": int(totals_map.get("repeat_action", 0)),
        "abandon_hint": int(totals_map.get("abandon_hint", 0)),
        "form_error": int(totals_map.get("form_error", 0)),
    }
    return {
        "window": {"start_at": start_at, "end_at": end_at, "days": days},
        "filters": {
            "route": normalized_route or None,
            "flow_id": (flow_id or "").strip() or None,
            "user_role": normalized_role or None,
        },
        "paths": paths,
        "friction_totals": friction,
    }


@app.get("/api/admin/ux/session-export")
async def api_admin_ux_session_export(
    request: Request,
    days: int = Query(7, ge=1, le=30),
    route: str | None = Query(default=None, max_length=160),
    flow_id: str | None = Query(default=None, max_length=120),
    user_role: str | None = Query(default=None, max_length=20),
):
    _require_role(request, ADMIN_ROLE)
    normalized_role = str(user_role or "").strip().upper()
    if normalized_role and normalized_role not in UI_TELEMETRY_ALLOWED_ROLES:
        _http_error(400, "UI_ROLE_INVALID", "user_role filter is invalid")
    normalized_route = str(route or "").strip()
    if normalized_route and not normalized_route.startswith("/"):
        _http_error(400, "UI_ROUTE_INVALID", "route filter must start with '/'")

    start_at, end_at = _ui_analytics_window(days)
    events = list_ui_events_window(
        start_at=start_at,
        end_at=end_at,
        route=normalized_route or None,
        flow_id=(flow_id or "").strip() or None,
        user_role=normalized_role or None,
        limit=25000,
    )
    sessions: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        session_id = str(event.get("session_id_hash") or "").strip()
        if session_id:
            sessions[session_id].append(event)

    session_export: list[dict[str, Any]] = []
    for session_id, session_events in sessions.items():
        ordered = sorted(
            session_events,
            key=lambda item: (_parse_iso_datetime_safe(item.get("occurred_at")), int(item.get("id") or 0)),
        )
        session_export.append(
            {
                "session_id_hash": session_id,
                "event_count": len(ordered),
                "events": [
                    {
                        "occurred_at": str(event.get("occurred_at") or ""),
                        "event_name": str(event.get("event_name") or ""),
                        "route": str(event.get("route") or ""),
                        "step_id": str(event.get("step_id") or ""),
                        "user_role": str(event.get("user_role") or ""),
                        "device_class": str(event.get("device_class") or ""),
                    }
                    for event in ordered
                ],
            }
        )
    return {
        "window": {"start_at": start_at, "end_at": end_at, "days": days},
        "session_count": len(session_export),
        "event_count": len(events),
        "sessions": session_export,
    }


# ---------------------------------------------------------------------------
# Backlog item API
# ---------------------------------------------------------------------------


@app.get("/api/admin/ux/backlog")
async def api_admin_ux_backlog_list(request: Request):
    _require_role(request, ADMIN_ROLE)
    status = str(request.query_params.get("status", "open")).strip() or "open"
    items = list_ui_backlog_items(status=status)
    return {"items": items, "count": len(items), "status_filter": status}


@app.post("/api/admin/ux/backlog", status_code=201)
async def api_admin_ux_backlog_create(request: Request):
    _require_role(request, ADMIN_ROLE)
    body = await request.json()
    item_id = str(body.get("item_id") or "").strip()
    title = str(body.get("title") or "").strip()
    if not item_id:
        return JSONResponse({"error": "item_id is required"}, status_code=400)
    item = create_ui_backlog_item(
        item_id=item_id,
        title=title,
        problem_statement=str(body.get("problem_statement") or ""),
        root_cause=str(body.get("root_cause") or ""),
        proposed_change=str(body.get("proposed_change") or ""),
        success_metric=str(body.get("success_metric") or ""),
        test_selector=str(body.get("test_selector") or ""),
        evidence=str(body.get("evidence") or ""),
        impact=str(body.get("impact") or "med"),
        frequency=str(body.get("frequency") or "med"),
        effort=str(body.get("effort") or "med"),
        risk=str(body.get("risk") or "low"),
        confidence=str(body.get("confidence") or "med"),
        priority_score=int(body.get("priority_score") or 0),
        created_by="admin",
    )
    return JSONResponse(item, status_code=201)


@app.patch("/api/admin/ux/backlog/{item_id}")
async def api_admin_ux_backlog_patch(request: Request, item_id: str):
    _require_role(request, ADMIN_ROLE)
    body = await request.json()
    updated = update_ui_backlog_item(item_id, **body)
    if updated is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return updated


@app.delete("/api/admin/ux/backlog/{item_id}")
async def api_admin_ux_backlog_delete(request: Request, item_id: str):
    _require_role(request, ADMIN_ROLE)
    existing = get_ui_backlog_item(item_id)
    if existing is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    delete_ui_backlog_item(item_id)
    item = get_ui_backlog_item(item_id)
    return item


@app.get("/api/admin/health")
async def api_admin_health(request: Request):
    _require_role(request, ADMIN_ROLE)
    principal = _principal_from_request(request) or {}
    return {"status": "ok", "role": ADMIN_ROLE, "auth_source": principal.get("auth_source")}


@app.get("/api/candidate/health")
async def api_candidate_health(request: Request):
    context = _candidate_context(request)
    principal = _principal_from_request(request) or {}
    return {
        "status": "ok",
        "role": CANDIDATE_ROLE,
        "auth_source": principal.get("auth_source"),
        "candidate_id": context["candidate_id"],
    }


@app.get("/api/candidate/me")
async def api_candidate_me(request: Request):
    principal = _require_role(request, CANDIDATE_ROLE)
    user = get_user_by_id(int(principal["user_id"]))
    if not user:
        _http_error(404, "USER_NOT_FOUND", "User not found")
    return {"user": _public_user_payload(user)}


@app.get("/api/candidate/jobs")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_candidate_jobs(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    context = _candidate_context(request)
    candidate_id = context["candidate_id"]
    total = count_open_jobs()
    jobs = list_open_jobs_for_candidate_paginated(candidate_id, page, page_size)
    items = [
        {
            "id": int(job["id"]),
            "job_public_id": job.get("public_id"),
            "title": job["title"],
            "description": job["description"],
            "mandatory_skills": job.get("mandatory_skills", []),
            "preferred_skills": job.get("preferred_skills", []),
            "created_at": job["created_at"],
            "has_applied": bool(job.get("has_applied")),
            "applicant_count": count_job_applications(int(job["id"])),
        }
        for job in jobs
    ]
    return _paginate(items, page, page_size, total)


@app.post("/api/candidate/applications")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_candidate_create_application(request: Request, payload: CandidateApplicationCreateRequest):
    context = _candidate_context(request)
    application = _create_candidate_application_or_error(
        context["candidate_id"],
        payload.job_id,
        mode=APPLICATION_MODE_MANUAL,
    )
    return {"application": application}


@app.get("/api/candidate/applications")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_candidate_list_applications(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    status: str | None = Query(None),
    mode: str | None = Query(None),
    job_id: str | None = Query(None),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    sort_order: str = Query("desc"),
):
    context = _candidate_context(request)
    candidate_id = context["candidate_id"]
    normalized_status = _normalize_application_status_filter(status)
    normalized_mode = _normalize_application_mode_filter(mode)
    resolved_job_id = int(_resolve_job_record(job_id)["id"]) if job_id else None
    normalized_date_from = _normalize_date_filter(date_from, name="date_from")
    normalized_date_to_exclusive = _normalize_date_filter(date_to, name="date_to", end_exclusive=True)
    resolved_sort_order = _normalize_sort_order(sort_order)
    if (
        normalized_date_from
        and normalized_date_to_exclusive
        and normalized_date_from >= normalized_date_to_exclusive
    ):
        _http_error(400, "APPLICATION_DATE_RANGE_INVALID", "date_from must be on or before date_to")

    total = count_candidate_applications(
        candidate_id,
        status=normalized_status,
        mode=normalized_mode,
        job_id=resolved_job_id,
        created_at_from=normalized_date_from,
        created_at_to_exclusive=normalized_date_to_exclusive,
    )
    items = list_candidate_applications_paginated(
        candidate_id,
        page,
        page_size,
        status=normalized_status,
        mode=normalized_mode,
        job_id=resolved_job_id,
        created_at_from=normalized_date_from,
        created_at_to_exclusive=normalized_date_to_exclusive,
        sort_order=resolved_sort_order,
    )
    payload = _paginate(items, page, page_size, total)
    payload["filters"] = {
        "status": normalized_status,
        "mode": normalized_mode,
        "job_id": resolved_job_id,
        "date_from": date_from,
        "date_to": date_to,
        "sort_order": resolved_sort_order,
    }
    return payload


@app.post("/api/candidate/applications/{application_id}/appeal")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_candidate_appeal_application(
    request: Request,
    application_id: int,
    payload: SharedAppealRequest,
):
    context = _candidate_context(request)
    candidate_id = str(context["candidate_id"])

    application = get_application_by_id(application_id)
    if not application:
        _http_error(404, "APPLICATION_NOT_FOUND", "Application not found")
    if str(application.get("candidate_id")) != candidate_id:
        _http_error(403, "APPLICATION_FORBIDDEN", "Application does not belong to current candidate")

    addendum_type = _normalize_appeal_addendum_type(payload.addendum_type)
    addendum = _normalize_appeal_addendum(payload.addendum)

    decision_at_raw = str(application.get("updated_at") or application.get("created_at") or "")
    try:
        decision_at = datetime.fromisoformat(decision_at_raw)
    except ValueError:
        decision_at = datetime.now(timezone.utc)
    if decision_at.tzinfo is None:
        decision_at = decision_at.replace(tzinfo=timezone.utc)
    window_expires_at = (decision_at + timedelta(days=APPEAL_WINDOW_DAYS)).isoformat()
    if datetime.now(timezone.utc) > datetime.fromisoformat(window_expires_at):
        _http_error(409, "APPEAL_WINDOW_EXPIRED", "Appeal window has expired")

    rerun_package_id: str | None = None
    rerun_error: str | None = None
    original_package_id = str(application.get("decision_package_id") or "").strip()
    if original_package_id:
        existing_package = get_recommendation_package(original_package_id)
        if existing_package:
            job = get_job(int(application["job_id"]), include_archived=True)
            candidate = get_candidate(candidate_id, include_archived=True)
            if job and candidate:
                try:
                    eval_payload = {
                        "job_package": {
                            "job_id": int(job["id"]),
                            "job_family": str(job.get("title") or "general"),
                            "stage": "APPLICATION",
                            "requirements": dict(job.get("structured_requirements") or {}),
                            "role_success_profile": {
                                "mandatory_skills": list(job.get("mandatory_skills") or []),
                                "preferred_skills": list(job.get("preferred_skills") or []),
                            },
                            "created_at": str(job.get("created_at") or datetime.now(timezone.utc).isoformat()),
                        },
                        "candidate_package": {
                            "candidate_id": candidate_id,
                            "resume_artifacts": [
                                {
                                    "source_type": str(candidate.get("source_type") or "account"),
                                    "text": str(candidate.get("extracted_text") or ""),
                                }
                            ],
                            "portfolio_links": [],
                            "application_metadata": {
                                "appeal_application_id": int(application_id),
                                "appeal_addendum_type": addendum_type,
                            },
                            "stage_inputs": {"appeal_addendum": addendum},
                        },
                        "deliberation_inputs": {
                            "stage_reviews": {},
                            "matching_score": {},
                            "fairness_audit": {},
                            "explanation": {},
                        },
                    }
                    rerun_response = await post_json(
                        SSE_EVALUATE_V2_URL,
                        eval_payload,
                        include_internal_auth=True,
                    )
                    package_payload = dict(rerun_response.get("package") or {})
                    rerun_package_id = str(package_payload.get("package_id") or "").strip() or None
                    verify_errors = []
                    if str(package_payload.get("decision") or "").strip().upper() not in REVIEW_ALLOWED_ACTIONS:
                        verify_errors.append("decision is invalid")
                    if not isinstance(package_payload.get("deliberation_v2"), dict):
                        verify_errors.append("deliberation_v2 is required")
                    if rerun_package_id:
                        create_recommendation_package(
                            package_id=rerun_package_id,
                            review_id=int(existing_package["review_id"]),
                            screening_id=int(existing_package["screening_id"]),
                            job_id=int(existing_package["job_id"]),
                            candidate_id=str(existing_package["candidate_id"]),
                            sse_version="2.0.0",
                            package=package_payload,
                            verification_status=(
                                RECOMMENDATION_STATUS_TRUSTED if not verify_errors else RECOMMENDATION_STATUS_UNTRUSTED
                            ),
                            verification_errors=verify_errors,
                        )
                except Exception as exc:
                    rerun_error = str(exc)

    appeal = create_appeal(
        application_id=int(application_id),
        candidate_id=candidate_id,
        job_id=int(application["job_id"]),
        addendum_type=addendum_type,
        addendum=addendum,
        window_expires_at=window_expires_at,
        status="SUBMITTED",
        rerun_package_id=rerun_package_id,
    )
    update_application_status(
        int(application_id),
        status=ApplicationStatus.APPEAL_SUBMITTED.value,
        decision_reason="Appeal submitted for reconsideration.",
    )
    append_audit_chain_event(
        event_id=f"appeal-{appeal['id']}",
        event_type="APPEAL_SUBMITTED",
        payload={
            "application_id": int(application_id),
            "candidate_id": candidate_id,
            "job_id": int(application["job_id"]),
            "appeal_id": int(appeal["id"]),
            "rerun_package_id": rerun_package_id,
        },
    )
    return {
        "appeal": appeal,
        "rerun_package_id": rerun_package_id,
        "rerun_error": rerun_error,
    }


@app.post("/api/candidate/auto-review")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_candidate_auto_review_create(request: Request, payload: CandidateAutoReviewCreateRequest):
    context = _candidate_context(request)
    run_payload = _create_candidate_auto_review_run(
        context["candidate_id"],
        payload.resume_text,
    )
    run_payload["candidate_auto_review_run_total"] = count_auto_match_runs_for_candidate(context["candidate_id"])
    return run_payload


@app.post("/api/candidate/auto-review/{run_id}/decision")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_candidate_auto_review_decision(
    request: Request,
    run_id: int,
    payload: CandidateAutoReviewDecisionRequest,
):
    context = _candidate_context(request)
    result = _resolve_candidate_auto_review_decision(
        candidate_id=context["candidate_id"],
        user_id=int(context["principal"]["user_id"]),
        run_id=run_id,
        decision=payload.decision,
    )
    result["candidate_auto_review_run_total"] = count_auto_match_runs_for_candidate(context["candidate_id"])
    return result


@app.post("/api/candidate/auto-review/{run_id}/decision/per-job")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_candidate_auto_review_per_job_decision(
    request: Request,
    run_id: int,
    payload: Dict[str, Any] = Body(...),
):
    _require_candidate_per_job_ai_decision_enabled()
    context = _candidate_context(request)
    parsed_payload = _validate_candidate_auto_review_per_job_payload(payload)
    result = _resolve_candidate_auto_review_per_job_decision(
        candidate_id=context["candidate_id"],
        user_id=int(context["principal"]["user_id"]),
        run_id=run_id,
        selections=parsed_payload.selections,
        require_complete_selection=parsed_payload.require_complete_selection,
    )
    result["candidate_auto_review_run_total"] = count_auto_match_runs_for_candidate(context["candidate_id"])
    return result


def _deprecated_contract_alias_payload(
    payload: dict[str, object],
    *,
    alias_path: str,
    canonical_path: str,
    milestone: str,
) -> dict[str, object]:
    aliased = dict(payload)
    aliased["deprecated"] = True
    aliased["alias_path"] = alias_path
    aliased["canonical_path"] = canonical_path
    aliased["milestone"] = milestone
    aliased["tasks"] = list(payload.get("checks") or [])
    return aliased


@app.get("/api/admin/contracts/foundation")
async def api_admin_contract_foundation(request: Request):
    _require_role(request, ADMIN_ROLE)
    return evaluate_foundation_contract(app)


@app.get("/api/admin/contracts/candidate-workflows")
async def api_admin_contract_candidate_workflows(request: Request):
    _require_role(request, ADMIN_ROLE)
    return evaluate_candidate_workflows_contract(app)


@app.get("/api/admin/contracts/admin-operations")
async def api_admin_contract_admin_operations(request: Request):
    _require_role(request, ADMIN_ROLE)
    return evaluate_admin_operations_contract(app)


@app.get("/api/admin/contracts/decision-intelligence")
async def api_admin_contract_decision_intelligence(request: Request):
    _require_role(request, ADMIN_ROLE)
    return evaluate_decision_intelligence_contract(app)


@app.get("/api/admin/parity/milestone-2")
async def api_admin_parity_milestone_2(request: Request):
    _require_role(request, ADMIN_ROLE)
    return _deprecated_contract_alias_payload(
        evaluate_candidate_workflows_contract(app),
        alias_path="/api/admin/parity/milestone-2",
        canonical_path="/api/admin/contracts/candidate-workflows",
        milestone="2",
    )


@app.get("/api/admin/parity/milestone-3")
async def api_admin_parity_milestone_3(request: Request):
    _require_role(request, ADMIN_ROLE)
    return _deprecated_contract_alias_payload(
        evaluate_admin_operations_contract(app),
        alias_path="/api/admin/parity/milestone-3",
        canonical_path="/api/admin/contracts/admin-operations",
        milestone="3",
    )


@app.get("/api/admin/parity/milestone-4")
async def api_admin_parity_milestone_4(request: Request):
    _require_role(request, ADMIN_ROLE)
    return _deprecated_contract_alias_payload(
        evaluate_decision_intelligence_contract(app),
        alias_path="/api/admin/parity/milestone-4",
        canonical_path="/api/admin/contracts/decision-intelligence",
        milestone="4",
    )


@app.get("/api/admin/parity/milestone-1")
async def api_admin_parity_milestone_1(request: Request):
    _require_role(request, ADMIN_ROLE)
    return _deprecated_contract_alias_payload(
        evaluate_foundation_contract(app),
        alias_path="/api/admin/parity/milestone-1",
        canonical_path="/api/admin/contracts/foundation",
        milestone="1",
    )


@app.get("/api/admin/jobs")
async def api_admin_list_jobs(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    include_archived: bool = Query(False),
):
    _require_role(request, ADMIN_ROLE)
    return await api_list_jobs(page=page, page_size=page_size, include_archived=include_archived)


@app.get("/api/admin/jobs/{job_id}/applications")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_job_applications(
    request: Request,
    job_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    status: str | None = Query(None),
    sort_order: str = Query("desc"),
):
    _require_role(request, ADMIN_ROLE)
    job = _resolve_job_record(job_id, include_archived=True)
    job_id_int = int(job["id"])

    normalized_status = _normalize_application_status_filter(status)
    resolved_sort_order = _normalize_sort_order(sort_order)
    total = count_job_applications(job_id_int, status=normalized_status)
    items = list_job_applications_paginated(
        job_id_int,
        page,
        page_size,
        status=normalized_status,
        sort_order=resolved_sort_order,
    )
    payload = _paginate(items, page, page_size, total)
    payload["job"] = {
        "id": int(job["id"]),
        "job_public_id": job.get("public_id"),
        "title": job["title"],
        "closed_at": job.get("closed_at"),
        "closure_review_id": job.get("closure_review_id"),
    }
    payload["filters"] = {
        "status": normalized_status,
        "sort_order": resolved_sort_order,
    }
    return payload


@app.get("/api/admin/jobs/{job_id}/top-candidates")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_top_candidates_for_job(
    request: Request,
    job_id: str,
    limit: int = Query(TOP_CANDIDATES_DEFAULT_LIMIT),
):
    principal = _require_role(request, ADMIN_ROLE)
    resolved_job = _resolve_job_record(job_id, include_archived=True)
    job_id_int = int(resolved_job["id"])
    mode = "error"
    started = time.perf_counter()
    try:
        payload = _rank_top_candidates_for_job(
            job_id=job_id_int,
            limit=limit,
            actor_user_id=(
                int(principal["user_id"])
                if principal.get("user_id") is not None
                else None
            ),
        )
        snapshot = payload.get("snapshot") if isinstance(payload, dict) else None
        if isinstance(snapshot, dict):
            if bool(snapshot.get("watermark_hit")):
                mode = "watermark_hit"
            elif bool(snapshot.get("cache_hit")):
                mode = "snapshot_hit"
            else:
                mode = "computed"
        else:
            mode = "computed"
        return payload
    finally:
        LATENCY_COLLECTOR.record(
            "GET /api/admin/jobs/{job_id}/top-candidates",
            mode,
            (time.perf_counter() - started) * 1000.0,
        )


@app.post("/api/admin/jobs")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_create_job(request: Request, payload: JobCreateRequest):
    _require_role(request, ADMIN_ROLE)
    return await api_create_job(request=request, payload=payload)


@app.get("/api/admin/jobs/generation-jobs")
async def api_admin_list_job_generation_jobs(
    request: Request,
    limit: int = Query(JOB_GENERATION_JOBS_DEFAULT_LIMIT, ge=1, le=50),
    status: str | None = Query(None),
):
    _require_role(request, ADMIN_ROLE)
    statuses: list[str] = []
    if status:
        statuses = [part.strip().upper() for part in status.split(",") if part.strip()]
    jobs = list_job_generation_jobs(limit=limit, statuses=statuses or None)
    items = [_job_generation_job_response(job) for job in jobs]
    active_count = sum(1 for item in items if bool(item.get("is_active")))
    return {
        "count": len(items),
        "limit": int(limit),
        "active_count": active_count,
        "items": items,
    }


@app.get("/api/admin/jobs/generation-jobs/{job_id}")
async def api_admin_get_job_generation_job(request: Request, job_id: str):
    _require_role(request, ADMIN_ROLE)
    job = _resolve_job_generation_job_record(job_id)
    return _job_generation_job_response(job)


@app.post("/api/admin/jobs/generation-jobs/{job_id}/cancel")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_cancel_job_generation_job(request: Request, job_id: str):
    _require_role(request, ADMIN_ROLE)
    job = _resolve_job_generation_job_record(job_id)
    job_id_int = int(job["id"])
    if cancel_job_generation_job(job_id_int, "Cancelled by admin API request."):
        updated = get_job_generation_job(job_id_int) or job
        return _job_generation_job_response(updated)

    current = get_job_generation_job(job_id_int) or job
    status = str(current.get("status") or "").strip().upper()
    if status == JOB_GENERATION_JOB_STATUS_CANCELLED:
        return _job_generation_job_response(current)
    _http_error(
        409,
        "JOB_GENERATION_JOB_NOT_CANCELLABLE",
        f"Job generation job is already {status} and cannot be cancelled.",
    )


@app.get("/api/admin/candidates")
async def api_admin_list_candidates(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    include_archived: bool = Query(False),
):
    _require_role(request, ADMIN_ROLE)
    return await api_list_candidates(page=page, page_size=page_size, include_archived=include_archived)


@app.get("/api/admin/candidates/generation-jobs")
async def api_admin_list_candidate_generation_jobs(
    request: Request,
    limit: int = Query(CANDIDATE_GENERATION_JOBS_DEFAULT_LIMIT, ge=1, le=50),
    status: str | None = Query(None),
):
    _require_role(request, ADMIN_ROLE)
    statuses: list[str] = []
    if status:
        statuses = [part.strip().upper() for part in status.split(",") if part.strip()]
    jobs = list_candidate_generation_jobs(limit=limit, statuses=statuses or None)
    items = [_candidate_generation_job_response(job) for job in jobs]
    active_count = sum(1 for item in items if bool(item.get("is_active")))
    return {
        "count": len(items),
        "limit": int(limit),
        "active_count": active_count,
        "items": items,
    }


@app.get("/api/admin/candidates/generation-jobs/{job_id}")
async def api_admin_get_candidate_generation_job(request: Request, job_id: str):
    _require_role(request, ADMIN_ROLE)
    job = _resolve_candidate_generation_job_record(job_id)
    return _candidate_generation_job_response(job)


@app.post("/api/admin/candidates/generation-jobs/{job_id}/cancel")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_cancel_candidate_generation_job(request: Request, job_id: str):
    _require_role(request, ADMIN_ROLE)
    job = _resolve_candidate_generation_job_record(job_id)
    job_id_int = int(job["id"])
    if cancel_candidate_generation_job(job_id_int, "Cancelled by admin API request."):
        updated = get_candidate_generation_job(job_id_int) or job
        return _candidate_generation_job_response(updated)

    current = get_candidate_generation_job(job_id_int) or job
    status = str(current.get("status") or "").strip().upper()
    if status == CANDIDATE_GENERATION_JOB_STATUS_CANCELLED:
        return _candidate_generation_job_response(current)
    _http_error(
        409,
        "CANDIDATE_GENERATION_JOB_NOT_CANCELLABLE",
        f"Candidate generation job is already {status} and cannot be cancelled.",
    )


@app.post("/api/admin/reviews/assign-bulk")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_assign_reviews_bulk(
    request: Request,
    payload: AdminReviewAssignBulkRequest,
):
    principal = _require_admin_account_principal(request)
    actor_user_id = int(principal["user_id"])
    review_ids = _normalize_review_ids(payload.review_ids)
    normalized_note = _normalize_assignment_note(payload.note)
    version_map = _normalize_assignment_version_map(payload.expected_assignment_updated_at_by_review)

    results: list[Dict[str, Any]] = []
    for review_id in review_ids:
        assigned = _assign_review_to_admin(
            review_id=review_id,
            assignee_user_id=payload.assignee_user_id,
            actor_user_id=actor_user_id,
            note=normalized_note,
            expected_assignment_updated_at=version_map.get(review_id),
        )
        results.append(assigned)
    return {
        "count": len(results),
        "items": results,
    }


@app.post("/api/admin/reviews/{review_id}/assign")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_assign_review(
    request: Request,
    review_id: str,
    payload: AdminReviewAssignRequest,
):
    principal = _require_admin_account_principal(request)
    review_id_int = int(_resolve_review_record(review_id)["id"])
    assigned = _assign_review_to_admin(
        review_id=review_id_int,
        assignee_user_id=payload.assignee_user_id,
        actor_user_id=int(principal["user_id"]),
        note=payload.note,
        expected_assignment_updated_at=payload.expected_assignment_updated_at,
    )
    return assigned


@app.post("/api/admin/recommendations/verify")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_verify_recommendation(
    request: Request,
):
    del request
    _http_error(
        410,
        "SIGNED_VERIFICATION_RETIRED",
        "Signed recommendation verification is retired. Use verifier audit records and timeline inspection.",
    )


@app.get("/api/admin/reviews/{review_id}/assignment-events")
async def api_admin_review_assignment_events(
    request: Request,
    review_id: str,
    limit: int = Query(20, ge=1, le=100),
):
    _require_role(request, ADMIN_ROLE)
    review = _resolve_review_record(review_id)
    review_id_int = int(review["id"])
    return {
        "review_id": review_id_int,
        "review_public_id": review.get("public_id"),
        "items": list_review_assignment_events(review_id_int, limit=limit),
    }


@app.post("/api/admin/reviews/{review_id}/approve-level-1")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_approve_level_1(
    request: Request,
    review_id: str,
    payload: AdminReviewApproveLevel1Request,
):
    principal = _require_admin_account_principal(request)
    review = _resolve_review_record(review_id)
    review_id_int = int(review["id"])
    if review["status"] != "OPEN":
        _http_error(409, "REVIEW_ALREADY_RESOLVED", "Review case is already resolved")
    if get_final_decision_by_review_id(review_id_int):
        _http_error(409, "FINAL_DECISION_EXISTS", "Final decision already recorded")

    package = _recommendation_for_review_or_error(review_id_int)
    notes = _normalize_assignment_note(payload.notes)
    try:
        approval = create_review_approval(
            review_id=review_id_int,
            level=1,
            admin_user_id=int(principal["user_id"]),
            notes=notes,
        )
    except sqlite3.IntegrityError:
        _http_error(409, "APPROVAL_CONFLICT", "Level-1 approval already exists for this review/admin")

    append_audit_chain_event(
        event_id=f"approval1-{review_id_int}-{approval['id']}",
        event_type="REVIEW_APPROVAL_LEVEL_1",
        payload={
            "review_id": review_id_int,
            "approval_id": int(approval["id"]),
            "admin_user_id": int(principal["user_id"]),
            "package_id": package.get("package_id"),
        },
    )
    return {
        "review_id": review_id_int,
        "review_public_id": review.get("public_id"),
        "approval": approval,
        "approval_state": _approval_state_for_review(review_id_int),
        "approvals": list_review_approvals(review_id_int),
    }


@app.post("/api/admin/reviews/{review_id}/approve-level-2")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_approve_level_2(
    request: Request,
    review_id: str,
    payload: AdminReviewFinalizeRequest,
):
    principal = _require_admin_account_principal(request)
    actor_user_id = int(principal["user_id"])
    actor = get_user_by_id(actor_user_id)
    if not actor:
        _http_error(404, "USER_NOT_FOUND", "User not found")

    review = _resolve_review_record(review_id)
    review_id_int = int(review["id"])
    if review["status"] != "OPEN":
        _http_error(409, "REVIEW_ALREADY_RESOLVED", "Review case is already resolved")
    if get_final_decision_by_review_id(review_id_int):
        _http_error(409, "FINAL_DECISION_EXISTS", "Final decision already recorded")

    package = _recommendation_for_review_or_error(review_id_int)
    approvals = list_review_approvals(review_id_int)
    approval_level_1 = next((item for item in approvals if int(item.get("level") or 0) == 1), None)
    if not approval_level_1:
        _http_error(409, "APPROVAL_LEVEL_1_REQUIRED", "Level-1 approval is required before level-2.")
    if int(approval_level_1["admin_user_id"]) == actor_user_id:
        _http_error(
            409,
            "SEPARATION_OF_DUTIES_VIOLATION",
            "Level-1 and level-2 approvers must be different admins.",
        )

    job = get_job(int(review["job_id"]), include_archived=True)
    if not job:
        _http_error(404, "JOB_NOT_FOUND", "Job not found")
    created_by_user_id = job.get("created_by_user_id")
    if created_by_user_id is not None and int(created_by_user_id) == actor_user_id:
        _http_error(
            409,
            "SEPARATION_OF_DUTIES_VIOLATION",
            "Job requirement author cannot approve closure.",
        )

    normalized_action = _normalize_review_action(payload.action)
    normalized_reason = _normalize_final_reason(payload.reason)
    level_2_notes = _approval_notes_for_action(normalized_action, normalized_reason)
    try:
        approval_level_2 = create_review_approval(
            review_id=review_id_int,
            level=2,
            admin_user_id=actor_user_id,
            notes=level_2_notes,
        )
    except sqlite3.IntegrityError:
        _http_error(409, "APPROVAL_CONFLICT", "Level-2 approval already exists for this review/admin")

    finalized = await _finalize_review(
        review_id=review_id_int,
        actor_user_id=actor_user_id,
        actor_email=str(actor["email"]),
        action=normalized_action,
        reason=normalized_reason,
        summary=payload.summary,
        require_assignment=False,
    )
    final_decision = finalized.get("final_decision", {}) if isinstance(finalized, dict) else {}

    selected_candidate_id = str(review["candidate_id"]) if normalized_action == "ACCEPT" else None
    selected_status = ApplicationStatus.ADVANCED.value
    other_status = ApplicationStatus.REJECTED.value
    update_applications_for_job_status(
        int(review["job_id"]),
        selected_candidate_id=selected_candidate_id,
        selected_status=selected_status,
        other_status=other_status,
        decision_reason=normalized_reason,
        decision_package_id=str(package.get("package_id") or ""),
    )

    closed_job = close_job(
        job_id=int(review["job_id"]),
        closure_review_id=review_id_int,
        closed_by_user_id=actor_user_id,
    )
    if not closed_job:
        _http_error(409, "JOB_CLOSURE_FAILED", "Unable to close job")

    closure_event = create_job_closure_event(
        job_id=int(review["job_id"]),
        closure_review_id=review_id_int,
        closed_by_user_id=actor_user_id,
        trigger_type="APPROVAL_LEVEL_2",
        notification_result={
            "candidate_status_updates": "completed",
            "admin_notified": True,
            "candidate_notified": True,
            "final_action": normalized_action,
        },
    )

    append_audit_chain_event(
        event_id=f"approval2-{review_id_int}-{approval_level_2['id']}",
        event_type="REVIEW_APPROVAL_LEVEL_2",
        payload={
            "review_id": review_id_int,
            "approval_id": int(approval_level_2["id"]),
            "admin_user_id": actor_user_id,
            "final_action": normalized_action,
            "closure_event_id": int(closure_event["id"]),
            "package_id": package.get("package_id"),
        },
    )
    return {
        "review_id": review_id_int,
        "review_public_id": review.get("public_id"),
        "approval_state": _approval_state_for_review(review_id_int),
        "approvals": list_review_approvals(review_id_int),
        "final_decision": final_decision,
        "closure_event": closure_event,
        "job": {
            "id": int(closed_job["id"]),
            "job_public_id": closed_job.get("public_id"),
            "closed_at": closed_job.get("closed_at"),
            "closed_by_user_id": closed_job.get("closed_by_user_id"),
            "closure_review_id": closed_job.get("closure_review_id"),
        },
    }


@app.post("/api/admin/reviews/{review_id}/override")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_override_review(
    request: Request,
    review_id: str,
    payload: SharedOverrideRequest,
):
    principal = _require_admin_account_principal(request)
    review = _resolve_review_record(review_id)
    review_id_int = int(review["id"])

    override_type = str(payload.override_type.value if hasattr(payload.override_type, "value") else payload.override_type)
    if override_type not in OVERRIDE_TYPES:
        _http_error(400, "OVERRIDE_TYPE_INVALID", "override_type is invalid")
    notes = _normalize_override_notes(payload.override_notes)
    evidence_refs = [item.strip() for item in payload.evidence_refs if item and item.strip()]
    if not evidence_refs and "HUMAN_JUDGMENT:" not in notes.upper():
        _http_error(
            400,
            "OVERRIDE_EVIDENCE_REQUIRED",
            "Override requires evidence_refs or HUMAN_JUDGMENT:<reason_code> in notes.",
        )

    if override_type == "EMERGENCY_OVERRIDE":
        approvals = list_review_approvals(review_id_int)
        unique_admins = {int(item["admin_user_id"]) for item in approvals}
        if len(unique_admins) < 2:
            _http_error(409, "EMERGENCY_OVERRIDE_REQUIRES_TWO_APPROVALS", "Emergency override requires prior dual approvals.")
        if int(principal["user_id"]) in unique_admins:
            _http_error(409, "EMERGENCY_OVERRIDE_REQUIRES_THIRD_ADMIN", "Emergency override must be approved by a third admin.")

    override = create_review_override(
        review_id=review_id_int,
        override_type=override_type,
        override_notes=notes,
        evidence_refs=evidence_refs,
        actor_user_id=int(principal["user_id"]),
    )
    append_audit_chain_event(
        event_id=f"override-{review_id_int}-{override['id']}",
        event_type="REVIEW_OVERRIDE",
        payload={
            "review_id": review_id_int,
            "override_id": int(override["id"]),
            "override_type": override_type,
            "actor_user_id": int(principal["user_id"]),
        },
    )
    return {
        "review_id": review_id_int,
        "review_public_id": review.get("public_id"),
        "override": override,
    }


@app.post("/api/admin/reviews/{review_id}/report-bias")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_report_bias(
    request: Request,
    review_id: str,
    payload: SharedBiasIncidentRequest,
):
    principal = _require_admin_account_principal(request)
    review = _resolve_review_record(review_id)
    review_id_int = int(review["id"])
    package = get_recommendation_package_by_review_id(review_id_int)
    if not package:
        _http_error(409, "RECOMMENDATION_REQUIRED", "Recommendation package is required before reporting bias")

    notes = (payload.notes or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    incident = create_bias_incident(
        review_id=review_id_int,
        decision_package_id=str(package["package_id"]),
        alleged_category=str(payload.alleged_category).strip(),
        reporter_user_id=int(principal["user_id"]),
        notes=notes,
        status="REPORTED",
    )
    append_audit_chain_event(
        event_id=f"bias-{review_id_int}-{incident['id']}",
        event_type="BIAS_INCIDENT_REPORTED",
        payload={
            "review_id": review_id_int,
            "incident_id": int(incident["id"]),
            "decision_package_id": str(package["package_id"]),
            "reporter_user_id": int(principal["user_id"]),
        },
    )
    return {"review_id": review_id_int, "review_public_id": review.get("public_id"), "incident": incident}


@app.post("/api/admin/reviews/{review_id}/false-negative-feedback")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_record_false_negative_feedback(
    request: Request,
    review_id: str,
    payload: AdminFalseNegativeFeedbackRequest,
):
    principal = _require_admin_account_principal(request)
    review_id_int = int(_resolve_review_record(review_id)["id"])
    feedback = _record_false_negative_feedback(
        review_id=review_id_int,
        payload=payload,
        actor_user_id=int(principal["user_id"]),
    )
    return {
        "review_id": review_id_int,
        "feedback": feedback,
        "tuning_summary": _false_negative_tuning_summary(),
    }


@app.post("/api/admin/reviews/{review_id}/requirement-label")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_set_requirement_label(
    request: Request,
    review_id: str,
    payload: AdminRequirementLabelRequest,
):
    principal = _require_admin_account_principal(request)
    review_id_int = int(_resolve_review_record(review_id)["id"])
    entry = _record_requirement_label(
        review_id=review_id_int,
        payload=payload,
        actor_user_id=int(principal["user_id"]),
    )
    return {
        "review_id": review_id_int,
        "requirement_label": entry,
        "labels": list_review_requirement_labels(review_id_int),
    }


@app.get("/api/admin/feedback/false-negatives")
async def api_admin_list_false_negative_feedback(
    request: Request,
    limit: int = Query(25, ge=1, le=200),
    transfer_group: str | None = Query(default=None, max_length=80),
    target_scope: str | None = Query(default=None, max_length=20),
    lookback_limit: int = Query(FALSE_NEGATIVE_FEEDBACK_TUNING_LOOKBACK, ge=10, le=1000),
):
    _require_role(request, ADMIN_ROLE)
    normalized_group = str(transfer_group or "").strip().lower() or None
    allowed_groups = set(transferable_groups())
    if normalized_group and normalized_group not in allowed_groups:
        _http_error(
            400,
            "FALSE_NEGATIVE_GROUP_INVALID",
            f"transfer_group must be one of: {', '.join(sorted(allowed_groups))}",
        )
    normalized_scope = None
    if target_scope is not None and str(target_scope).strip():
        normalized_scope = _normalize_false_negative_target_scope(str(target_scope))
    items = list_false_negative_feedback(
        limit=limit,
        transfer_group=normalized_group,
        target_scope=normalized_scope,
    )
    return {
        "count": len(items),
        "items": items,
        "filters": {
            "limit": limit,
            "transfer_group": normalized_group,
            "target_scope": normalized_scope,
        },
        "tuning_summary": _false_negative_tuning_summary(lookback_limit=lookback_limit),
    }


@app.post("/api/admin/jobs/{job_id}/screenings/batch")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_create_screenings_batch_for_job(
    request: Request,
    job_id: str,
    payload: AdminJobScreeningsBatchRequest,
):
    _require_role(request, ADMIN_ROLE)
    log_id = str(uuid.uuid4())
    screenings = await _create_screenings_batch(
        job_id=job_id,
        candidate_ids=payload.candidate_ids,
        idempotency_key_prefix=payload.idempotency_key_prefix,
        log_id=None,
    )
    return {
        "count": len(screenings),
        "items": screenings,
    }


@app.post("/api/admin/candidates/{candidate_id}/screenings/batch")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_create_screenings_batch_for_candidate(
    request: Request,
    candidate_id: str,
    payload: AdminCandidateScreeningsBatchRequest,
):
    _require_role(request, ADMIN_ROLE)
    log_id = str(uuid.uuid4())
    screenings = await _create_screenings_for_candidate_jobs(
        candidate_id=candidate_id,
        job_ids=payload.job_ids,
        idempotency_key_prefix=payload.idempotency_key_prefix,
        log_id=log_id,
    )
    return {
        "count": len(screenings),
        "items": screenings,
    }


@app.post("/api/admin/reviews/{review_id}/finalize")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_admin_finalize_review(
    request: Request,
    review_id: str,
    payload: AdminReviewFinalizeRequest,
):
    if PRODUCTION_PROFILE:
        _http_error(410, "FINALIZE_DEPRECATED", FINALIZE_DEPRECATED_MESSAGE)

    principal = _require_admin_account_principal(request)
    user = get_user_by_id(int(principal["user_id"]))
    if not user:
        _http_error(404, "USER_NOT_FOUND", "User not found")
    resolved_review = _resolve_review_record(review_id)
    review_id_int = int(resolved_review["id"])
    summary_source = "error"
    summary_error_code = ""
    summary_run_id = ""
    started = time.perf_counter()
    try:
        response_payload = await _finalize_review(
            review_id=review_id_int,
            actor_user_id=int(principal["user_id"]),
            actor_email=str(user["email"]),
            action=payload.action,
            reason=payload.reason,
            summary=payload.summary,
        )
        provenance = (
            response_payload.get("final_decision", {}).get("provenance", {})
            if isinstance(response_payload, dict)
            else {}
        )
        if isinstance(provenance, dict):
            summary_source = str(provenance.get("summary_source") or "manual")
            summary_metadata = provenance.get("summary_model_metadata", {})
            if isinstance(summary_metadata, dict):
                summary_error_code = str(summary_metadata.get("error_code") or "")
                summary_run_id = str(summary_metadata.get("run_id") or "")
        return response_payload
    finally:
        latency_ms = (time.perf_counter() - started) * 1000.0
        LATENCY_COLLECTOR.record(
            "POST /api/admin/reviews/{review_id}/finalize",
            summary_source,
            latency_ms,
        )
        logger.info(
            "admin_review_finalize",
            extra={
                "review_id": review_id_int,
                "review_public_id": resolved_review.get("public_id"),
                "summary_source": summary_source,
                "error_code": summary_error_code,
                "latency_ms": round(latency_ms, 3),
                "run_id": summary_run_id,
            },
        )


@app.get("/api/admin/final-decisions")
async def api_admin_list_final_decisions(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    job_id: str | None = Query(None),
    candidate_id: str | None = Query(None),
    final_action: str | None = Query(None),
    decided_by_user_id: int | None = Query(None, ge=1),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    sort_order: str = Query("desc"),
):
    _require_role(request, ADMIN_ROLE)
    normalized_candidate_id = _normalize_candidate_id(candidate_id) if candidate_id else None
    resolved_job_id = int(_resolve_job_record(job_id)["id"]) if job_id else None
    normalized_final_action = _normalize_review_action(final_action) if final_action else None
    normalized_date_from = _normalize_date_filter(date_from, name="date_from")
    normalized_date_to_exclusive = _normalize_date_filter(date_to, name="date_to", end_exclusive=True)
    resolved_sort_order = _normalize_sort_order(sort_order)
    if (
        normalized_date_from
        and normalized_date_to_exclusive
        and normalized_date_from >= normalized_date_to_exclusive
    ):
        _http_error(400, "FINAL_DECISION_DATE_RANGE_INVALID", "date_from must be on or before date_to")

    total = count_final_decisions(
        job_id=resolved_job_id,
        candidate_id=normalized_candidate_id,
        final_action=normalized_final_action,
        decided_by_user_id=decided_by_user_id,
        created_at_from=normalized_date_from,
        created_at_to_exclusive=normalized_date_to_exclusive,
    )
    items = list_final_decisions_paginated(
        page,
        page_size,
        job_id=resolved_job_id,
        candidate_id=normalized_candidate_id,
        final_action=normalized_final_action,
        decided_by_user_id=decided_by_user_id,
        created_at_from=normalized_date_from,
        created_at_to_exclusive=normalized_date_to_exclusive,
        sort_order=resolved_sort_order,
    )
    payload = _paginate(items, page, page_size, total)
    payload["filters"] = {
        "job_id": resolved_job_id,
        "candidate_id": normalized_candidate_id,
        "final_action": normalized_final_action,
        "decided_by_user_id": decided_by_user_id,
        "date_from": date_from,
        "date_to": date_to,
        "sort_order": resolved_sort_order,
    }
    return payload


@app.post("/api/jobs")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_create_job(request: Request, payload: JobCreateRequest):
    job_desc = JobDescription(
        title=payload.title.strip(),
        description=payload.description.strip(),
        mandatory_skills=[skill.strip() for skill in payload.mandatory_skills if skill and skill.strip()],
        preferred_skills=[skill.strip() for skill in payload.preferred_skills if skill and skill.strip()],
        primary_skills=[skill.strip() for skill in payload.primary_skills if skill and skill.strip()],
        additional_skills=[skill.strip() for skill in payload.additional_skills if skill and skill.strip()],
    )
    principal = _principal_from_request(request) or {}
    created_by_user_id = int(principal["user_id"]) if principal.get("user_id") is not None else None
    created = await _create_job(job_desc, created_by_user_id=created_by_user_id)
    return created


@app.get("/api/jobs")
async def api_list_jobs(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    include_archived: bool = Query(False),
):
    total = count_jobs(include_archived=include_archived)
    items = list_jobs_paginated(page, page_size, include_archived=include_archived)
    return _paginate(items, page, page_size, total)


@app.post("/api/jobs/{job_id}/archive")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_archive_job(request: Request, job_id: str):
    archived = _archive_job(job_id)
    return archived


@app.delete("/api/jobs/{job_id}", status_code=204)
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_purge_job(request: Request, job_id: str):
    _purge_job(job_id)
    return None


@app.post("/api/candidates")
@limiter.limit(os.getenv("RATE_LIMIT_UPLOAD", "30/minute"))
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
    include_archived: bool = Query(False),
):
    total = count_candidates(include_archived=include_archived)
    candidates = list_candidates_paginated(page, page_size, include_archived=include_archived)
    items = [
        {
            "id": candidate["id"],
            "candidate_id": candidate["candidate_id"],
            "source_type": candidate["source_type"],
            "created_at": candidate["created_at"],
            "updated_at": candidate["updated_at"],
            "archived_at": candidate.get("archived_at"),
        }
        for candidate in candidates
    ]
    return _paginate(items, page, page_size, total)


@app.get("/api/candidates/{candidate_id}")
async def api_get_candidate(
    request: Request,
    candidate_id: str,
    include_resume: bool = Query(False),
    include_archived: bool = Query(False),
):
    normalized_candidate_id = _normalize_candidate_id(candidate_id)
    candidate = get_candidate(normalized_candidate_id, include_archived=include_archived)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
    if include_resume and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Sensitive candidate data requires authenticated access")
    return _candidate_response(candidate, include_resume=include_resume)


@app.patch("/api/candidates/{candidate_id}")
@limiter.limit(os.getenv("RATE_LIMIT_UPLOAD", "30/minute"))
async def api_update_candidate(
    request: Request,
    candidate_id: str,
    resume_text: str = Form(""),
    resume_file: UploadFile | None = File(None),
    include_resume: bool = Query(False),
):
    updated = await _update_candidate(_normalize_candidate_id(candidate_id), resume_text, resume_file)
    if include_resume and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Sensitive candidate data requires authenticated access")
    return _candidate_response(updated, include_resume=include_resume)


@app.delete("/api/candidates/{candidate_id}", status_code=204)
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_delete_candidate(request: Request, candidate_id: str):
    _archive_candidate(candidate_id)
    return None


@app.post("/api/candidates/{candidate_id}/archive")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_archive_candidate(request: Request, candidate_id: str):
    archived = _archive_candidate(candidate_id)
    return _candidate_response(archived, include_resume=False)


@app.delete("/api/candidates/{candidate_id}/purge", status_code=204)
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_purge_candidate(request: Request, candidate_id: str):
    _purge_candidate(candidate_id)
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
    cursor: str | None = Query(None),
    include_result: bool = Query(False),
):
    started = time.perf_counter()
    pagination_mode = "offset"
    if include_result and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Detailed matching results require authenticated access")
    try:
        pagination_mode, offset, resolved_cursor = _resolve_pagination_mode(page, page_size, cursor)
        total = count_matches()

        if pagination_mode == "keyset":
            cursor_created_at, cursor_id = _decode_cursor(resolved_cursor or "")
            raw_rows = list_matches_keyset(
                page_size=page_size,
                cursor_created_at=cursor_created_at,
                cursor_id=cursor_id,
                include_result=include_result,
            )
            has_more = len(raw_rows) > page_size
            raw_items = raw_rows[:page_size]
        else:
            raw_items = list_matches_paginated(page, page_size, include_result=include_result)
            has_more = total > (offset + len(raw_items))

        items = [_match_response(item, include_result=include_result) for item in raw_items]
        next_cursor = (
            _encode_cursor(raw_items[-1]["created_at"], int(raw_items[-1]["id"]))
            if has_more and raw_items
            else None
        )
        return _paginate_with_cursor(
            items=items,
            page=page,
            page_size=page_size,
            total=total,
            next_cursor=next_cursor,
            pagination_mode=pagination_mode,
        )
    finally:
        LATENCY_COLLECTOR.record("GET /api/matches", pagination_mode, (time.perf_counter() - started) * 1000.0)


@app.get("/api/matches/{match_id}")
async def api_get_match(
    request: Request,
    match_id: int,
    include_result: bool = Query(False),
):
    match = get_match(match_id, include_result=include_result)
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
    log_id = str(uuid.uuid4())
    screening = await _create_screening(
        payload.job_id,
        payload.candidate_id,
        validated_idempotency_key,
        log_id,
    )
    return screening


@app.post("/api/screenings/batch")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_create_screenings_batch(
    request: Request,
    payload: ScreeningBatchCreateRequest,
    log_id: str | None = None,
):
    log_id = str(uuid.uuid4())
    screenings = await _create_screenings_batch(
        job_id=payload.job_id,
        candidate_ids=payload.candidate_ids,
        idempotency_key_prefix=payload.idempotency_key_prefix,
        log_id=log_id
    )
    return {
        "count": len(screenings),
        "items": screenings,
    }


@app.get("/api/screenings")
async def api_list_screenings(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    cursor: str | None = Query(None),
    include_result: bool = Query(False),
    include_archived: bool = Query(False),
):
    started = time.perf_counter()
    pagination_mode = "offset"
    if include_result and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Detailed screening results require authenticated access")
    try:
        pagination_mode, offset, resolved_cursor = _resolve_pagination_mode(page, page_size, cursor)
        total = count_screening_jobs(include_archived=include_archived)

        if pagination_mode == "keyset":
            cursor_created_at, cursor_id = _decode_cursor(resolved_cursor or "")
            raw_rows = list_screening_jobs_keyset(
                page_size=page_size,
                cursor_created_at=cursor_created_at,
                cursor_id=cursor_id,
                include_result=include_result,
                include_archived=include_archived,
            )
            has_more = len(raw_rows) > page_size
            raw_items = raw_rows[:page_size]
        else:
            raw_items = list_screening_jobs_paginated(
                page,
                page_size,
                include_result=include_result,
                include_archived=include_archived,
            )
            has_more = total > (offset + len(raw_items))

        screening_results = list_screening_results_by_ids([int(item["id"]) for item in raw_items])
        review_map = list_reviews_by_screening_ids([item["id"] for item in raw_items])
        review_ids = [int(review["id"]) for review in review_map.values()]
        final_decision_map = list_final_decisions_by_review_ids(review_ids)
        recommendation_package_map = list_recommendation_packages_by_review_ids(review_ids)
        items = []
        for item in raw_items:
            presenter_item = dict(item)
            if presenter_item.get("result") is None:
                presenter_item["result"] = screening_results.get(int(item["id"]))
            review = review_map.get(item["id"])
            review_id = int(review["id"]) if review else None
            items.append(
                _screening_response(
                    presenter_item,
                    include_result=include_result,
                    review=review,
                    final_decision=final_decision_map.get(review_id) if review_id is not None else None,
                    recommendation_package=(
                        recommendation_package_map.get(review_id) if review_id is not None else None
                    ),
                )
            )
        next_cursor = (
            _encode_cursor(raw_items[-1]["created_at"], int(raw_items[-1]["id"]))
            if has_more and raw_items
            else None
        )
        return _paginate_with_cursor(
            items=items,
            page=page,
            page_size=page_size,
            total=total,
            next_cursor=next_cursor,
            pagination_mode=pagination_mode,
        )
    finally:
        LATENCY_COLLECTOR.record("GET /api/screenings", pagination_mode, (time.perf_counter() - started) * 1000.0)


@app.get("/api/screenings/{screening_id}")
@limiter.limit(lambda: os.getenv("RATE_LIMIT_UI_EVENTS", "120/minute"))
async def api_get_screening(
    request: Request,
    screening_id: str,
    include_result: bool = Query(False),
    include_archived: bool = Query(False),
):
    screening = _resolve_screening_record(
        screening_id,
        include_result=include_result,
        include_archived=include_archived,
    )
    if include_result and not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Detailed screening results require authenticated access")
    review = get_review_by_screening_id(int(screening["id"]))
    final_decision = get_final_decision_by_review_id(int(review["id"])) if review else None
    recommendation_package = get_recommendation_package_by_review_id(int(review["id"])) if review else None
    return _screening_response(
        screening,
        include_result=include_result,
        review=review,
        final_decision=final_decision,
        recommendation_package=recommendation_package,
    )


@app.get("/api/screenings/{screening_id}/timeline")
async def api_get_screening_timeline(
    request: Request,
    screening_id: str,
    after_seq: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=1000),
):
    screening = _resolve_screening_record(screening_id, include_result=False, include_archived=True)
    screening_id_int = int(screening["id"])
    visibility_scope = _resolve_timeline_visibility_scope(request, screening)

    events = list_screening_timeline_events(
        screening_id=screening_id_int,
        after_seq=int(after_seq),
        limit=int(limit),
        visibility_scope=visibility_scope,
    )
    projected_items = [
        _project_timeline_event_for_scope(item, visibility_scope=visibility_scope)
        for item in events
    ]
    next_after_seq = int(projected_items[-1]["seq"]) if projected_items else int(after_seq)
    return {
        "screening_id": screening_id_int,
        "screening_public_id": screening.get("public_id"),
        "visibility_scope": visibility_scope,
        "items": projected_items,
        "after_seq": int(after_seq),
        "next_after_seq": next_after_seq,
        "count": len(projected_items),
    }


@app.get("/api/screenings/{screening_id}/timeline/stream")
@limiter.limit(lambda: os.getenv("RATE_LIMIT_UI_EVENTS", "120/minute"))
async def api_stream_screening_timeline(
    request: Request,
    screening_id: str,
    after_seq: int = Query(0, ge=0),
):
    screening = _resolve_screening_record(screening_id, include_result=False, include_archived=True)
    screening_id_int = int(screening["id"])
    visibility_scope = _resolve_timeline_visibility_scope(request, screening)

    last_event_id = request.headers.get("Last-Event-ID", "").strip()
    cursor = int(after_seq)
    if last_event_id.isdigit():
        cursor = max(cursor, int(last_event_id))

    async def _stream():
        nonlocal cursor
        heartbeat_seconds = 8.0
        while True:
            if await request.is_disconnected():
                break
            events = list_screening_timeline_events(
                screening_id=screening_id_int,
                after_seq=int(cursor),
                limit=200,
                visibility_scope=visibility_scope,
            )
            if events:
                for event in events:
                    cursor = max(cursor, int(event.get("seq") or cursor))
                    payload = _project_timeline_event_for_scope(event, visibility_scope=visibility_scope)
                    event_name = str(payload.get("event_type") or "message")
                    yield f"id: {cursor}\n"
                    yield f"event: {event_name}\n"
                    yield f"data: {json.dumps(payload, ensure_ascii=True)}\n\n"
            else:
                heartbeat_payload = {
                    "event_type": "heartbeat",
                    "standard_event_type": "system.heartbeat",
                    "event_model_version": TIMELINE_EVENT_MODEL_VERSION,
                    "visibility_class": TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE,
                    "screening_id": screening_id_int,
                    "screening_public_id": screening.get("public_id"),
                    "seq": int(cursor),
                }
                yield "event: heartbeat\n"
                yield f"data: {json.dumps(heartbeat_payload, ensure_ascii=True)}\n\n"
                screening_row = get_screening_job(screening_id_int, include_result=False, include_archived=True)
                terminal_status = str(screening_row.get("status") or "").upper() if isinstance(screening_row, dict) else ""
                if terminal_status in {"SUCCEEDED", "FAILED"}:
                    break
            await asyncio.sleep(heartbeat_seconds)

    return StreamingResponse(_stream(), media_type="text/event-stream")


@app.get("/api/admin/screenings/{screening_id}/timeline/raw")
async def api_get_screening_timeline_raw(
    request: Request,
    screening_id: str,
    reason: str = Query(..., min_length=3, max_length=400),
    after_seq: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    _require_role(request, ADMIN_ROLE)
    screening = _resolve_screening_record(screening_id, include_result=False, include_archived=True)
    screening_id_int = int(screening["id"])

    events = list_screening_timeline_events(
        screening_id=screening_id_int,
        after_seq=int(after_seq),
        limit=int(limit),
    )
    decrypted_items: list[dict[str, Any]] = []
    for event in events:
        raw_ciphertext = str(event.get("raw_ciphertext") or "").strip()
        raw_text = ""
        if raw_ciphertext:
            try:
                raw_text = decrypt_restricted_payload(raw_ciphertext)
            except Exception:
                raw_text = ""
        payload = dict(event)
        payload["raw_text"] = raw_text
        payload.pop("raw_ciphertext", None)
        decrypted_items.append(payload)

    principal = _principal_from_request(request) or {}
    append_audit_chain_event(
        event_id=f"timeline-raw-{uuid.uuid4().hex[:12]}",
        event_type="SCREENING_TIMELINE_RAW_ACCESSED",
        payload={
            "screening_id": screening_id_int,
            "reason": reason.strip(),
            "requester_user_id": principal.get("user_id"),
            "returned_count": len(decrypted_items),
            "actor_type": "ADMIN",
        },
    )
    return {
        "screening_id": screening_id_int,
        "screening_public_id": screening.get("public_id"),
        "reason": reason.strip(),
        "items": decrypted_items,
        "count": len(decrypted_items),
    }


@app.post("/api/screenings/{screening_id}/archive")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_archive_screening(request: Request, screening_id: str):
    archived = _archive_screening(screening_id)
    return _screening_response(
        archived,
        include_result=False,
        review=get_review_by_screening_id(int(archived["id"])),
    )


@app.delete("/api/screenings/{screening_id}", status_code=204)
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_purge_screening(request: Request, screening_id: str):
    _purge_screening(screening_id)
    return None


@app.get("/api/reviews")
async def api_list_reviews(
    request: Request,
    status: str | None = Query(None),
    job_id: str | None = Query(None),
    candidate_id: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    cursor: str | None = Query(None),
    include_result: bool = Query(False),
):
    started = time.perf_counter()
    pagination_mode = "offset"
    if not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Review queue requires authenticated access")
    try:
        pagination_mode, offset, resolved_cursor = _resolve_pagination_mode(page, page_size, cursor)
        normalized_status = _normalize_review_status(status)
        normalized_candidate_id = candidate_id.strip() if candidate_id else None
        resolved_job_id = int(_resolve_job_record(job_id)["id"]) if job_id else None
        total = count_reviews(
            status=normalized_status,
            job_id=resolved_job_id,
            candidate_id=normalized_candidate_id,
        )
        if pagination_mode == "keyset":
            cursor_created_at, cursor_id = _decode_cursor(resolved_cursor or "")
            raw_rows = list_reviews_keyset(
                page_size=page_size,
                status=normalized_status,
                job_id=resolved_job_id,
                candidate_id=normalized_candidate_id,
                cursor_created_at=cursor_created_at,
                cursor_id=cursor_id,
            )
            has_more = len(raw_rows) > page_size
            rows = raw_rows[:page_size]
        else:
            rows = list_reviews_paginated(
                page=page,
                page_size=page_size,
                status=normalized_status,
                job_id=resolved_job_id,
                candidate_id=normalized_candidate_id,
            )
            has_more = total > (offset + len(rows))

        screening_results = list_screening_results_by_ids([int(row["screening_id"]) for row in rows])
        review_ids = [int(row["id"]) for row in rows]
        assignment_map = list_review_assignments_by_review_ids(review_ids)
        final_decision_map = list_final_decisions_by_review_ids(review_ids)
        requirement_label_map = list_review_requirement_labels_by_review_ids(review_ids)
        recommendation_map = {
            int(review_id): (get_recommendation_package_by_review_id(int(review_id)) or {})
            for review_id in review_ids
        }
        items = [
            _review_response(
                row,
                include_result=include_result,
                screening_result=screening_results.get(int(row["screening_id"])),
                assignment=assignment_map.get(int(row["id"])),
                final_decision=final_decision_map.get(int(row["id"])),
                assignment_events=list_review_assignment_events(int(row["id"]), limit=5),
                recommendation_package=recommendation_map.get(int(row["id"])),
                requirement_labels=requirement_label_map.get(int(row["id"]), []),
            )
            for row in rows
        ]
        next_cursor = (
            _encode_cursor(rows[-1]["created_at"], int(rows[-1]["id"]))
            if has_more and rows
            else None
        )
        return _paginate_with_cursor(
            items=items,
            page=page,
            page_size=page_size,
            total=total,
            next_cursor=next_cursor,
            pagination_mode=pagination_mode,
        )
    finally:
        LATENCY_COLLECTOR.record("GET /api/reviews", pagination_mode, (time.perf_counter() - started) * 1000.0)


@app.get("/api/reviews/{review_id}")
async def api_get_review(
    request: Request,
    review_id: str,
    include_result: bool = Query(False),
):
    if not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Review queue requires authenticated access")

    review = _resolve_review_record(review_id)
    review_id_int = int(review["id"])
    screening_result = list_screening_results_by_ids([int(review["screening_id"])]).get(int(review["screening_id"]))
    return _review_response(
        review,
        include_result=include_result,
        screening_result=screening_result,
        assignment=get_review_assignment(review_id_int),
        final_decision=get_final_decision_by_review_id(review_id_int),
        assignment_events=list_review_assignment_events(review_id_int, limit=10),
        recommendation_package=get_recommendation_package_by_review_id(review_id_int),
        requirement_labels=list_review_requirement_labels(review_id_int),
    )


@app.post("/api/reviews/{review_id}/resolve")
@limiter.limit(os.getenv("RATE_LIMIT_DEFAULT", "60/minute"))
async def api_resolve_review(
    request: Request,
    review_id: str,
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
    review_id_int = int(resolved["id"])
    screening_result = list_screening_results_by_ids([int(resolved["screening_id"])]).get(int(resolved["screening_id"]))
    return _review_response(
        resolved,
        include_result=True,
        screening_result=screening_result,
        assignment=get_review_assignment(review_id_int),
        final_decision=get_final_decision_by_review_id(review_id_int),
        assignment_events=list_review_assignment_events(review_id_int, limit=10),
        recommendation_package=get_recommendation_package_by_review_id(review_id_int),
        requirement_labels=list_review_requirement_labels(review_id_int),
    )


@app.get("/api/queue")
async def api_get_queue_status():
    backlog = get_queue_length()
    return {
        "queue_name": get_queue_name(),
        "backlog": backlog,
        "available": backlog is not None,
    }


@app.get("/api/perf/latency")
async def api_get_latency_metrics(request: Request):
    if not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Latency metrics require authenticated access")
    return LATENCY_COLLECTOR.snapshot()


@app.get("/api/perf/workflows")
async def api_get_workflow_metrics(request: Request):
    if not _can_access_sensitive_fields(request):
        _http_error(403, "SENSITIVE_ACCESS_DENIED", "Workflow metrics require authenticated access")
    return {
        "workflow": get_workflow_observability_snapshot(),
        "retention": retention_helpers.get_retention_status(),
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
            "primary_skills": job_payload.get("primary_skills", []),
            "additional_skills": job_payload.get("additional_skills", []),
        }
        candidate = {
            "candidate_id": candidate_id,
            "extracted_text": payload.resume.content,
        }

        result = await run_orchestration_pipeline(
            job=job,
            candidate=candidate,
            trace_id=trace_id,
            job_id=job_id,
            post_json=post_json,
            mode="sync",
        )
        verification = await evaluate_and_verify_screening_recommendation(
            screening_id=0,
            job=job,
            candidate=candidate,
            screening_result=result.get("screening_result", {}),
            get_json=get_json,
            post_json=post_json,
            post_sse_stream=post_sse_json_stream,
        )
        apply_recommendation_verification_result(result=result, verification=verification)

        log_audit(trace_id, job_id, candidate_id, result["trace"])

        return result["screening_result"]
    except Exception as exc:
        logger.exception("Legacy /api/match pipeline failed", extra={"trace_id": trace_id})
        fallback_trace = {
            "trace_id": trace_id,
            "pipeline_error": str(exc),
            "agentic_summary": "Pipeline failed; forced manual review fallback.",
        }
        log_audit(trace_id, job_id, candidate_id, fallback_trace)
        return ScreeningResult(
            candidate_id=candidate_id,
            job_id=job_id,
            action="ESCALATE",
            score=0.0,
            explanation="Automated matching failed and was routed to manual review.",
            reasoning_trace=fallback_trace,
            should_escalate=True,
        )


def _ui_href_with_variant(path: str, *, ui_variant: str) -> str:
    if ui_variant != "redesign":
        return path
    joiner = "&" if "?" in path else "?"
    return f"{path}{joiner}ui_variant=redesign"


def _admin_nav_items(active: str, *, ui_variant: str) -> list[dict[str, str]]:
    entries = [
        {"id": "dashboard", "label": "Dashboard", "href": "/ui/admin", "group": "operations"},
        {"id": "jobs", "label": "Jobs", "href": "/ui/admin/jobs", "group": "operations"},
        {"id": "candidates", "label": "Candidates", "href": "/ui/admin/candidates", "group": "operations"},
        {"id": "screenings", "label": "Screenings", "href": "/ui/admin/screenings", "group": "management"},
        {"id": "reviews", "label": "Reviews", "href": "/ui/admin/reviews", "group": "management"},
        {"id": "ux_analytics", "label": "Analytics", "href": "/ui/admin/ux", "group": "insights"},
        {"id": "settings", "label": "Settings", "href": "/ui/admin/settings", "group": "insights"},
    ]
    return [
        {
            "id": item["id"],
            "label": item["label"],
            "href": _ui_href_with_variant(item["href"], ui_variant=ui_variant),
            "active": "true" if item["id"] == active else "false",
            "group": item["group"],
        }
        for item in entries
    ]


def _admin_breadcrumbs(active: str, *, ui_variant: str) -> list[dict[str, str]]:
    crumb_map = {
        "dashboard": ("Dashboard", "/ui/admin"),
        "jobs": ("Jobs", "/ui/admin/jobs"),
        "candidates": ("Candidates", "/ui/admin/candidates"),
        "screenings": ("Screenings", "/ui/admin/screenings"),
        "reviews": ("Reviews", "/ui/admin/reviews"),
        "ux_analytics": ("Analytics", "/ui/admin/ux"),
        "settings": ("Settings", "/ui/admin/settings"),
    }
    label, href = crumb_map.get(active, ("Dashboard", "/ui/admin"))
    return [
        {"label": "Admin", "href": _ui_href_with_variant("/ui/admin", ui_variant=ui_variant)},
        {"label": label, "href": _ui_href_with_variant(href, ui_variant=ui_variant)},
    ]


def _stable_percent_bucket(seed: str) -> int:
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 100


def _why_panel_summary_experiment(principal: Dict[str, Any]) -> Dict[str, Any]:
    seed_value = str(
        principal.get("user_id")
        or principal.get("email")
        or principal.get("auth_source")
        or "anonymous"
    ).strip()
    hashed_seed = f"{WHY_PANEL_SUMMARY_EXPERIMENT_ID}:{WHY_PANEL_SUMMARY_EXPERIMENT_SALT}:{seed_value}"
    bucket = _stable_percent_bucket(hashed_seed)

    enrolled = (
        WHY_PANEL_SUMMARY_ENABLED
        and WHY_PANEL_SUMMARY_EXPERIMENT_ENABLED
        and bucket < WHY_PANEL_SUMMARY_EXPERIMENT_COHORT_PERCENT
    )
    if not enrolled:
        return {
            "enabled": False,
            "experiment_id": WHY_PANEL_SUMMARY_EXPERIMENT_ID,
            "variant": "holdout",
            "bucket": bucket,
        }

    variant = "treatment" if bucket % 2 == 0 else "control"
    return {
        "enabled": True,
        "experiment_id": WHY_PANEL_SUMMARY_EXPERIMENT_ID,
        "variant": variant,
        "bucket": bucket,
    }


def _admin_ui_base_context(
    request: Request,
    *,
    csrf_token: str,
    message: str | None,
    error: str | None,
    warnings: list[str],
    active_nav: str,
) -> dict[str, Any]:
    principal = _principal_from_request(request) or {}
    ui_variant, _ = _resolve_ui_variant(request, principal)
    summary_experiment = _why_panel_summary_experiment(principal)
    return {
        "request": request,
        "principal": principal,
        "csrf_token": csrf_token,
        "message": message,
        "error": error,
        "warnings": warnings,
        "ui_variant": ui_variant,
        "ui_telemetry_enabled": UI_TELEMETRY_ENABLED,
        "ui_surface": f"admin_{active_nav}",
        "why_panel_summary_enabled": WHY_PANEL_SUMMARY_ENABLED,
        "why_panel_summary_experiment_enabled": bool(summary_experiment["enabled"]),
        "why_panel_summary_experiment_id": str(summary_experiment["experiment_id"]),
        "why_panel_summary_variant": str(summary_experiment["variant"]),
        "why_panel_summary_bucket": int(summary_experiment["bucket"]),
        "breadcrumbs": _admin_breadcrumbs(active_nav, ui_variant=ui_variant),
        "admin_nav_items": _admin_nav_items(active_nav, ui_variant=ui_variant),
    }

def _set_csrf_cookie_if_needed(response: Response, *, csrf_token: str, should_set_cookie: bool) -> None:
    if not should_set_cookie:
        return
    response.set_cookie(
        CSRF_COOKIE_NAME,
        csrf_token,
        httponly=True,
        samesite="Lax",
        secure=CSRF_COOKIE_SECURE,
    )


def _set_ui_variant_cookie_from_request_if_needed(request: Request, response: Response) -> None:
    principal = _principal_from_request(request) or {}
    ui_variant, should_set_cookie = _resolve_ui_variant(request, principal)
    _set_ui_variant_cookie_if_needed(
        response,
        variant=ui_variant,
        should_set_cookie=should_set_cookie,
    )


def _render_admin_jobs(
    request: Request,
    *,
    message: str | None = None,
    error: str | None = None,
    warnings: list[str] | None = None,
    job_page: int = 1,
    job_page_size: int = 10,
    job_form: dict[str, str] | None = None,
    job_filters: dict[str, str | None] | None = None,
) -> HTMLResponse:
    ui_warnings = list(warnings or [])
    csrf_token, should_set_cookie = _get_csrf_token(request)
    job_page = max(1, job_page)
    job_page_size = min(max(1, job_page_size), 50)

    raw_query = str((job_filters or {}).get("query") or "").strip()
    raw_skill = str((job_filters or {}).get("skill") or "").strip()
    raw_date_from = str((job_filters or {}).get("date_from") or "").strip()
    raw_date_to = str((job_filters or {}).get("date_to") or "").strip()
    raw_sort_order = str((job_filters or {}).get("sort_order") or "desc").strip().lower()

    sort_order = raw_sort_order
    if sort_order not in {"asc", "desc"}:
        sort_order = "desc"
        ui_warnings.append("Jobs filter sort order was invalid; defaulted to newest first.")

    created_from = _job_filter_date(raw_date_from, end_exclusive=False)
    if raw_date_from and created_from is None:
        ui_warnings.append("Jobs filter date_from was invalid; expected YYYY-MM-DD.")
        raw_date_from = ""

    created_to_exclusive = _job_filter_date(raw_date_to, end_exclusive=True)
    if raw_date_to and created_to_exclusive is None:
        ui_warnings.append("Jobs filter date_to was invalid; expected YYYY-MM-DD.")
        raw_date_to = ""

    if created_from and created_to_exclusive and created_from >= created_to_exclusive:
        ui_warnings.append("Jobs filter date range was invalid; ignored date filters.")
        created_from = None
        created_to_exclusive = None
        raw_date_from = ""
        raw_date_to = ""

    query_lc = raw_query.lower()
    skill_lc = raw_skill.lower()
    filtered_jobs: list[dict[str, Any]] = []
    for job in list_jobs(include_archived=False):
        title = str(job.get("title") or "")
        description = str(job.get("description") or "")
        mandatory_skills = [str(skill) for skill in (job.get("mandatory_skills") or [])]
        preferred_skills = [str(skill) for skill in (job.get("preferred_skills") or [])]

        if query_lc and query_lc not in title.lower() and query_lc not in description.lower():
            continue
        if skill_lc:
            all_skills = mandatory_skills + preferred_skills
            if not any(skill_lc in candidate_skill.lower() for candidate_skill in all_skills):
                continue

        created_at_value = _parse_iso_datetime_safe(job.get("created_at"))
        if created_from and created_at_value < created_from:
            continue
        if created_to_exclusive and created_at_value >= created_to_exclusive:
            continue

        row = dict(job)
        row["_created_at_sort"] = created_at_value
        filtered_jobs.append(row)

    filtered_jobs.sort(
        key=lambda item: (item["_created_at_sort"], int(item.get("id") or 0)),
        reverse=(sort_order == "desc"),
    )

    job_total = len(filtered_jobs)
    job_pages = max(1, (job_total + job_page_size - 1) // job_page_size)
    if job_page > job_pages:
        job_page = job_pages
    offset = (job_page - 1) * job_page_size
    jobs_page_items = filtered_jobs[offset: offset + job_page_size]

    job_rows: list[dict[str, Any]] = []
    for job in jobs_page_items:
        row = dict(job)
        row.pop("_created_at_sort", None)
        formatted = _format_ui_timestamp_fields(
            row,
            ("created_at", "updated_at", "archived_at"),
        )
        formatted["created_at_iso"] = str(job.get("created_at") or "")
        if not formatted.get("updated_at"):
            formatted["updated_at"] = formatted.get("created_at", "")
        job_rows.append(formatted)

    job_generation_jobs: list[dict[str, Any]] = []
    for job in _list_job_generation_job_responses(limit=JOB_GENERATION_JOBS_DEFAULT_LIMIT):
        row = dict(job)
        row["status_class"] = str(row.get("status") or "").strip().lower()
        row["created_at_display"] = _format_ui_datetime(row.get("created_at"))
        row["started_at_display"] = _format_ui_datetime(row.get("started_at"))
        row["finished_at_display"] = _format_ui_datetime(row.get("finished_at"))
        row["updated_at_display"] = _format_ui_datetime(row.get("updated_at"))
        job_generation_jobs.append(row)
    active_job_generation_jobs = [
        row for row in job_generation_jobs if bool(row.get("is_active"))
    ]

    resolved_job_form = {
        "title": (job_form or {}).get("title", ""),
        "description": (job_form or {}).get("description", ""),
        "mandatory_skills": (job_form or {}).get("mandatory_skills", ""),
        "preferred_skills": (job_form or {}).get("preferred_skills", ""),
        "bulk_count": (job_form or {}).get("bulk_count", "10"),
        "bulk_title_prefix": (job_form or {}).get("bulk_title_prefix", ""),
    }

    context = _admin_ui_base_context(
        request,
        csrf_token=csrf_token,
        message=message,
        error=error,
        warnings=ui_warnings,
        active_nav="jobs",
    )
    context.update(
        {
            "jobs": job_rows,
            "job_page": job_page,
            "job_page_size": job_page_size,
            "job_pages": job_pages,
            "job_total": job_total,
            "job_form": resolved_job_form,
            "job_filters": {
                "query": raw_query,
                "skill": raw_skill,
                "date_from": raw_date_from,
                "date_to": raw_date_to,
                "sort_order": sort_order,
            },
            "job_generation_jobs": job_generation_jobs,
            "active_job_generation_jobs_count": len(active_job_generation_jobs),
            "job_generation_jobs_limit": JOB_GENERATION_JOBS_DEFAULT_LIMIT,
        }
    )

    response = TEMPLATES.TemplateResponse(request, "admin_jobs.html", context)
    _set_csrf_cookie_if_needed(response, csrf_token=csrf_token, should_set_cookie=should_set_cookie)
    _set_ui_variant_cookie_from_request_if_needed(request, response)
    return response


def _render_admin_candidates(
    request: Request,
    *,
    message: str | None = None,
    error: str | None = None,
    warnings: list[str] | None = None,
    candidate_page: int = 1,
    candidate_page_size: int = 10,
    candidate_form: dict[str, str] | None = None,
    candidate_filters: dict[str, str | None] | None = None,
) -> HTMLResponse:
    ui_warnings = list(warnings or [])
    csrf_token, should_set_cookie = _get_csrf_token(request)
    candidate_page = max(1, candidate_page)
    candidate_page_size = min(max(1, candidate_page_size), 50)

    raw_query = str((candidate_filters or {}).get("query") or "").strip()
    raw_skill = str((candidate_filters or {}).get("skill") or "").strip()
    raw_source = str((candidate_filters or {}).get("source") or "").strip().lower()
    raw_date_from = str((candidate_filters or {}).get("date_from") or "").strip()
    raw_date_to = str((candidate_filters or {}).get("date_to") or "").strip()
    raw_sort_order = str((candidate_filters or {}).get("sort_order") or "desc").strip().lower()

    sort_order = raw_sort_order
    if sort_order not in {"asc", "desc"}:
        sort_order = "desc"
        ui_warnings.append("Candidates filter sort order was invalid; defaulted to newest first.")

    created_from = _job_filter_date(raw_date_from, end_exclusive=False)
    if raw_date_from and created_from is None:
        ui_warnings.append("Candidates filter date_from was invalid; expected YYYY-MM-DD.")
        raw_date_from = ""

    created_to_exclusive = _job_filter_date(raw_date_to, end_exclusive=True)
    if raw_date_to and created_to_exclusive is None:
        ui_warnings.append("Candidates filter date_to was invalid; expected YYYY-MM-DD.")
        raw_date_to = ""

    if created_from and created_to_exclusive and created_from >= created_to_exclusive:
        ui_warnings.append("Candidates filter date range was invalid; ignored date filters.")
        created_from = None
        created_to_exclusive = None
        raw_date_from = ""
        raw_date_to = ""

    candidates_all = list_candidates(include_archived=False)
    source_options = sorted(
        {str(candidate.get("source_type") or "").strip() for candidate in candidates_all if str(candidate.get("source_type") or "").strip()}
    )
    query_lc = raw_query.lower()
    skill_lc = raw_skill.lower()
    filtered_candidates: list[dict[str, Any]] = []
    for candidate in candidates_all:
        display_name = _candidate_display_name(candidate)
        candidate_id = str(candidate.get("candidate_id") or "")
        source_type = str(candidate.get("source_type") or "")
        extracted_text = str(candidate.get("extracted_text") or "")
        created_at_value = _parse_iso_datetime_safe(candidate.get("created_at"))

        if query_lc:
            query_haystack = f"{display_name} {candidate_id} {extracted_text}".lower()
            if query_lc not in query_haystack:
                continue
        if skill_lc and skill_lc not in extracted_text.lower():
            continue
        if raw_source and source_type.lower() != raw_source:
            continue
        if created_from and created_at_value < created_from:
            continue
        if created_to_exclusive and created_at_value >= created_to_exclusive:
            continue

        row = dict(candidate)
        row["_display_name"] = display_name
        row["_created_at_sort"] = created_at_value
        filtered_candidates.append(row)

    filtered_candidates.sort(
        key=lambda item: (item["_created_at_sort"], int(item.get("id") or 0)),
        reverse=(sort_order == "desc"),
    )

    candidate_total = len(filtered_candidates)
    candidate_pages = max(1, (candidate_total + candidate_page_size - 1) // candidate_page_size)
    if candidate_page > candidate_pages:
        candidate_page = candidate_pages
    offset = (candidate_page - 1) * candidate_page_size
    candidates_page_items = filtered_candidates[offset: offset + candidate_page_size]

    candidate_options = candidates_all
    candidate_rows: list[dict[str, Any]] = []
    for candidate in candidates_page_items:
        row = _format_ui_timestamp_fields(
            dict(candidate),
            ("created_at", "updated_at", "deleted_at"),
        )
        row["display_name"] = str(candidate.get("_display_name") or _candidate_display_name(candidate))
        row["created_at_iso"] = str(candidate.get("created_at") or "")
        row.pop("_display_name", None)
        row.pop("_created_at_sort", None)
        candidate_rows.append(row)
    candidate_option_rows: list[dict[str, Any]] = []
    for candidate in candidate_options:
        row = _format_ui_timestamp_fields(
            candidate,
            ("created_at", "updated_at", "deleted_at"),
        )
        row["display_name"] = _candidate_display_name(candidate)
        candidate_option_rows.append(row)

    candidate_generation_jobs: list[dict[str, Any]] = []
    for job in _list_candidate_generation_job_responses(limit=CANDIDATE_GENERATION_JOBS_DEFAULT_LIMIT):
        row = dict(job)
        row["status_class"] = str(row.get("status") or "").strip().lower()
        row["created_at_display"] = _format_ui_datetime(row.get("created_at"))
        row["started_at_display"] = _format_ui_datetime(row.get("started_at"))
        row["finished_at_display"] = _format_ui_datetime(row.get("finished_at"))
        row["updated_at_display"] = _format_ui_datetime(row.get("updated_at"))
        candidate_generation_jobs.append(row)
    active_candidate_generation_jobs = [
        row for row in candidate_generation_jobs if bool(row.get("is_active"))
    ]

    resolved_candidate_form = {
        "candidate_id": (candidate_form or {}).get("candidate_id", ""),
        "resume_text": (candidate_form or {}).get("resume_text", ""),
    }

    context = _admin_ui_base_context(
        request,
        csrf_token=csrf_token,
        message=message,
        error=error,
        warnings=ui_warnings,
        active_nav="candidates",
    )
    context.update(
        {
            "candidates": candidate_rows,
            "candidate_page": candidate_page,
            "candidate_page_size": candidate_page_size,
            "candidate_pages": candidate_pages,
            "candidate_total": candidate_total,
            "candidate_options": candidate_option_rows,
            "candidate_form": resolved_candidate_form,
            "candidate_filters": {
                "query": raw_query,
                "skill": raw_skill,
                "source": raw_source,
                "date_from": raw_date_from,
                "date_to": raw_date_to,
                "sort_order": sort_order,
            },
            "candidate_source_options": source_options,
            "candidate_generation_jobs": candidate_generation_jobs,
            "active_candidate_generation_jobs_count": len(active_candidate_generation_jobs),
            "candidate_generation_jobs_limit": CANDIDATE_GENERATION_JOBS_DEFAULT_LIMIT,
        }
    )

    response = TEMPLATES.TemplateResponse(request, "admin_candidates.html", context)
    _set_csrf_cookie_if_needed(response, csrf_token=csrf_token, should_set_cookie=should_set_cookie)
    _set_ui_variant_cookie_from_request_if_needed(request, response)
    return response


def _render_admin_ux_analytics(
    request: Request,
    *,
    days: int = 7,
    route_filter: str | None = None,
    flow_id_filter: str | None = None,
    user_role_filter: str | None = None,
    steps: str | None = None,
    message: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    ui_warnings: list[str] = []
    csrf_token, should_set_cookie = _get_csrf_token(request)
    resolved_days = max(1, min(int(days), 30))
    route = str(route_filter or "").strip()
    if route and not route.startswith("/"):
        ui_warnings.append("Route filter must start with '/'; ignored invalid value.")
        route = ""
    flow_id = _sanitize_ui_event_text(flow_id_filter or "", max_length=120)
    user_role = _sanitize_ui_event_text(user_role_filter or "", max_length=20).upper()
    if user_role and user_role not in UI_TELEMETRY_ALLOWED_ROLES:
        ui_warnings.append("Role filter was invalid; showing all roles.")
        user_role = ""

    raw_steps = str(steps or "deep_link_open,form_start,form_submit,task_completed")
    parsed_steps = [_sanitize_ui_event_text(item, max_length=60).lower() for item in raw_steps.split(",")]
    parsed_steps = [step for step in parsed_steps if step in UI_TELEMETRY_ALLOWED_EVENTS]
    if not parsed_steps:
        parsed_steps = ["deep_link_open", "form_start", "form_submit", "task_completed"]
        ui_warnings.append("Steps filter had no valid events; default funnel steps were applied.")

    start_at, end_at = _ui_analytics_window(resolved_days)
    events = list_ui_events_window(
        start_at=start_at,
        end_at=end_at,
        route=route or None,
        flow_id=flow_id or None,
        user_role=user_role or None,
        limit=25000,
    )
    event_totals = list_ui_event_totals_by_name(
        start_at=start_at,
        end_at=end_at,
        route=route or None,
        flow_id=flow_id or None,
        user_role=user_role or None,
        limit=200,
    )
    route_totals = list_ui_event_totals_by_route(
        start_at=start_at,
        end_at=end_at,
        flow_id=flow_id or None,
        user_role=user_role or None,
        limit=120,
    )
    funnel = _build_ui_funnel_metrics(events=events, steps=parsed_steps)
    paths = _build_ui_path_metrics(events=events, limit=10)
    totals_map = {item["event_name"]: int(item["total"]) for item in event_totals}
    friction_totals = {
        "rage_click": totals_map.get("rage_click", 0),
        "backtrack": totals_map.get("backtrack", 0),
        "repeat_action": totals_map.get("repeat_action", 0),
        "abandon_hint": totals_map.get("abandon_hint", 0),
        "form_error": totals_map.get("form_error", 0),
    }
    journey_audit = _build_ui_journey_audit(
        events=events,
        totals_map=totals_map,
        funnel=funnel,
    )
    top_tasks = [
        item
        for item in event_totals
        if item["event_name"] in {"task_completed", "next_action_clicked", "form_submit", "nav_click", "search_submit"}
    ][:8]

    # Auto-sync computed backlog items into the database (preserves manual overrides).
    for bl_item in journey_audit.get("prioritized_backlog", []):
        try:
            create_ui_backlog_item(
                item_id=str(bl_item.get("item_id") or ""),
                title=str(bl_item.get("title") or ""),
                problem_statement=str(bl_item.get("problem_statement") or ""),
                root_cause=str(bl_item.get("root_cause") or ""),
                proposed_change=str(bl_item.get("proposed_change") or ""),
                success_metric=str(bl_item.get("success_metric") or ""),
                test_selector=str(bl_item.get("test_selector") or ""),
                evidence=str(bl_item.get("evidence") or ""),
                impact=str(bl_item.get("impact") or "med"),
                frequency=str(bl_item.get("frequency") or "med"),
                effort=str(bl_item.get("effort") or "med"),
                risk=str(bl_item.get("risk") or "low"),
                confidence=str(bl_item.get("confidence") or "med"),
                priority_score=int(bl_item.get("priority_score") or 0),
                created_by="auto-sync",
            )
        except Exception:
            logger.debug("Auto-sync backlog item skipped due to transient persistence issue", exc_info=True)

    context = _admin_ui_base_context(
        request,
        csrf_token=csrf_token,
        message=message,
        error=error,
        warnings=ui_warnings,
        active_nav="ux_analytics",
    )
    context.update(
        {
            "analytics_window": {
                "days": resolved_days,
                "start_at": start_at,
                "end_at": end_at,
            },
            "analytics_filters": {
                "route": route,
                "flow_id": flow_id,
                "user_role": user_role,
                "steps": ",".join(parsed_steps),
            },
            "funnel": funnel,
            "paths": paths,
            "event_totals": event_totals,
            "route_totals": route_totals,
            "friction_totals": friction_totals,
            "top_tasks": top_tasks,
            "events_sampled": len(events),
            "journey_audit": journey_audit,
        }
    )
    response = TEMPLATES.TemplateResponse(request, "admin_ux_analytics.html", context)
    _set_csrf_cookie_if_needed(response, csrf_token=csrf_token, should_set_cookie=should_set_cookie)
    _set_ui_variant_cookie_from_request_if_needed(request, response)
    return response


def _render_admin_settings(
    request: Request,
    *,
    message: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    csrf_token, should_set_cookie = _get_csrf_token(request)
    settings = get_openai_settings()
    context = _admin_ui_base_context(
        request,
        csrf_token=csrf_token,
        message=message,
        error=error,
        warnings=[],
        active_nav="settings",
    )
    context.update(
        {
            "runtime_contract": {
                "model": str(settings.get("model") or ""),
                "reasoning_effort": str(settings.get("reasoning_effort") or ""),
                "analysis_strict": bool(settings.get("analysis_strict")),
                "exact_model_required": bool(settings.get("exact_model_required")),
                "required_model": str(settings.get("required_model") or ""),
            },
            "queue_snapshot": {
                "name": get_queue_name(),
                "backlog": get_queue_length(),
            },
            "review_snapshot": {
                "open_total": count_reviews(status="OPEN"),
                "finalized_total": count_final_decisions(),
            },
            "ui_contract_routes": [
                "/ui/admin",
                "/ui/admin/jobs",
                "/ui/admin/candidates",
                "/ui/admin/screenings",
                "/ui/admin/reviews",
                "/ui/admin/ux",
                "/ui/admin/settings",
            ],
        }
    )
    response = TEMPLATES.TemplateResponse(request, "admin_settings.html", context)
    _set_csrf_cookie_if_needed(response, csrf_token=csrf_token, should_set_cookie=should_set_cookie)
    _set_ui_variant_cookie_from_request_if_needed(request, response)
    return response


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
    screening_cursor: str | None = None,
    screening_cursor_stack: list[str | None] | None = None,
    review_cursor: str | None = None,
    review_cursor_stack: list[str | None] | None = None,
    warnings: list[str] | None = None,
    job_form: dict[str, str] | None = None,
    candidate_form: dict[str, str] | None = None,
    top_candidates_result: dict[str, Any] | None = None,
    top_candidates_form: dict[str, Any] | None = None,
    active_nav: str = "dashboard",
    ui_focus: str = "",
    ui_page_mode: str = "dashboard",
    log_id: str | None = None,
) -> HTMLResponse:
    ui_warnings = list(warnings or [])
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
    resolved_ui_page_mode = _normalize_ui_page_mode(ui_page_mode)
    job_page = max(1, job_page)
    job_page_size = min(max(1, job_page_size), 50)
    candidate_page = max(1, candidate_page)
    candidate_page_size = min(max(1, candidate_page_size), 50)
    jobs_for_selection = list_jobs(include_archived=False)
    candidates_for_selection = list_candidates(include_archived=False)
    for candidate in candidates_for_selection:
        candidate["display_name"] = _candidate_display_name(candidate)

    screening_page = max(1, screening_page)
    screening_page_size = min(max(1, screening_page_size), 50)
    screening_total = count_screening_jobs()
    screening_pages = max(1, (screening_total + screening_page_size - 1) // screening_page_size)
    screening_state = _resolve_ui_list_pagination(
        request=request,
        label="Screenings",
        page=screening_page,
        page_size=screening_page_size,
        total=screening_total,
        cursor=screening_cursor,
        cursor_stack=list(screening_cursor_stack or []),
        page_param="screening_page",
        page_size_param="screening_page_size",
        cursor_param="screening_cursor",
        cursor_stack_param="screening_cursor_stack",
        fetch_offset=lambda page, page_size: list_screening_jobs_paginated(
            page,
            page_size,
            include_result=False,
        ),
        fetch_keyset=lambda page_size, cursor_created_at, cursor_id: list_screening_jobs_keyset(
            page_size,
            cursor_created_at=cursor_created_at,
            cursor_id=cursor_id,
            include_result=False,
        ),
        warnings=ui_warnings,
    )
    screening_page = int(screening_state["page"])
    screening_pages = max(screening_pages, screening_page)
    screening_rows = screening_state["items"]
    screening_candidate_names = _candidate_display_names(
        [str(item.get("candidate_id") or "") for item in screening_rows]
    )
    screening_result_map = list_screening_results_by_ids([int(item["id"]) for item in screening_rows])
    screening_review_map = list_reviews_by_screening_ids([item["id"] for item in screening_rows])
    screening_review_ids = [int(review["id"]) for review in screening_review_map.values()]
    screening_final_decision_map = list_final_decisions_by_review_ids(screening_review_ids)
    screening_recommendation_map = list_recommendation_packages_by_review_ids(screening_review_ids)
    screenings = [
        _screening_response(
            {
                **item,
                "result": item.get("result") if item.get("result") is not None else screening_result_map.get(int(item["id"])),
            },
            include_result=False,
            review=screening_review_map.get(item["id"]),
            final_decision=(
                screening_final_decision_map.get(int(screening_review_map[item["id"]]["id"]))
                if screening_review_map.get(item["id"])
                else None
            ),
            recommendation_package=(
                screening_recommendation_map.get(int(screening_review_map[item["id"]]["id"]))
                if screening_review_map.get(item["id"])
                else None
            ),
            candidate_display_name=screening_candidate_names.get(str(item.get("candidate_id") or "")),
        )
        for item in screening_rows
    ]
    screening_pagination_mode = str(screening_state["mode"])
    screening_prev_href = screening_state["prev_href"]
    screening_next_href = screening_state["next_href"]
    screening_cursor = str(screening_state["cursor"])
    screening_cursor_stack_token = str(screening_state["cursor_stack_token"])
    selected_screening_review: Dict[str, Any] | None = None
    selected_screening_final_decision: Dict[str, Any] | None = None
    selected_recommendation_package: Dict[str, Any] | None = None
    selected_why_panel: Dict[str, Any] = {}
    selected_verifier_summary: Dict[str, Any] = _empty_verifier_summary()
    selected_screening_result: Dict[str, Any] | None = None
    if screening and screening.get("id") is not None:
        selected_screening_result = _extract_screening_result_payload(screening.get("result"))
        selected_screening_review = get_review_by_screening_id(int(screening["id"]))
        if selected_screening_review:
            selected_recommendation_package = (
                get_recommendation_package_by_review_id(int(selected_screening_review["id"])) or None
            )
            selected_screening_final_decision = get_final_decision_by_review_id(int(selected_screening_review["id"]))
            selected_why_panel = _augment_why_panel_with_decision(
                _build_why_panel(selected_recommendation_package),
                _merge_decision_context(selected_screening_review.get("original_decision"), selected_screening_result),
            )
        elif selected_screening_result:
            selected_why_panel = _augment_why_panel_with_decision(
                _build_why_panel(None),
                _merge_decision_context({}, selected_screening_result),
            )
        # The admin detail renderer is synchronous, so bridge to the async-only
        # verifier summary path without forcing every UI route to become async.
        selected_verifier_summary = _run_async_for_sync_ui(
            lambda: _resolve_screening_verifier_summary(
                screening=screening,
                why_panel=selected_why_panel,
            )
        )
        screening = _screening_response(
            screening,
            include_result=True,
            review=selected_screening_review,
            final_decision=selected_screening_final_decision,
            recommendation_package=selected_recommendation_package,
            candidate_display_name=str(screening.get("candidate_display") or ""),
        )

    review_page = max(1, review_page)
    review_page_size = min(max(1, review_page_size), 50)
    review_total = count_reviews(status="OPEN")
    review_pages = max(1, (review_total + review_page_size - 1) // review_page_size)
    review_state = _resolve_ui_list_pagination(
        request=request,
        label="Reviews",
        page=review_page,
        page_size=review_page_size,
        total=review_total,
        cursor=review_cursor,
        cursor_stack=list(review_cursor_stack or []),
        page_param="review_page",
        page_size_param="review_page_size",
        cursor_param="review_cursor",
        cursor_stack_param="review_cursor_stack",
        fetch_offset=lambda page, page_size: list_reviews_paginated(
            page=page,
            page_size=page_size,
            status="OPEN",
        ),
        fetch_keyset=lambda page_size, cursor_created_at, cursor_id: list_reviews_keyset(
            page_size=page_size,
            status="OPEN",
            cursor_created_at=cursor_created_at,
            cursor_id=cursor_id,
        ),
        warnings=ui_warnings,
    )
    review_page = int(review_state["page"])
    review_pages = max(review_pages, review_page)
    open_review_rows = review_state["items"]
    review_ids = [int(item["id"]) for item in open_review_rows]
    review_candidate_names = _candidate_display_names(
        [str(item.get("candidate_id") or "") for item in open_review_rows]
    )
    principal = _principal_from_request(request) or {}
    current_admin_user_id = (
        int(principal["user_id"])
        if principal.get("user_id") is not None
        else None
    )
    screening_results = list_screening_results_by_ids([int(item["screening_id"]) for item in open_review_rows])
    assignment_map = list_review_assignments_by_review_ids(review_ids)
    final_decision_map = list_final_decisions_by_review_ids(review_ids)
    requirement_label_map = list_review_requirement_labels_by_review_ids(review_ids)
    recommendation_map: dict[int, Dict[str, Any]] = {}
    approvals_map: dict[int, list[Dict[str, Any]]] = {}
    overrides_map: dict[int, list[Dict[str, Any]]] = {}
    bias_incidents_map: dict[int, list[Dict[str, Any]]] = {}
    approval_state_map: dict[int, str] = {}
    for review_id in review_ids:
        recommendation_map[review_id] = get_recommendation_package_by_review_id(review_id) or {}
        approvals_map[review_id] = list_review_approvals(review_id)
        overrides_map[review_id] = list_review_overrides(review_id)
        bias_incidents_map[review_id] = list_bias_incidents(review_id)
        approval_state_map[review_id] = _approval_state_for_review(review_id)
    open_reviews = [
        _review_response(
            item,
            include_result=False,
            screening_result=screening_results.get(int(item["screening_id"])),
            assignment=assignment_map.get(int(item["id"])),
            final_decision=final_decision_map.get(int(item["id"])),
            assignment_events=list_review_assignment_events(int(item["id"]), limit=5),
            recommendation_package=recommendation_map.get(int(item["id"])),
            approvals=approvals_map.get(int(item["id"]), []),
            review_overrides=overrides_map.get(int(item["id"]), []),
            bias_incidents=bias_incidents_map.get(int(item["id"]), []),
            approval_state=approval_state_map.get(int(item["id"])),
            current_admin_user_id=current_admin_user_id,
            candidate_display_name=review_candidate_names.get(str(item.get("candidate_id") or "")),
            requirement_labels=requirement_label_map.get(int(item["id"]), []),
        )
        for item in open_review_rows
    ]
    borderline_reviews = [item for item in open_reviews if bool(item.get("is_borderline"))]
    review_pagination_mode = str(review_state["mode"])
    review_prev_href = review_state["prev_href"]
    review_next_href = review_state["next_href"]
    review_cursor = str(review_state["cursor"])
    review_cursor_stack_token = str(review_state["cursor_stack_token"])
    resolved_top_candidates_form = {
        "job_id": (top_candidates_form or {}).get("job_id", ""),
        "limit": (top_candidates_form or {}).get("limit", str(TOP_CANDIDATES_DEFAULT_LIMIT)),
    }
    policy_guardrail_state = get_policy_guardrail_state(POLICY_GUARDRAIL_SCOPE)
    policy_guardrail_incidents = list_policy_guardrail_incidents(
        scope_key=POLICY_GUARDRAIL_SCOPE,
        limit=5,
    )
    deliberation_release_summary = _build_deliberation_release_summary()
    deliberation_rollout_summary = deliberation_release_summary
    false_negative_tuning = _false_negative_tuning_summary()
    false_negative_feedback_recent = list(false_negative_tuning.get("recent_feedback") or [])[:8]
    false_negative_form_defaults = {
        "review_id": "",
        "target_scope": "BOTH",
        "recommended_credit": str(
            round(max(MATCHING_TRANSFERABLE_CREDIT, AUTO_REVIEW_TRANSFERABLE_CREDIT), 2)
        ),
        "outcome_action": "",
    }
    queue_length = get_queue_length()
    queue_name = get_queue_name()
    auto_approved_count = sum(
        1 for item in screenings if str(item.get("presentation", {}).get("status_label") or "") == "Auto-approved"
    )
    rejected_count = sum(
        1 for item in screenings if str(item.get("presentation", {}).get("status_label") or "") == "Rejected"
    )
    fairness_blocked_count = sum(
        1
        for item in open_reviews
        if str(item.get("presentation", {}).get("fairness_status_label") or "") == "Fairness review required"
    )
    dashboard_metric_cards: list[Dict[str, Any]] = []
    if queue_length is not None:
        dashboard_metric_cards.append(
            {
                "label": "Queue Backlog",
                "value": queue_length,
                "meta": f"Queue {queue_name}",
            }
        )
    dashboard_metric_cards.extend(
        [
            {
                "label": "Needs Review",
                "value": review_total,
                "meta": "Candidates waiting for a human decision",
            },
            {
                "label": "Auto-Approved",
                "value": auto_approved_count,
                "meta": "Ready to advance in this window",
            },
            {
                "label": "Rejected",
                "value": rejected_count,
                "meta": "Not moving forward in this window",
            },
            {
                "label": "Fairness-Blocked",
                "value": fairness_blocked_count,
                "meta": "Reviews currently blocked by fairness policy",
            },
        ]
    )
    dashboard_priority_items: list[Dict[str, Any]] = []
    if review_total > 0:
        dashboard_priority_items.append(
            {
                "label": f"{review_total} candidate{'s' if review_total != 1 else ''} need manual review",
                "href": "/ui/admin/reviews",
                "tone": "warning",
            }
        )
    if auto_approved_count > 0:
        dashboard_priority_items.append(
            {
                "label": f"{auto_approved_count} candidate{'s' if auto_approved_count != 1 else ''} auto-approved in this window",
                "href": "/ui/admin/screenings",
                "tone": "success",
            }
        )
    if rejected_count > 0:
        dashboard_priority_items.append(
            {
                "label": f"{rejected_count} candidate{'s' if rejected_count != 1 else ''} rejected in this window",
                "href": "/ui/admin/screenings",
                "tone": "danger",
            }
        )
    admin_users = list_users_by_role(ADMIN_ROLE, active_only=True)
    context = _admin_ui_base_context(
        request,
        csrf_token=csrf_token,
        message=message,
        error=error,
        warnings=ui_warnings,
        active_nav=active_nav,
    )
    context.update(
        {
            "admin_users": admin_users,
            "agent_order": agent_order,
            "agent_meta": agent_meta,
            "jobs_for_selection": jobs_for_selection,
            "candidates_for_selection": candidates_for_selection,
            "match": match,
            "screening": screening,
            "screening_review": selected_screening_review,
            "screening_final_decision": selected_screening_final_decision,
            "screening_recommendation_package": selected_recommendation_package,
            "screening_why_panel": selected_why_panel,
            "screening_verifier_summary": selected_verifier_summary,
            "screenings": screenings,
            "queue_length": queue_length,
            "queue_name": queue_name,
            "dashboard_metric_cards": dashboard_metric_cards,
            "dashboard_priority_items": dashboard_priority_items,
            "job_page": job_page,
            "job_page_size": job_page_size,
            "candidate_page": candidate_page,
            "candidate_page_size": candidate_page_size,
            "screening_page": screening_page,
            "screening_page_size": screening_page_size,
            "screening_pages": screening_pages,
            "screening_total": screening_total,
            "screening_pagination_mode": screening_pagination_mode,
            "screening_prev_href": screening_prev_href,
            "screening_next_href": screening_next_href,
            "screening_cursor": screening_cursor,
            "screening_cursor_stack_token": screening_cursor_stack_token,
            "review_page": review_page,
            "review_page_size": review_page_size,
            "review_pages": review_pages,
            "review_total": review_total,
            "review_pagination_mode": review_pagination_mode,
            "review_prev_href": review_prev_href,
            "review_next_href": review_next_href,
            "review_cursor": review_cursor,
            "review_cursor_stack_token": review_cursor_stack_token,
            "open_reviews": open_reviews,
            "borderline_reviews": borderline_reviews,
            "top_candidates_result": top_candidates_result,
            "top_candidates_form": resolved_top_candidates_form,
            "policy_guardrail_state": policy_guardrail_state,
            "policy_guardrail_incidents": policy_guardrail_incidents,
            "deliberation_release_summary": deliberation_release_summary,
            "deliberation_rollout_summary": deliberation_rollout_summary,
            "false_negative_tuning": false_negative_tuning,
            "false_negative_feedback_recent": false_negative_feedback_recent,
            "false_negative_form_defaults": false_negative_form_defaults,
            "ui_focus": ui_focus,
            "ui_page_mode": resolved_ui_page_mode,
            "admin_workspace_asset_url": f"/static/admin_workspace.js?v={ADMIN_WORKSPACE_ASSET_REV}",
        }
    )
    template_name = "index.html"
    if resolved_ui_page_mode == "screenings":
        template_name = "admin_screenings.html"
    elif resolved_ui_page_mode == "screening_detail":
        template_name = "admin_screening_detail.html"
    elif resolved_ui_page_mode == "reviews":
        template_name = "admin_reviews.html"
    response = TEMPLATES.TemplateResponse(
        request,
        template_name,
        {
            **context,
            "log_id": log_id,
        },
    )
    _set_csrf_cookie_if_needed(response, csrf_token=csrf_token, should_set_cookie=should_set_cookie)
    _set_ui_variant_cookie_from_request_if_needed(request, response)
    return response


def _parse_skills(raw: str) -> list[str]:
    if not raw:
        return []
    return [skill.strip() for skill in raw.split(",") if skill.strip()]


def _skills_to_csv(skills: list[str]) -> str:
    if not skills:
        return ""
    return ", ".join(skill.strip() for skill in skills if skill and skill.strip())


def _candidate_id_or_default(raw_candidate_id: str | None) -> str:
    candidate_id = (raw_candidate_id or "").strip()
    if candidate_id:
        return candidate_id[:100]
    return build_candidate_id("cand_ui")


def _parse_iso_datetime_safe(value: Any) -> datetime:
    raw = str(value or "").strip()
    if not raw:
        return datetime.min.replace(tzinfo=timezone.utc)

    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _appeal_eligibility_for_application(application: Dict[str, Any]) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    decision_marker = _parse_iso_datetime_safe(application.get("updated_at") or application.get("created_at"))
    if decision_marker == datetime.min.replace(tzinfo=timezone.utc):
        decision_marker = now
    window_expires_at = decision_marker + timedelta(days=APPEAL_WINDOW_DAYS)
    remaining = window_expires_at - now

    status = str(application.get("status") or "").upper()
    eligible_statuses = {
        ApplicationStatus.REJECTED.value,
        ApplicationStatus.ESCALATED.value,
        ApplicationStatus.CLOSED.value,
    }
    eligible = status in eligible_statuses and remaining.total_seconds() > 0
    if status == ApplicationStatus.APPEAL_SUBMITTED.value:
        eligible = False

    return {
        "eligible": eligible,
        "window_expires_at": window_expires_at.isoformat(),
        "days_remaining": max(0, int(remaining.total_seconds() // 86400)),
        "hours_remaining": max(0, int(remaining.total_seconds() // 3600)),
    }


def _sla_countdown_for_application(application: Dict[str, Any], *, sla_days: int = 7) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    created_at = _parse_iso_datetime_safe(application.get("created_at"))
    if created_at == datetime.min.replace(tzinfo=timezone.utc):
        created_at = now
    due_at = created_at + timedelta(days=sla_days)
    remaining = due_at - now
    return {
        "due_at": due_at.isoformat(),
        "is_overdue": remaining.total_seconds() < 0,
        "hours_remaining": int(remaining.total_seconds() // 3600),
    }


def _job_filter_date(raw: str | None, *, end_exclusive: bool) -> datetime | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    try:
        parsed = datetime.strptime(cleaned, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    if end_exclusive:
        parsed += timedelta(days=1)
    return parsed


def _format_ui_datetime(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""

    parsed = _parse_iso_datetime_safe(raw)
    if parsed == datetime.min.replace(tzinfo=timezone.utc):
        return raw
    localized = parsed.astimezone(SINGAPORE_TIMEZONE)
    return localized.strftime("%d %b %Y %I:%M:%S %p")


def _format_ui_timestamp_fields(row: Dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    payload = dict(row)
    for field_name in fields:
        if field_name in payload:
            payload[field_name] = _format_ui_datetime(payload.get(field_name))
    return payload


def _normalize_skill_display_values(*raw_values: Any) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()
    for raw_value in raw_values:
        if raw_value is None:
            continue
        if isinstance(raw_value, str):
            candidates = _parse_skills(raw_value)
        else:
            candidates = []
            if isinstance(raw_value, (list, tuple, set)):
                for item in raw_value:
                    if isinstance(item, str):
                        candidates.extend(_parse_skills(item) if "," in item else [item.strip()])
        for candidate in candidates:
            cleaned = str(candidate).strip()
            if not cleaned:
                continue
            key = cleaned.lower()
            if key in seen:
                continue
            seen.add(key)
            values.append(cleaned)
    return values


def _candidate_portal_job_row(job: Dict[str, Any]) -> dict[str, Any]:
    row = dict(job)
    primary_skills = _normalize_skill_display_values(
        row.get("mandatory_skills"),
        row.get("primary_skills"),
    )
    additional_skills = _normalize_skill_display_values(
        row.get("preferred_skills"),
        row.get("additional_skills"),
    )
    row["mandatory_skills"] = primary_skills
    row["preferred_skills"] = additional_skills
    row["display_primary_skills"] = ", ".join(primary_skills) if primary_skills else "None listed"
    row["display_additional_skills"] = ", ".join(additional_skills) if additional_skills else "None listed"
    return row


def _looks_like_candidate_name(value: str) -> bool:
    cleaned = re.sub(r"\s+", " ", value).strip(" -")
    if not cleaned or len(cleaned) > 60:
        return False
    if any(marker in cleaned for marker in {"@", "/", "\\", "|"}):
        return False
    if re.search(r"[0-9,:;!?]", cleaned):
        return False
    tokens = [token.strip(".'-") for token in cleaned.split() if token.strip(".'-")]
    if len(tokens) < 2 or len(tokens) > 4:
        return False
    return all(re.fullmatch(r"[A-Za-z][A-Za-z'.-]*", token) for token in tokens)


def _candidate_display_name(candidate: Dict[str, Any]) -> str:
    explicit_name = str(candidate.get("candidate_name") or "").strip()
    if explicit_name and _looks_like_candidate_name(explicit_name):
        return explicit_name[:120]

    fallback = str(candidate.get("candidate_id") or "Candidate")
    extracted_text = str(candidate.get("extracted_text") or "")
    if not extracted_text:
        return fallback

    ignored_headings = {
        "professional summary",
        "summary",
        "skills",
        "experience",
        "work experience",
        "education",
        "projects",
        "certifications",
    }
    ignored_labels = {
        "email",
        "phone",
        "location",
        "summary",
        "professional summary",
        "skills",
        "experience",
        "education",
    }

    for raw_line in extracted_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if ":" in line:
            label, value = line.split(":", 1)
            normalized_label = label.strip().lower()
            if normalized_label in {"name", "candidate", "candidate name"} and value.strip():
                name_value = value.strip()
                if _looks_like_candidate_name(name_value):
                    return name_value[:120]
                continue
            elif normalized_label in ignored_labels:
                continue

        normalized_line = re.sub(r"\s+", " ", line).strip(" -")
        if not normalized_line:
            continue
        if normalized_line.lower() in ignored_headings:
            continue
        if _looks_like_candidate_name(normalized_line):
            return normalized_line[:120]

    return fallback


def _candidate_display_names(candidate_ids: list[str]) -> Dict[str, str]:
    cleaned_ids = sorted({str(candidate_id).strip() for candidate_id in candidate_ids if str(candidate_id).strip()})
    if not cleaned_ids:
        return {}
    candidates = list_candidates_by_ids(cleaned_ids, include_archived=True)
    resolved: Dict[str, str] = {}
    for candidate_id in cleaned_ids:
        candidate = candidates.get(candidate_id)
        if isinstance(candidate, dict):
            resolved[candidate_id] = _candidate_display_name(candidate)
        else:
            resolved[candidate_id] = candidate_id
    return resolved


def _sanitize_ui_event_text(raw: Any, *, max_length: int = UI_TELEMETRY_MAX_FIELD_LENGTH) -> str:
    cleaned = re.sub(r"\s+", " ", str(raw or "").strip())
    if not cleaned:
        return ""
    if len(cleaned) > max_length:
        return cleaned[:max_length]
    return cleaned


def _sanitize_ui_event_metadata(raw: dict[str, Any]) -> dict[str, str | int | float | bool | None]:
    cleaned: dict[str, str | int | float | bool | None] = {}
    for idx, (raw_key, raw_value) in enumerate(raw.items()):
        if idx >= 24:
            break
        key = _sanitize_ui_event_text(raw_key, max_length=40)
        if not key or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,40}", key):
            continue
        if isinstance(raw_value, bool):
            cleaned[key] = raw_value
        elif raw_value is None:
            cleaned[key] = None
        elif isinstance(raw_value, int):
            cleaned[key] = int(raw_value)
        elif isinstance(raw_value, float):
            cleaned[key] = round(float(raw_value), 6)
        else:
            cleaned[key] = _sanitize_ui_event_text(raw_value, max_length=160)

    encoded = json.dumps(cleaned, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(encoded) <= UI_TELEMETRY_MAX_METADATA_BYTES:
        return cleaned

    # Keep deterministic key order while dropping tail entries to enforce payload bounds.
    for key in list(cleaned.keys())[::-1]:
        cleaned.pop(key, None)
        encoded = json.dumps(cleaned, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("utf-8")
        if len(encoded) <= UI_TELEMETRY_MAX_METADATA_BYTES:
            return cleaned
    return {}


def _normalize_ui_event_role(
    *,
    requested_role: str | None,
    principal: dict[str, Any] | None,
) -> str:
    if isinstance(principal, dict):
        principal_role = str(principal.get("role") or "").strip().upper()
        if principal_role in UI_TELEMETRY_ALLOWED_ROLES:
            return principal_role
    role = _sanitize_ui_event_text(requested_role, max_length=32).upper()
    if role in UI_TELEMETRY_ALLOWED_ROLES:
        return role
    return "ANONYMOUS"


def _normalize_ui_event_time(raw: str) -> str | None:
    parsed = _parse_iso_datetime_safe(raw)
    if parsed == datetime.min.replace(tzinfo=timezone.utc):
        return None
    now = datetime.now(timezone.utc)
    if parsed > now + timedelta(minutes=5):
        return None
    if parsed < now - timedelta(seconds=UI_TELEMETRY_MAX_EVENT_AGE_SECONDS):
        return None
    return parsed.isoformat()


def _build_ui_event_record(
    *,
    event: UiEventItem,
    principal: dict[str, Any] | None,
    request: Request,
) -> dict[str, Any]:
    event_name = _sanitize_ui_event_text(event.event_name, max_length=60).lower()
    if event_name not in UI_TELEMETRY_ALLOWED_EVENTS:
        _http_error(400, "UI_EVENT_INVALID", f"Unsupported event_name: {event_name}")

    route = _sanitize_ui_event_text(event.route, max_length=160)
    if not route.startswith("/"):
        _http_error(400, "UI_EVENT_INVALID_ROUTE", "route must start with '/'")

    surface = _sanitize_ui_event_text(event.surface, max_length=120).lower()
    flow_id = _sanitize_ui_event_text(event.flow_id, max_length=120)
    step_id = _sanitize_ui_event_text(event.step_id, max_length=120)
    entity_type = _sanitize_ui_event_text(event.entity_type, max_length=60).lower()
    if entity_type not in UI_TELEMETRY_ALLOWED_ENTITY_TYPES:
        _http_error(400, "UI_EVENT_INVALID_ENTITY_TYPE", "entity_type is not supported")
    device_class = _sanitize_ui_event_text(event.device_class, max_length=24).lower() or "unknown"
    if device_class not in UI_TELEMETRY_ALLOWED_DEVICE_CLASSES:
        device_class = "unknown"

    occurred_at = _normalize_ui_event_time(event.occurred_at)
    if not occurred_at:
        _http_error(400, "UI_EVENT_INVALID_TIME", "occurred_at is invalid or outside accepted retention window")

    user_role = _normalize_ui_event_role(requested_role=event.user_role, principal=principal)
    principal_user_id = principal.get("user_id") if isinstance(principal, dict) else None
    user_id_seed = str(principal_user_id) if principal_user_id is not None else str(event.user_id or "")
    session_seed = str(event.session_id or "").strip()
    if not session_seed and isinstance(principal, dict):
        session_seed = str(principal.get("session_id") or "").strip()
    if not session_seed:
        request_host = request.client.host if request.client else "unknown"
        user_agent = request.headers.get("user-agent", "")
        session_seed = f"{request_host}:{user_agent[:80]}"

    return {
        "occurred_at": occurred_at,
        "session_id_hash": _hash_ui_identifier(session_seed),
        "user_role": user_role,
        "user_id_hash": _hash_ui_identifier(user_id_seed),
        "route": route,
        "surface": surface,
        "event_name": event_name,
        "entity_type": entity_type,
        "entity_id_hash": _hash_ui_identifier(str(event.entity_id or "")),
        "flow_id": flow_id,
        "step_id": step_id,
        "device_class": device_class,
        "viewport_w": event.viewport_w,
        "viewport_h": event.viewport_h,
        "metadata": _sanitize_ui_event_metadata(event.metadata),
    }


def _ui_analytics_window(days: int) -> tuple[str, str]:
    resolved_days = max(1, min(int(days), 30))
    end_at = datetime.now(timezone.utc)
    start_at = end_at - timedelta(days=resolved_days)
    return start_at.isoformat(), end_at.isoformat()


def _build_ui_funnel_metrics(
    *,
    events: list[dict[str, Any]],
    steps: list[str],
) -> dict[str, Any]:
    normalized_steps = [step.strip().lower() for step in steps if step.strip()]
    if not normalized_steps:
        return {"steps": [], "session_count": 0, "conversion_rate": 0.0}

    sessions: dict[str, list[str]] = defaultdict(list)
    for event in events:
        session_key = str(event.get("session_id_hash") or "").strip()
        event_name = str(event.get("event_name") or "").strip().lower()
        if not session_key:
            continue
        sessions[session_key].append(event_name)

    step_sessions: list[set[str]] = [set() for _ in normalized_steps]
    for session_key, sequence in sessions.items():
        seq_idx = 0
        for step_idx, step_name in enumerate(normalized_steps):
            while seq_idx < len(sequence) and sequence[seq_idx] != step_name:
                seq_idx += 1
            if seq_idx >= len(sequence):
                break
            step_sessions[step_idx].add(session_key)
            seq_idx += 1

    first_step_count = len(step_sessions[0]) if step_sessions else 0
    final_step_count = len(step_sessions[-1]) if step_sessions else 0
    conversion_rate = (final_step_count / first_step_count) if first_step_count else 0.0
    step_rows: list[dict[str, Any]] = []
    previous_count = first_step_count
    for idx, step_name in enumerate(normalized_steps):
        reached_count = len(step_sessions[idx])
        step_conversion = (reached_count / previous_count) if previous_count else 0.0
        drop_off = max(previous_count - reached_count, 0)
        step_rows.append(
            {
                "step": step_name,
                "sessions_reached": reached_count,
                "drop_off_count": drop_off,
                "step_conversion_rate": round(step_conversion, 4),
            }
        )
        previous_count = reached_count

    return {
        "steps": step_rows,
        "session_count": len(sessions),
        "conversion_rate": round(conversion_rate, 4),
    }


def _build_ui_path_metrics(*, events: list[dict[str, Any]], limit: int = 10) -> list[dict[str, Any]]:
    sessions: dict[str, list[str]] = defaultdict(list)
    for event in events:
        session_key = str(event.get("session_id_hash") or "").strip()
        if not session_key:
            continue
        event_name = str(event.get("event_name") or "").strip().lower()
        if event_name:
            sessions[session_key].append(event_name)

    path_counter: Counter[str] = Counter()
    for sequence in sessions.values():
        if not sequence:
            continue
        compact: list[str] = []
        for item in sequence:
            if not compact or compact[-1] != item:
                compact.append(item)
        path_counter[" > ".join(compact[:10])] += 1

    results: list[dict[str, Any]] = []
    for path, count in path_counter.most_common(max(1, min(int(limit), 50))):
        results.append({"path": path, "sessions": int(count)})
    return results


def _ui_ratio_band(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "low"
    ratio = numerator / denominator
    if ratio >= 0.45:
        return "high"
    if ratio >= 0.2:
        return "med"
    return "low"


def _ui_priority_to_score(level: str) -> int:
    normalized = str(level or "").strip().lower()
    if normalized == "high":
        return 3
    if normalized == "med":
        return 2
    return 1


def _ui_entry_point_label(event: dict[str, Any]) -> str:
    route = str(event.get("route") or "").strip().lower()
    event_name = str(event.get("event_name") or "").strip().lower()
    step = str(event.get("step_id") or "").strip().lower()

    if "deep_link" in event_name or "querystring" in step:
        return "Deep Link"
    if "notification" in step or "email" in step or "push" in step:
        return "Notification"
    if event_name == "search_submit":
        return "Search Result"
    if route in {"/ui/login", "/ui"}:
        return "Landing Page"
    if route.startswith("/ui/candidate"):
        return "Candidate Portal"
    if route.startswith("/ui/admin"):
        return "Admin Console"
    return "Direct Route"


def _ui_readable_step_label(raw_step: str) -> str:
    cleaned = str(raw_step or "").strip().replace("_", " ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return "Unknown Step"
    return cleaned.title()


def _median_int(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(int(value) for value in values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return int((ordered[mid - 1] + ordered[mid]) / 2)


def _build_ui_prioritized_backlog(
    *,
    total_sessions: int,
    totals_map: dict[str, int],
    funnel: dict[str, Any],
    friction_hotspots: list[dict[str, Any]],
    repeated_steps: list[dict[str, Any]],
    median_time_to_first_action_ms: int,
) -> list[dict[str, Any]]:
    backlog: list[dict[str, Any]] = []

    def append_item(
        *,
        item_id: str,
        title: str,
        problem_statement: str,
        root_cause: str,
        proposed_change: str,
        success_metric: str,
        evidence: str,
        impact: str,
        frequency: str,
        effort: str,
        risk: str,
        confidence: str,
        test_selector: str = "",
    ) -> None:
        priority_score = (
            (_ui_priority_to_score(impact) * 4)
            + (_ui_priority_to_score(frequency) * 3)
            + (_ui_priority_to_score(confidence) * 2)
            - (_ui_priority_to_score(effort))
            - (_ui_priority_to_score(risk))
        )
        backlog.append(
            {
                "item_id": item_id,
                "title": title,
                "problem_statement": problem_statement,
                "root_cause": root_cause,
                "proposed_change": proposed_change,
                "success_metric": success_metric,
                "test_selector": test_selector,
                "evidence": evidence,
                "impact": impact,
                "frequency": frequency,
                "effort": effort,
                "risk": risk,
                "confidence": confidence,
                "priority_score": priority_score,
            }
        )

    rage_clicks = int(totals_map.get("rage_click", 0))
    backtracks = int(totals_map.get("backtrack", 0))
    form_errors = int(totals_map.get("form_error", 0))
    error_shown = int(totals_map.get("error_shown", 0))
    loading_shown = int(totals_map.get("loading_shown", 0))
    empty_states = int(totals_map.get("empty_state_viewed", 0))
    search_submit = int(totals_map.get("search_submit", 0))
    conversion_rate = float(funnel.get("conversion_rate") or 0.0)

    if rage_clicks > 0:
        append_item(
            item_id="discoverability-hidden-controls",
            title="Resolve Hidden Controls and Action Ambiguity",
            problem_statement=(
                "Users repeatedly click the same targets without progress, signaling discoverability friction."
            ),
            root_cause="Hidden controls or weak action hierarchy on high-traffic views.",
            proposed_change=(
                "Promote primary actions, normalize button variants, and add explicit hover/focus/disabled states."
            ),
            success_metric="Reduce rage_click events by at least 40% while maintaining completion volume.",
            evidence=f"rage_click={rage_clicks}; hotspots={len(friction_hotspots)} route(s).",
            impact="high",
            frequency=_ui_ratio_band(rage_clicks, max(total_sessions, 1)),
            effort="med",
            risk="med",
            confidence="high",
            test_selector="[data-step-id] button:not([aria-hidden])",
        )

    if backtracks > 0:
        append_item(
            item_id="navigation-backtrack",
            title="Reduce Backtracking via IA-Driven Navigation",
            problem_statement="Users navigate backward mid-flow, indicating unclear information architecture.",
            root_cause="Global and local navigation do not consistently match task mental models.",
            proposed_change="Use stable global anchors, contextual breadcrumbs, and quick-jump command entry.",
            success_metric="Reduce backtrack events by 30% and improve funnel step retention.",
            evidence=f"backtrack={backtracks}; funnel_conversion={(conversion_rate * 100):.2f}%.",
            impact="high",
            frequency=_ui_ratio_band(backtracks, max(total_sessions, 1)),
            effort="med",
            risk="low",
            confidence="high",
            test_selector=".admin-nav a, .breadcrumbs a",
        )

    if form_errors > 0:
        append_item(
            item_id="validation-recovery",
            title="Unify Validation Rules and Recovery Guidance",
            problem_statement="Form errors interrupt completion and force retries without clear recovery paths.",
            root_cause="Validation semantics and messaging are inconsistent between surfaces.",
            proposed_change=(
                "Standardize validation copy, inline field guidance, and error-to-next-step recovery messaging."
            ),
            success_metric="Drop form_error events by 35% and increase first-submit success rate.",
            evidence=f"form_error={form_errors}; error_shown={error_shown}.",
            impact="high",
            frequency=_ui_ratio_band(form_errors, max(total_sessions, 1)),
            effort="med",
            risk="low",
            confidence="high",
            test_selector="form [aria-invalid], .field-error",
        )

    if median_time_to_first_action_ms >= 4500:
        append_item(
            item_id="time-to-first-action",
            title="Lower Cognitive Load for First Action",
            problem_statement="Users are taking too long to initiate a meaningful action.",
            root_cause="Initial page hierarchy does not make the next best action obvious enough.",
            proposed_change=(
                "Elevate one primary CTA per surface, reduce competing controls, and tighten hero copy."
            ),
            success_metric="Lower median time_to_first_action by at least 25%.",
            evidence=f"median_time_to_first_action_ms={median_time_to_first_action_ms}.",
            impact="high",
            frequency="med",
            effort="low",
            risk="low",
            confidence="med",
            test_selector="[data-step-id*='primary'] button",
        )

    if loading_shown > 0 and error_shown > 0:
        append_item(
            item_id="system-status-feedback",
            title="Clarify System Status During Long Operations",
            problem_statement="Users see loading and error states often, but status transitions are not always explicit.",
            root_cause="Inconsistent progress and failure messaging across async workflows.",
            proposed_change="Normalize loading overlays, status pills, and retry guidance for every async action.",
            success_metric="Reduce abandon_hint and error_shown counts after loading sequences.",
            evidence=f"loading_shown={loading_shown}; error_shown={error_shown}.",
            impact="med",
            frequency=_ui_ratio_band(loading_shown + error_shown, max(total_sessions, 1)),
            effort="med",
            risk="low",
            confidence="med",
            test_selector="#loading-overlay, .status-pill",
        )

    if empty_states > 0:
        append_item(
            item_id="empty-state-next-step",
            title="Strengthen Empty-State Next Steps",
            problem_statement="Users land in empty states with limited guidance on next actions.",
            root_cause="Empty states describe absence but under-specify the shortest path forward.",
            proposed_change=(
                "Add role-aware next-step actions and contextual tips to each empty and cold-start state."
            ),
            success_metric="Increase progression from empty_state_viewed to form_start within same session.",
            evidence=f"empty_state_viewed={empty_states}; search_submit={search_submit}.",
            impact="med",
            frequency=_ui_ratio_band(empty_states, max(total_sessions, 1)),
            effort="low",
            risk="low",
            confidence="high",
            test_selector=".empty-state__actions a",
        )

    if repeated_steps:
        top_step = repeated_steps[0]
        append_item(
            item_id="repeated-step-optimization",
            title="Simplify Repeated High-Frequency Steps",
            problem_statement=(
                f"The step '{top_step['step_label']}' is repeatedly executed and likely carries avoidable friction."
            ),
            root_cause="High-frequency step requires too many decisions or repeats context setup.",
            proposed_change="Collapse repeated inputs into defaults/presets and preserve context between transitions.",
            success_metric="Lower repeats for the top step while preserving conversion.",
            evidence=f"top_repeated_step={top_step['step_label']}; repeats={top_step['total']}.",
            impact="med",
            frequency=_ui_ratio_band(int(top_step["total"]), max(total_sessions, 1)),
            effort="med",
            risk="med",
            confidence="med",
            test_selector="[data-step-id] form button[type='submit']",
        )

    if not backlog:
        append_item(
            item_id="baseline-instrumentation",
            title="Increase Journey Instrumentation Coverage",
            problem_statement="Telemetry volume is too low to derive high-confidence UX interventions.",
            root_cause="Insufficient events captured for core flows or low usage sample size.",
            proposed_change="Expand telemetry checkpoints for onboarding, errors, and completion milestones.",
            success_metric="Raise events_sampled and reach statistically meaningful route/session volume.",
            evidence=f"total_sessions={total_sessions}; event_count={sum(totals_map.values())}.",
            impact="med",
            frequency="low",
            effort="low",
            risk="low",
            confidence="low",
            test_selector="[data-ui-telemetry-enabled]",
        )

    backlog.sort(key=lambda item: (-int(item["priority_score"]), str(item["title"])))
    return backlog[:8]


def _compute_cognitive_load_index(
    *,
    events: list[dict[str, Any]],
    route_sessions: dict[str, int],
) -> list[dict[str, Any]]:
    """Compute a composite cognitive load score (0-100) per route.

    Four sub-scores (each 0-25):
      - TTFA:   median time-to-first-action per route
      - Rage:   rage_click count / sessions
      - Errors: form_error count / sessions
      - Repeats: (repeat_action + next_action_clicked) / sessions
    """
    from statistics import median

    route_ttfa: dict[str, list[int]] = {}
    route_rage: dict[str, int] = {}
    route_errors: dict[str, int] = {}
    route_repeats: dict[str, int] = {}

    for event in events:
        route = str(event.get("route") or "")
        if not route:
            continue
        event_name = str(event.get("event_name") or "")
        if event_name == "time_to_first_action":
            meta = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
            elapsed = meta.get("elapsed_ms")
            if elapsed is not None:
                route_ttfa.setdefault(route, []).append(max(0, min(int(elapsed), 120000)))
        elif event_name == "rage_click":
            route_rage[route] = route_rage.get(route, 0) + 1
        elif event_name == "form_error":
            route_errors[route] = route_errors.get(route, 0) + 1
        elif event_name in ("repeat_action", "next_action_clicked"):
            route_repeats[route] = route_repeats.get(route, 0) + 1

    def _normalize(value: float, ceiling: float) -> float:
        return min(25.0, round((value / ceiling) * 25.0, 1)) if ceiling > 0 else 0.0

    results: list[dict[str, Any]] = []
    all_routes = set(route_ttfa) | set(route_rage) | set(route_errors) | set(route_repeats)
    for route in all_routes:
        sessions = int(route_sessions.get(route, 0))
        if sessions <= 0:
            continue
        ttfa_values = route_ttfa.get(route, [])
        ttfa_score = _normalize(median(ttfa_values) if ttfa_values else 0, 10000)
        rage_score = _normalize(route_rage.get(route, 0) / sessions, 2.0)
        error_score = _normalize(route_errors.get(route, 0) / sessions, 2.0)
        repeat_score = _normalize(route_repeats.get(route, 0) / sessions, 2.0)
        composite = round(ttfa_score + rage_score + error_score + repeat_score, 1)
        results.append(
            {
                "route": route,
                "composite": composite,
                "ttfa_score": ttfa_score,
                "rage_score": rage_score,
                "error_score": error_score,
                "repeat_score": repeat_score,
                "sessions": sessions,
            }
        )
    results.sort(key=lambda r: (-float(r["composite"]), str(r["route"])))
    return results[:15]


def _build_ui_journey_audit(
    *,
    events: list[dict[str, Any]],
    totals_map: dict[str, int],
    funnel: dict[str, Any],
) -> dict[str, Any]:
    sessions: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        session_id = str(event.get("session_id_hash") or "").strip()
        if not session_id:
            continue
        sessions[session_id].append(event)

    role_counter: Counter[str] = Counter()
    device_counter: Counter[str] = Counter()
    role_device_counter: Counter[tuple[str, str]] = Counter()
    entry_point_counter: Counter[str] = Counter()
    repeated_step_counter: Counter[str] = Counter()
    route_sessions: Counter[str] = Counter()
    route_friction: dict[str, Counter[str]] = defaultdict(Counter)
    time_to_first_action_ms: list[int] = []
    friction_event_names = {"rage_click", "backtrack", "repeat_action", "form_error", "abandon_hint", "error_shown"}

    for session_events in sessions.values():
        ordered_events = sorted(
            session_events,
            key=lambda item: (_parse_iso_datetime_safe(item.get("occurred_at")), int(item.get("id") or 0)),
        )
        if not ordered_events:
            continue
        first_event = ordered_events[0]
        role = str(first_event.get("user_role") or "ANONYMOUS").upper()
        device = str(first_event.get("device_class") or "unknown").lower()

        role_counter[role] += 1
        device_counter[device] += 1
        role_device_counter[(role, device)] += 1
        entry_point_counter[_ui_entry_point_label(first_event)] += 1

        seen_routes = {str(event.get("route") or "").strip() for event in ordered_events if str(event.get("route") or "").strip()}
        for route in seen_routes:
            route_sessions[route] += 1

        for event in ordered_events:
            event_name = str(event.get("event_name") or "").strip().lower()
            route = str(event.get("route") or "").strip()
            step_id = str(event.get("step_id") or "").strip().lower()
            if event_name in {"repeat_action", "next_action_clicked", "form_submit"} and step_id:
                repeated_step_counter[step_id] += 1
            if event_name == "time_to_first_action":
                metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
                elapsed_raw = metadata.get("elapsed_ms")
                if isinstance(elapsed_raw, (int, float)):
                    elapsed_value = int(elapsed_raw)
                    if 0 <= elapsed_value <= 120000:
                        time_to_first_action_ms.append(elapsed_value)
            if route and event_name in friction_event_names:
                route_friction[route][event_name] += 1

    total_sessions = len(sessions)
    median_ttf_action_ms = _median_int(time_to_first_action_ms)
    role_rows = [
        {
            "role": role,
            "sessions": int(count),
            "share_pct": round((count / total_sessions) * 100, 2) if total_sessions else 0.0,
        }
        for role, count in role_counter.most_common()
    ]
    device_rows = [
        {
            "device": device,
            "sessions": int(count),
            "share_pct": round((count / total_sessions) * 100, 2) if total_sessions else 0.0,
        }
        for device, count in device_counter.most_common()
    ]
    role_device_rows = [
        {
            "role": role,
            "device": device,
            "sessions": int(count),
            "share_pct": round((count / total_sessions) * 100, 2) if total_sessions else 0.0,
        }
        for (role, device), count in sorted(
            role_device_counter.items(),
            key=lambda item: (-item[1], item[0][0], item[0][1]),
        )[:12]
    ]
    entry_points = [
        {
            "entry_point": label,
            "sessions": int(count),
            "share_pct": round((count / total_sessions) * 100, 2) if total_sessions else 0.0,
        }
        for label, count in entry_point_counter.most_common(8)
    ]
    repeated_steps = [
        {
            "step": step,
            "step_label": _ui_readable_step_label(step),
            "total": int(count),
        }
        for step, count in repeated_step_counter.most_common(10)
        if step not in {"querystring", "page_load", "browser_back"}
    ]
    friction_hotspots: list[dict[str, Any]] = []
    for route, signal_counts in route_friction.items():
        route_signal_total = int(sum(signal_counts.values()))
        session_count = int(route_sessions.get(route, 0))
        if route_signal_total <= 0:
            continue
        primary_signal = signal_counts.most_common(1)[0][0] if signal_counts else ""
        friction_hotspots.append(
            {
                "route": route,
                "signal_total": route_signal_total,
                "sessions": session_count,
                "signal_rate": round((route_signal_total / session_count), 3) if session_count else 0.0,
                "primary_signal": primary_signal,
            }
        )
    friction_hotspots.sort(
        key=lambda item: (-float(item["signal_rate"]), -int(item["signal_total"]), str(item["route"])),
    )

    cognitive_load_index = _compute_cognitive_load_index(
        events=events,
        route_sessions=dict(route_sessions),
    )

    backlog = _build_ui_prioritized_backlog(
        total_sessions=total_sessions,
        totals_map=totals_map,
        funnel=funnel,
        friction_hotspots=friction_hotspots,
        repeated_steps=repeated_steps,
        median_time_to_first_action_ms=median_ttf_action_ms,
    )

    top_friction_signal = ""
    top_friction_total = 0
    for key in ("rage_click", "backtrack", "repeat_action", "abandon_hint", "form_error", "error_shown"):
        value = int(totals_map.get(key, 0))
        if value > top_friction_total:
            top_friction_signal = key
            top_friction_total = value

    return {
        "summary": {
            "total_sessions": total_sessions,
            "median_time_to_first_action_ms": median_ttf_action_ms,
            "top_friction_signal": top_friction_signal,
            "top_friction_total": top_friction_total,
            "conversion_rate_pct": round(float(funnel.get("conversion_rate") or 0.0) * 100, 2),
            "drop_off_total": int(sum(int(step.get("drop_off_count") or 0) for step in funnel.get("steps", []))),
        },
        "role_breakdown": role_rows,
        "device_breakdown": device_rows,
        "role_device_matrix": role_device_rows,
        "entry_points": entry_points,
        "friction_hotspots": friction_hotspots[:10],
        "repeated_steps": repeated_steps[:8],
        "cognitive_load_index": cognitive_load_index,
        "prioritized_backlog": backlog,
    }


def _generation_warning_for_fallback(template_kind: str, exc: GenerationError) -> str:
    normalized_kind = "job" if template_kind == "job" else "resume"
    fallback_target = f"loaded a local fictional {normalized_kind} template."
    warning_by_code = {
        "OPENAI_NOT_CONFIGURED": f"GPT generation is unavailable because OPENAI_API_KEY is missing; {fallback_target}",
        "OPENAI_QUOTA_EXCEEDED": f"GPT generation hit OpenAI quota limits; {fallback_target}",
        "OPENAI_AUTH_FAILED": f"GPT generation failed OpenAI authentication; {fallback_target}",
        "OPENAI_RATE_LIMITED": f"GPT generation is rate-limited right now; {fallback_target}",
    }
    if exc.code == "OPENAI_INVALID_RESPONSE":
        reason = (exc.detail or "").strip().lower()
        reason_by_code = {
            "empty": f"GPT generation returned an empty response; {fallback_target}",
            "not_json": f"GPT generation returned non-JSON content; {fallback_target}",
            "wrong_type": f"GPT generation returned an unexpected JSON structure; {fallback_target}",
        }
        return reason_by_code.get(reason, f"GPT generation returned an invalid response format; {fallback_target}")
    return warning_by_code.get(exc.code, f"GPT generation failed; {fallback_target}")


async def _summarize_resume_upload_text(extracted_text: str) -> str:
    max_chars = int(os.getenv("MAX_TEXT_CHARS", "50000"))
    fallback_resume_text = extracted_text.strip()
    if len(fallback_resume_text) > max_chars:
        fallback_resume_text = fallback_resume_text[:max_chars]
    if not fallback_resume_text:
        _http_error(400, "RESUME_PARSE_FAILED", "Resume text is empty after parsing.")

    try:
        return await summarize_resume_text_for_storage(
            extracted_resume_text=extracted_text,
            max_resume_chars=max_chars,
        )
    except GenerationError as exc:
        logger.warning(
            "Resume upload summarization failed with code %s detail %s; using raw parsed text fallback",
            exc.code,
            (exc.detail or "none"),
        )
        return fallback_resume_text


def _create_candidate_with_generated_id(*, source_type: str, extracted_text: str) -> Dict[str, Any]:
    for _ in range(5):
        candidate_id = _normalize_candidate_id(build_candidate_id("cand_upload"))
        try:
            return create_candidate(candidate_id, source_type, extracted_text)
        except sqlite3.IntegrityError:
            continue
    _http_error(409, "CANDIDATE_EXISTS", "Failed to generate unique candidate_id")


async def _build_fictional_job_form() -> tuple[dict[str, str], str | None]:
    max_chars = min(int(os.getenv("MAX_TEXT_CHARS", "50000")), 12000)
    existing_titles = [
        str(j.get("title") or "").strip()
        for j in list_jobs(include_archived=False)
        if str(j.get("title") or "").strip()
    ]
    try:
        generated = await generate_job_draft(
            max_description_chars=max_chars,
            existing_titles=existing_titles,
        )
        return (
            {
                "title": generated.title,
                "description": generated.description,
                "mandatory_skills": _skills_to_csv(generated.mandatory_skills),
                "preferred_skills": _skills_to_csv(generated.preferred_skills),
            },
            None,
        )
    except GenerationError as exc:
        logger.warning(
            "UI fictional job generation failed with code %s detail %s",
            exc.code,
            (exc.detail or "none"),
        )
        return (
            {
                "title": FICTIONAL_JOB_FALLBACK["title"],
                "description": FICTIONAL_JOB_FALLBACK["description"],
                "mandatory_skills": _skills_to_csv(FICTIONAL_JOB_FALLBACK["mandatory_skills"]),
                "preferred_skills": _skills_to_csv(FICTIONAL_JOB_FALLBACK["preferred_skills"]),
            },
            _generation_warning_for_fallback("job", exc),
        )


async def _build_fictional_candidate_form(
    raw_candidate_id: str | None,
) -> tuple[dict[str, str], str | None]:
    max_chars = int(os.getenv("MAX_TEXT_CHARS", "50000"))
    candidate_id = _candidate_id_or_default(raw_candidate_id)
    existing_names = [
        str(c.get("candidate_name") or "").strip()
        for c in list_candidates(include_archived=False)
        if str(c.get("candidate_name") or "").strip()
    ]
    try:
        generated = await generate_candidates(
            GenerationRequest(
                role_target="Product Data Analyst",
                seniority="mid",
                experience_years=4,
                skills=["SQL", "Python", "A/B Testing", "Data Visualization"],
                location="Remote",
                count=1,
            ),
            max_resume_chars=max_chars,
            existing_names=existing_names,
        )
        return (
            {
                "candidate_id": candidate_id,
                "resume_text": generated[0].resume_text,
            },
            None,
        )
    except GenerationError as exc:
        logger.warning(
            "UI fictional resume generation failed with code %s detail %s",
            exc.code,
            (exc.detail or "none"),
        )
        return (
            {
                "candidate_id": candidate_id,
                "resume_text": FICTIONAL_RESUME_FALLBACK,
            },
            _generation_warning_for_fallback("resume", exc),
        )


async def _create_job(
    job_desc: JobDescription,
    *,
    created_by_user_id: int | None = None,
) -> Dict[str, Any]:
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
        created_by_user_id=created_by_user_id,
    )
    return created


async def _update_job(
    *,
    job_id: int,
    title: str,
    description: str,
    mandatory_skills: str,
    preferred_skills: str,
) -> Dict[str, Any]:
    if job_id <= 0:
        _http_error(400, "JOB_INVALID", "Job id must be >= 1")

    job = get_job(job_id, include_archived=True)
    if not job:
        _http_error(404, "JOB_NOT_FOUND", "Job not found")
    if job.get("archived_at"):
        _http_error(409, "JOB_ARCHIVED", "Archived jobs cannot be edited")

    job_desc = JobDescription(
        title=title.strip(),
        description=description.strip(),
        mandatory_skills=_parse_skills(mandatory_skills),
        preferred_skills=_parse_skills(preferred_skills),
    )

    try:
        job_requirements_output = await post_json(
            JOB_REQUIREMENT_URL,
            job_desc.model_dump(),
        )
    except Exception:
        logger.exception("Job requirement service call failed")
        _http_error(502, "JOB_REQUIREMENT_FAILED", "Job requirement service is unavailable")

    structured_requirements = job_requirements_output.get("structured_job_requirements", {})
    updated = update_job(
        job_id=job_id,
        title=job_desc.title,
        description=job_desc.description,
        mandatory_skills=job_desc.mandatory_skills,
        preferred_skills=job_desc.preferred_skills,
        structured_requirements=structured_requirements,
    )
    if not updated:
        _http_error(404, "JOB_NOT_FOUND", "Job not found")
    return updated


def _archive_job(job_id: int | str) -> Dict[str, Any]:
    job = _resolve_job_record(job_id, include_archived=True)
    job_id_int = int(job["id"])
    if has_active_screenings_for_job(job_id_int):
        _http_error(
            409,
            "JOB_HAS_ACTIVE_SCREENINGS",
            "Job has active screenings and cannot be archived",
        )
    if not archive_job(job_id_int):
        _http_error(404, "JOB_NOT_FOUND", "Job not found")
    archived = get_job(job_id_int, include_archived=True)
    if not archived:
        _http_error(404, "JOB_NOT_FOUND", "Job not found")
    return archived


def _purge_job(job_id: int | str) -> None:
    job = _resolve_job_record(job_id, include_archived=True)
    job_id_int = int(job["id"])
    if has_any_screenings_for_job(job_id_int):
        _http_error(409, "JOB_HAS_SCREENINGS", "Job has linked screenings; purge screenings first")
    if not purge_job(job_id_int):
        _http_error(404, "JOB_NOT_FOUND", "Job not found")


async def _create_candidate(
    candidate_id: str,
    resume_text: str,
    resume_file: UploadFile | None,
) -> Dict[str, Any]:
    candidate_id = _normalize_candidate_id(candidate_id)

    if resume_text and resume_file:
        _http_error(400, "CANDIDATE_INPUT_CONFLICT", "Provide either resume_text or resume_file, not both")

    try:
        if resume_file:
            extracted_upload_text = extract_text_from_upload(resume_file)
            extracted_text = await _summarize_resume_upload_text(extracted_upload_text)
            source_type = "file_ai_summary"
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
    candidate_id = _normalize_candidate_id(candidate_id)

    if resume_text and resume_file:
        _http_error(400, "CANDIDATE_INPUT_CONFLICT", "Provide either resume_text or resume_file, not both")

    if resume_file:
        source_type = "file_ai_summary"
        try:
            extracted_upload_text = extract_text_from_upload(resume_file)
        except ResumeParseError as exc:
            _http_error(400, "RESUME_PARSE_FAILED", str(exc))
        extracted_text = await _summarize_resume_upload_text(extracted_upload_text)
    elif resume_text:
        source_type = "text"
        extracted_text = validate_text_input(resume_text)
    else:
        _http_error(400, "RESUME_REQUIRED", "Resume text or file is required.")

    updated = update_candidate_resume(candidate_id, source_type, extracted_text)
    if not updated:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
    return updated


def _archive_candidate(candidate_id: str) -> Dict[str, Any]:
    normalized_candidate_id = _normalize_candidate_id(candidate_id)
    candidate = get_candidate(normalized_candidate_id, include_archived=True)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
    if has_active_screenings_for_candidate(normalized_candidate_id):
        _http_error(
            409,
            "CANDIDATE_HAS_ACTIVE_SCREENINGS",
            "Candidate has active screenings and cannot be archived",
        )
    if not archive_candidate(normalized_candidate_id):
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
    archived = get_candidate(normalized_candidate_id, include_archived=True)
    if not archived:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
    return archived


def _purge_candidate(candidate_id: str) -> None:
    normalized_candidate_id = _normalize_candidate_id(candidate_id)
    candidate = get_candidate(normalized_candidate_id, include_archived=True)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")
    if has_any_screenings_for_candidate(normalized_candidate_id):
        _http_error(
            409,
            "CANDIDATE_HAS_SCREENINGS",
            "Candidate has linked screenings; purge screenings first",
        )
    if not purge_candidate(normalized_candidate_id):
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")


async def _generate_candidates(request: CandidateGenerateRequest) -> list[Dict[str, Any]]:
    max_chars = int(os.getenv("MAX_TEXT_CHARS", "50000"))
    existing_names = [
        str(c.get("candidate_name") or "").strip()
        for c in list_candidates(include_archived=False)
        if str(c.get("candidate_name") or "").strip()
    ]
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
            existing_names=existing_names,
        )
    except GenerationError as exc:
        status = 503 if exc.code == "OPENAI_NOT_CONFIGURED" else 502
        logger.warning(
            "Candidate generation failed with code %s detail %s",
            exc.code,
            (exc.detail or "none"),
        )
        safe_messages = {
            "OPENAI_NOT_CONFIGURED": "Candidate generation is unavailable: model provider is not configured",
            "OPENAI_QUOTA_EXCEEDED": "Candidate generation is unavailable: OpenAI quota exceeded",
            "OPENAI_AUTH_FAILED": "Candidate generation is unavailable: OpenAI authentication failed",
            "OPENAI_RATE_LIMITED": "Candidate generation is temporarily rate-limited",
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


def _candidate_generation_job_response(job: Dict[str, Any]) -> Dict[str, Any]:
    requested_count = max(0, int(job.get("requested_count") or 0))
    created_count = max(0, int(job.get("created_count") or 0))
    failed_count = max(0, int(job.get("failed_count") or 0))
    processed_count = min(requested_count, created_count + failed_count)
    progress_pct = round((processed_count / requested_count) * 100.0, 2) if requested_count else 0.0
    status = str(job.get("status") or "").strip().upper() or CANDIDATE_GENERATION_JOB_STATUS_FAILED
    is_active = status in CANDIDATE_GENERATION_JOB_ACTIVE_STATUSES
    created_candidate_ids = list(job.get("created_candidate_ids") or [])
    return {
        "id": int(job["id"]),
        "public_id": job.get("public_id"),
        "status": status,
        "role_target": str(job.get("role_target") or ""),
        "seniority": str(job.get("seniority") or ""),
        "experience_years": job.get("experience_years"),
        "skills": list(job.get("skills") or []),
        "location": str(job.get("location") or ""),
        "requested_count": requested_count,
        "created_count": created_count,
        "failed_count": failed_count,
        "processed_count": processed_count,
        "progress_pct": progress_pct,
        "duplicate_retry_count": max(0, int(job.get("duplicate_retry_count") or 0)),
        "candidate_id_prefix": job.get("candidate_id_prefix"),
        "created_candidate_count": len(created_candidate_ids),
        "created_candidate_ids": created_candidate_ids,
        "error": str(job.get("error") or ""),
        "created_at": job.get("created_at"),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "updated_at": job.get("updated_at"),
        "created_at_display": _format_ui_datetime(job.get("created_at")),
        "started_at_display": _format_ui_datetime(job.get("started_at")),
        "finished_at_display": _format_ui_datetime(job.get("finished_at")),
        "updated_at_display": _format_ui_datetime(job.get("updated_at")),
        "is_active": is_active,
        "can_cancel": is_active,
    }


def _list_candidate_generation_job_responses(limit: int = CANDIDATE_GENERATION_JOBS_DEFAULT_LIMIT) -> list[Dict[str, Any]]:
    jobs = list_candidate_generation_jobs(limit=limit)
    return [_candidate_generation_job_response(job) for job in jobs]


def _job_generation_job_response(job: Dict[str, Any]) -> Dict[str, Any]:
    requested_count = max(0, int(job.get("requested_count") or 0))
    created_count = max(0, int(job.get("created_count") or 0))
    failed_count = max(0, int(job.get("failed_count") or 0))
    processed_count = min(requested_count, created_count + failed_count)
    progress_pct = round((processed_count / requested_count) * 100.0, 2) if requested_count else 0.0
    status = str(job.get("status") or "").strip().upper() or JOB_GENERATION_JOB_STATUS_FAILED
    is_active = status in JOB_GENERATION_JOB_ACTIVE_STATUSES
    created_job_ids = [int(value) for value in (job.get("created_job_ids") or [])]
    return {
        "id": int(job["id"]),
        "public_id": job.get("public_id"),
        "status": status,
        "title_prefix": str(job.get("title_prefix") or ""),
        "requested_count": requested_count,
        "created_count": created_count,
        "failed_count": failed_count,
        "processed_count": processed_count,
        "progress_pct": progress_pct,
        "duplicate_retry_count": max(0, int(job.get("duplicate_retry_count") or 0)),
        "created_job_count": len(created_job_ids),
        "created_job_ids": created_job_ids,
        "error": str(job.get("error") or ""),
        "created_at": job.get("created_at"),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "updated_at": job.get("updated_at"),
        "created_at_display": _format_ui_datetime(job.get("created_at")),
        "started_at_display": _format_ui_datetime(job.get("started_at")),
        "finished_at_display": _format_ui_datetime(job.get("finished_at")),
        "updated_at_display": _format_ui_datetime(job.get("updated_at")),
        "is_active": is_active,
        "can_cancel": is_active,
    }


def _list_job_generation_job_responses(limit: int = JOB_GENERATION_JOBS_DEFAULT_LIMIT) -> list[Dict[str, Any]]:
    jobs = list_job_generation_jobs(limit=limit)
    return [_job_generation_job_response(job) for job in jobs]


def _enqueue_candidate_generation_job(request: CandidateBulkGenerateRequest) -> Dict[str, Any]:
    job = create_candidate_generation_job(
        role_target=request.role_target,
        seniority=request.seniority,
        experience_years=request.experience_years,
        skills=request.skills,
        location=request.location,
        requested_count=request.count,
        candidate_id_prefix=request.candidate_id_prefix,
    )
    try:
        queue = get_candidate_generation_queue()
        queue.enqueue(run_candidate_generation_job, int(job["id"]))
    except Exception:
        logger.exception(
            "Candidate generation queue enqueue failed",
            extra={"candidate_generation_job_id": int(job["id"])},
        )
        set_candidate_generation_job_failed(
            int(job["id"]),
            "Queue unavailable. Please retry.",
        )
        _http_error(502, "QUEUE_FAILED", "Bulk candidate generation queue unavailable. Please retry.")
    return job


def _enqueue_job_generation_job(request: JobBulkGenerateRequest) -> Dict[str, Any]:
    job = create_job_generation_job(
        requested_count=request.count,
        title_prefix=request.title_prefix,
    )
    try:
        queue = get_candidate_generation_queue()
        queue.enqueue(run_job_generation_job, int(job["id"]))
    except Exception:
        logger.exception(
            "Job generation queue enqueue failed",
            extra={"job_generation_job_id": int(job["id"])},
        )
        set_job_generation_job_failed(
            int(job["id"]),
            "Queue unavailable. Please retry.",
        )
        _http_error(502, "QUEUE_FAILED", "Bulk job generation queue unavailable. Please retry.")
    return job


def _paginate(items: list[Dict[str, Any]], page: int, page_size: int, total: int) -> Dict[str, Any]:
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
    }


def _paginate_with_cursor(
    items: list[Dict[str, Any]],
    page: int,
    page_size: int,
    total: int,
    next_cursor: str | None,
    pagination_mode: str,
) -> Dict[str, Any]:
    payload = _paginate(items, page, page_size, total)
    payload["next_cursor"] = next_cursor
    payload["pagination_mode"] = pagination_mode
    return payload


def _encode_cursor_stack(stack: list[str | None]) -> str:
    trimmed_stack = stack[-CURSOR_STACK_MAX_ITEMS:]
    payload = json.dumps(trimmed_stack, ensure_ascii=True, separators=(",", ":"))
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")
    return encoded.rstrip("=")


def _decode_cursor_stack(token: str | None, label: str) -> list[str | None]:
    cleaned = (token or "").strip()
    if not cleaned:
        return []
    if len(cleaned) > CURSOR_STACK_MAX_CHARS:
        raise ValueError(
            f"{label} pagination history exceeds {CURSOR_STACK_MAX_CHARS} characters."
        )

    padding = "=" * (-len(cleaned) % 4)
    try:
        decoded_bytes = base64.urlsafe_b64decode(cleaned + padding)
    except (ValueError, binascii.Error) as exc:
        raise ValueError(f"{label} pagination history is not valid base64url.") from exc

    try:
        payload = json.loads(decoded_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} pagination history payload is invalid.") from exc

    if not isinstance(payload, list):
        raise ValueError(f"{label} pagination history must be a list.")
    if len(payload) > CURSOR_STACK_MAX_ITEMS:
        raise ValueError(
            f"{label} pagination history exceeds {CURSOR_STACK_MAX_ITEMS} items."
        )

    decoded_stack: list[str | None] = []
    for item in payload:
        if item is None:
            decoded_stack.append(None)
            continue
        if not isinstance(item, str):
            raise ValueError(
                f"{label} pagination history contains a non-string cursor entry."
            )
        if len(item) > CURSOR_MAX_CHARS:
            raise ValueError(
                f"{label} pagination history contains an oversized cursor entry."
            )
        try:
            _decode_cursor(item)
        except HTTPException as exc:
            raise ValueError(
                f"{label} pagination history contains an invalid cursor."
            ) from exc
        decoded_stack.append(item)
    return decoded_stack


def _normalize_ui_cursor(token: str | None, label: str, warnings: list[str]) -> str | None:
    cleaned = (token or "").strip()
    if not cleaned:
        return None
    try:
        _decode_cursor(cleaned)
    except HTTPException:
        warnings.append(f"{label} pagination cursor is invalid; showing first page.")
        return None
    return cleaned


def _parse_ui_cursor_context(
    screening_cursor_token: str | None,
    screening_stack_token: str | None,
    review_cursor_token: str | None,
    review_stack_token: str | None,
) -> tuple[str | None, list[str | None], str | None, list[str | None], list[str]]:
    warnings: list[str] = []
    screening_cursor = _normalize_ui_cursor(screening_cursor_token, "Screenings", warnings)
    review_cursor = _normalize_ui_cursor(review_cursor_token, "Reviews", warnings)

    try:
        screening_stack = _decode_cursor_stack(screening_stack_token, "Screenings")
    except ValueError:
        warnings.append("Screenings pagination history is invalid; reset cursor navigation.")
        screening_stack = []

    try:
        review_stack = _decode_cursor_stack(review_stack_token, "Reviews")
    except ValueError:
        warnings.append("Reviews pagination history is invalid; reset cursor navigation.")
        review_stack = []

    if screening_cursor is None and screening_stack:
        warnings.append("Screenings pagination history requires a cursor; reset cursor navigation.")
        screening_stack = []
    if review_cursor is None and review_stack:
        warnings.append("Reviews pagination history requires a cursor; reset cursor navigation.")
        review_stack = []

    return screening_cursor, screening_stack, review_cursor, review_stack, warnings


def _ui_build_query_href(request: Request, updates: dict[str, str | None]) -> str:
    params = dict(request.query_params)
    for key, value in updates.items():
        if value is None or value == "":
            params.pop(key, None)
        else:
            params[key] = value
    query = urlencode(params)
    base_path = request.url.path or "/ui"
    return f"{base_path}?{query}" if query else base_path


def _redirect_ui_get(
    request: Request,
    path: str,
    *,
    params: dict[str, str | int | None] | None = None,
    log_id: str | None = None,
) -> RedirectResponse:
    principal = _principal_from_request(request) or {}
    ui_variant, _ = _resolve_ui_variant(request, principal)
    target = _ui_href_with_variant(path, ui_variant=ui_variant)
    cleaned_params: dict[str, str] = {}
    for key, value in (params or {}).items():
        if value is None:
            continue
        normalized_value = str(value).strip()
        if not normalized_value:
            continue
        cleaned_params[str(key)] = normalized_value
    if log_id:
        cleaned_params["log_id"] = log_id

    if cleaned_params:
        joiner = "&" if "?" in target else "?"
        target = f"{target}{joiner}{urlencode(cleaned_params)}"
    response = RedirectResponse(url=target, status_code=303)
    _set_ui_variant_cookie_from_request_if_needed(request, response)
    return response


def _resolve_ui_list_pagination(
    *,
    request: Request,
    label: str,
    page: int,
    page_size: int,
    total: int,
    cursor: str | None,
    cursor_stack: list[str | None],
    page_param: str,
    page_size_param: str,
    cursor_param: str,
    cursor_stack_param: str,
    fetch_offset: Callable[[int, int], list[Dict[str, Any]]],
    fetch_keyset: Callable[[int, str | None, int | None], list[Dict[str, Any]]],
    warnings: list[str],
) -> dict[str, Any]:
    resolved_page = max(1, page)
    resolved_cursor = cursor.strip() if cursor else None
    resolved_stack = list(cursor_stack)
    pages = max(1, (total + page_size - 1) // page_size)

    if resolved_cursor and resolved_page != 1:
        warnings.append(f"{label} cursor pagination requires page=1; request was normalized.")
        resolved_page = 1
    if resolved_cursor is None and resolved_stack:
        warnings.append(f"{label} pagination history requires a cursor; reset cursor navigation.")
        resolved_stack = []

    pagination_mode = "offset"
    try:
        pagination_mode, _, resolved_cursor = _resolve_pagination_mode(
            resolved_page,
            page_size,
            resolved_cursor,
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        error_code = str(detail.get("error_code", ""))
        if error_code == "PAGINATION_CURSOR_REQUIRED":
            warnings.append(
                f"{label} page request exceeded offset threshold ({KEYSET_OFFSET_THRESHOLD_ROWS}); switched to cursor pagination."
            )
        else:
            warnings.append(f"{label} pagination parameters were invalid; showing first page.")
        pagination_mode = "keyset"
        resolved_page = 1
        resolved_cursor = None
        resolved_stack = []

    if pagination_mode == "offset":
        items = fetch_offset(resolved_page, page_size)
        prev_href = None
        if resolved_page > 1:
            prev_href = _ui_build_query_href(
                request,
                {
                    page_param: str(resolved_page - 1),
                    page_size_param: str(page_size),
                    cursor_param: None,
                    cursor_stack_param: None,
                },
            )
        next_href = None
        if resolved_page * page_size < total:
            next_href = _ui_build_query_href(
                request,
                {
                    page_param: str(resolved_page + 1),
                    page_size_param: str(page_size),
                    cursor_param: None,
                    cursor_stack_param: None,
                },
            )
        return {
            "items": items,
            "mode": "offset",
            "page": resolved_page,
            "pages": pages,
            "prev_href": prev_href,
            "next_href": next_href,
            "cursor": EMPTY_PAGINATION_CURSOR,
            "cursor_stack_token": EMPTY_PAGINATION_CURSOR,
        }

    cursor_created_at: str | None = None
    cursor_id: int | None = None
    if resolved_cursor:
        try:
            cursor_created_at, cursor_id = _decode_cursor(resolved_cursor)
        except HTTPException:
            warnings.append(f"{label} pagination cursor is invalid; showing first page.")
            resolved_cursor = None
            resolved_stack = []

    if resolved_cursor is None and resolved_stack:
        warnings.append(f"{label} pagination history requires a cursor; reset cursor navigation.")
        resolved_stack = []

    keyset_rows = fetch_keyset(page_size, cursor_created_at, cursor_id)
    has_next = len(keyset_rows) > page_size
    items = keyset_rows[:page_size]
    next_cursor = (
        _encode_cursor(items[-1]["created_at"], int(items[-1]["id"]))
        if has_next and items
        else None
    )

    prev_href = None
    if resolved_stack:
        prev_cursor = resolved_stack[-1]
        prev_stack = resolved_stack[:-1]
        prev_href = _ui_build_query_href(
            request,
            {
                page_param: "1",
                page_size_param: str(page_size),
                cursor_param: prev_cursor,
                cursor_stack_param: _encode_cursor_stack(prev_stack) if prev_stack else None,
            },
        )

    next_href = None
    if next_cursor:
        next_stack = resolved_stack + [resolved_cursor]
        next_href = _ui_build_query_href(
            request,
            {
                page_param: "1",
                page_size_param: str(page_size),
                cursor_param: next_cursor,
                cursor_stack_param: _encode_cursor_stack(next_stack),
            },
        )

    display_page = len(resolved_stack) + 1
    return {
        "items": items,
        "mode": "keyset",
        "page": display_page,
        "pages": max(pages, display_page),
        "prev_href": prev_href,
        "next_href": next_href,
        "cursor": resolved_cursor or "",
        "cursor_stack_token": _encode_cursor_stack(resolved_stack) if resolved_stack else "",
    }


def _encode_cursor(created_at: str, row_id: int) -> str:
    payload = json.dumps(
        {"created_at": created_at, "id": row_id},
        ensure_ascii=True,
        separators=(",", ":"),
    )
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")
    return encoded.rstrip("=")


def _decode_cursor(token: str) -> tuple[str, int]:
    cleaned = (token or "").strip()
    if not cleaned:
        _http_error(400, "PAGINATION_CURSOR_INVALID", "cursor is required")
    if len(cleaned) > CURSOR_MAX_CHARS:
        _http_error(400, "PAGINATION_CURSOR_INVALID", f"cursor exceeds {CURSOR_MAX_CHARS} characters")

    padding = "=" * (-len(cleaned) % 4)
    try:
        decoded_bytes = base64.urlsafe_b64decode(cleaned + padding)
    except (ValueError, binascii.Error):
        _http_error(400, "PAGINATION_CURSOR_INVALID", "cursor is not valid base64url")

    try:
        payload = json.loads(decoded_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        _http_error(400, "PAGINATION_CURSOR_INVALID", "cursor payload is invalid")

    if not isinstance(payload, dict) or set(payload.keys()) != {"created_at", "id"}:
        _http_error(400, "PAGINATION_CURSOR_INVALID", "cursor payload must contain created_at and id")

    created_at = payload.get("created_at")
    row_id = payload.get("id")
    if not isinstance(created_at, str) or not created_at.strip():
        _http_error(400, "PAGINATION_CURSOR_INVALID", "cursor created_at is invalid")
    if not isinstance(row_id, int) or row_id < 1:
        _http_error(400, "PAGINATION_CURSOR_INVALID", "cursor id is invalid")

    try:
        datetime.fromisoformat(created_at)
    except ValueError:
        _http_error(400, "PAGINATION_CURSOR_INVALID", "cursor created_at must be ISO-8601")

    return created_at, row_id


def _resolve_pagination_mode(page: int, page_size: int, cursor: str | None) -> tuple[str, int, str | None]:
    offset = (page - 1) * page_size
    cleaned_cursor = cursor.strip() if cursor else None

    if cleaned_cursor:
        if page != 1:
            _http_error(
                400,
                "PAGINATION_CONFLICT",
                "cursor pagination requires page=1",
            )
        return "keyset", offset, cleaned_cursor

    if offset > KEYSET_OFFSET_THRESHOLD_ROWS:
        _http_error(
            400,
            "PAGINATION_CURSOR_REQUIRED",
            "Offset is too large; use cursor pagination for this request.",
        )
    return "offset", offset, None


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


def _assign_review_to_admin(
    *,
    review_id: int,
    assignee_user_id: int,
    actor_user_id: int,
    note: str,
    expected_assignment_updated_at: str | None = None,
) -> Dict[str, Any]:
    review = get_review(review_id)
    if not review:
        _http_error(404, "REVIEW_NOT_FOUND", "Review case not found")
    if review["status"] != "OPEN":
        _http_error(409, "REVIEW_ALREADY_RESOLVED", "Review case is already resolved")

    assignee = get_user_by_id(assignee_user_id)
    if not assignee or not assignee.get("is_active"):
        _http_error(404, "ASSIGNEE_NOT_FOUND", "Assignee user not found")
    if assignee.get("role") != ADMIN_ROLE:
        _http_error(403, "ASSIGNEE_ROLE_INVALID", "Assignee must be an active admin user")

    actor = get_user_by_id(actor_user_id)
    if not actor or actor.get("role") != ADMIN_ROLE:
        _http_error(403, "ACTOR_ROLE_INVALID", "Assignment actor must be an active admin user")

    normalized_note = _normalize_assignment_note(note)
    normalized_expected_updated_at = _normalize_assignment_version_token(expected_assignment_updated_at)
    try:
        assignment = assign_review(
            review_id,
            assignee_user_id,
            actor_user_id,
            normalized_note,
            expected_updated_at=normalized_expected_updated_at,
        )
    except ValueError as exc:
        code = str(exc)
        if code == "ASSIGNMENT_VERSION_REQUIRED":
            _http_error(
                409,
                "ASSIGNMENT_VERSION_REQUIRED",
                "expected_assignment_updated_at is required when reassigning an already assigned review",
            )
        if code == "ASSIGNMENT_CONFLICT":
            _http_error(
                409,
                "ASSIGNMENT_CONFLICT",
                "Review assignment changed concurrently; refresh and retry with latest assignment version",
            )
        raise
    if not assignment:
        _http_error(404, "REVIEW_NOT_FOUND", "Review case not found")
    events = list_review_assignment_events(review_id, limit=10)
    return {
        "review_id": review_id,
        "assignment": assignment,
        "events": events,
    }


async def _finalize_review(
    *,
    review_id: int | str,
    actor_user_id: int,
    actor_email: str,
    action: str,
    reason: str,
    summary: str | None,
    require_assignment: bool = True,
) -> Dict[str, Any]:
    review = _resolve_review_record(review_id)
    review_id_int = int(review["id"])
    if review["status"] != "OPEN":
        _http_error(409, "REVIEW_ALREADY_RESOLVED", "Review case is already resolved")

    assignment = get_review_assignment(review_id_int)
    if require_assignment:
        if not assignment:
            _http_error(409, "REVIEW_ASSIGNMENT_REQUIRED", "Review must be assigned before finalization")
        if int(assignment["assignee_user_id"]) != actor_user_id:
            _http_error(403, "REVIEW_ASSIGNMENT_FORBIDDEN", "Only the assigned admin can finalize this review")

    existing_final_decision = get_final_decision_by_review_id(review_id_int)
    if existing_final_decision:
        _http_error(409, "FINAL_DECISION_EXISTS", "Final decision already recorded for this review")

    normalized_action = _normalize_review_action(action)
    normalized_reason = _normalize_final_reason(reason)

    screening_result = list_screening_results_by_ids([int(review["screening_id"])])
    screening_payload = screening_result.get(int(review["screening_id"]))
    final_summary, summary_metadata = await _resolve_final_summary_with_metadata(
        review=review,
        screening_result=screening_payload,
        final_action=normalized_action,
        final_reason=normalized_reason,
        summary=summary,
    )

    resolved = resolve_review_case(
        review_id=review_id_int,
        reviewer_action=normalized_action,
        reviewer_notes=normalized_reason,
        reviewer_id=actor_email,
    )
    if not resolved:
        _http_error(409, "REVIEW_ALREADY_RESOLVED", "Review case is already resolved")

    provenance = {
        "source": "api_admin_finalize",
        "assignment_required": require_assignment,
        "summary_generated": bool(summary_metadata.get("summary_generated")),
        "summary_source": summary_metadata.get("summary_source"),
        "summary_model_metadata": summary_metadata.get("summary_model_metadata", {}),
        "decision_support": summary_metadata.get("decision_support", {}),
    }
    try:
        final_decision = create_final_decision(
            review_id=review_id_int,
            screening_id=int(review["screening_id"]),
            job_id=int(review["job_id"]),
            candidate_id=str(review["candidate_id"]),
            final_action=normalized_action,
            final_reason=normalized_reason,
            final_summary=final_summary,
            provenance=provenance,
            decided_by_user_id=actor_user_id,
        )
    except sqlite3.IntegrityError:
        _http_error(409, "FINAL_DECISION_EXISTS", "Final decision already recorded for this review")

    events = list_review_assignment_events(review_id_int, limit=10)
    return _review_response(
        resolved,
        include_result=True,
        screening_result=screening_payload,
        assignment=assignment,
        final_decision=final_decision,
        assignment_events=events,
        requirement_labels=list_review_requirement_labels(review_id_int),
    )


def _resolve_review(
    review_id: int | str,
    reviewer_action: str,
    reviewer_id: str,
    reviewer_notes: str,
) -> Dict[str, Any]:
    review = _resolve_review_record(review_id)
    review_id_int = int(review["id"])
    if review["status"] != "OPEN":
        _http_error(409, "REVIEW_ALREADY_RESOLVED", "Review case is already resolved")

    normalized_action = _normalize_review_action(reviewer_action)
    normalized_reviewer_id = _normalize_reviewer_id(reviewer_id)
    normalized_notes = _normalize_reviewer_notes(reviewer_notes)

    resolved = resolve_review_case(
        review_id=review_id_int,
        reviewer_action=normalized_action,
        reviewer_notes=normalized_notes,
        reviewer_id=normalized_reviewer_id,
    )
    if not resolved:
        # Protect against a concurrent resolver racing this request.
        _http_error(409, "REVIEW_ALREADY_RESOLVED", "Review case is already resolved")
    return resolved


async def _create_match(job_id: int | str, candidate_id: str) -> Dict[str, Any]:
    normalized_candidate_id = _normalize_candidate_id(candidate_id)
    job = _resolve_job_record(job_id)
    job_id_int = int(job["id"])

    candidate = get_candidate(normalized_candidate_id)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")

    trace_id = str(uuid.uuid4())

    try:
        result = await run_orchestration_pipeline(
            job=job,
            candidate=candidate,
            trace_id=trace_id,
            job_id=str(job_id_int),
            post_json=post_json,
            mode="sync",
        )
        verification = await evaluate_and_verify_screening_recommendation(
            screening_id=0,
            job=job,
            candidate=candidate,
            screening_result=result.get("screening_result", {}),
            get_json=get_json,
            post_json=post_json,
            post_sse_stream=post_sse_json_stream,
        )
        apply_recommendation_verification_result(result=result, verification=verification)
    except Exception:
        logger.exception(
            "Synchronous matching failed",
            extra={"job_id": job_id_int, "candidate_id": normalized_candidate_id},
        )
        _http_error(502, "DOWNSTREAM_FAILED", "Downstream service failed")
    log_audit(trace_id, str(job_id_int), normalized_candidate_id, result["trace"])

    return create_match(job_id_int, normalized_candidate_id, result["screening_result"])


async def _create_screening(
    job_id: int | str,
    candidate_id: str,
    idempotency_key: str | None,
    log_id: str | None = None,
) -> Dict[str, Any]:
    normalized_candidate_id = _normalize_candidate_id(candidate_id)
    job = _resolve_job_record(job_id)
    job_id_int = int(job["id"])

    candidate = get_candidate(normalized_candidate_id)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")

    if idempotency_key:
        existing = find_screening_by_idempotency_key(idempotency_key, include_result=False)
        if existing:
            if existing["job_id"] != job_id_int or existing["candidate_id"] != normalized_candidate_id:
                _http_error(409, "IDEMPOTENCY_CONFLICT", "Idempotency key already used")
            return existing

    try:
        screening = create_screening_job(job_id_int, normalized_candidate_id, idempotency_key)
    except sqlite3.IntegrityError:
        if idempotency_key:
            existing = find_screening_by_idempotency_key(idempotency_key, include_result=False)
            if (
                existing
                and existing["job_id"] == job_id_int
                and existing["candidate_id"] == normalized_candidate_id
            ):
                return existing
            _http_error(409, "IDEMPOTENCY_CONFLICT", "Idempotency key already used")
        _http_error(409, "SCREENING_EXISTS", "Screening already exists")
    try:
        queue = get_queue()
        queue.enqueue(run_screening_job, screening["id"], None)
    except Exception:
        logger.exception("Queue enqueue failed", extra={"screening_id": screening["id"]})
        set_screening_job_failed(screening["id"], "Queue enqueue failed")
        _http_error(502, "QUEUE_FAILED", "Queue unavailable. Please retry.")

    return screening


async def _create_screenings_batch(
    job_id: int | str,
    candidate_ids: list[str],
    idempotency_key_prefix: str | None,
    log_id: str | None = None,
) -> list[Dict[str, Any]]:
    normalized_candidate_ids = _normalize_candidate_ids(candidate_ids)
    normalized_prefix = _normalize_idempotency_prefix(idempotency_key_prefix)

    job = _resolve_job_record(job_id)
    job_id_int = int(job["id"])

    for candidate_id in normalized_candidate_ids:
        candidate = get_candidate(candidate_id)
        if not candidate:
            _http_error(404, "CANDIDATE_NOT_FOUND", f"Candidate not found: {candidate_id}")

    existing_by_index: dict[int, Dict[str, Any]] = {}
    to_create: list[tuple[int, str, str | None]] = []
    for index, candidate_id in enumerate(normalized_candidate_ids):
        request_key = (
            _validate_idempotency_key(f"{normalized_prefix}-{index}")
            if normalized_prefix
            else None
        )
        if request_key:
            existing = find_screening_by_idempotency_key(request_key, include_result=False)
            if existing:
                if existing["job_id"] != job_id_int or existing["candidate_id"] != candidate_id:
                    _http_error(409, "IDEMPOTENCY_CONFLICT", "Idempotency key already used")
                existing_by_index[index] = existing
                continue
        to_create.append((index, candidate_id, request_key))

    created_ids: list[int] = []
    queue = get_queue()
    created_by_index: dict[int, Dict[str, Any]] = {}

    try:
        for index, candidate_id, request_key in to_create:
            screening = create_screening_job(job_id_int, candidate_id, request_key)
            created_ids.append(int(screening["id"]))
            queue.enqueue(run_screening_job, screening["id"], log_id)
            created_by_index[index] = screening
    except sqlite3.IntegrityError:
        try:
            purge_screening_jobs_by_ids(created_ids)
        except Exception:
            logger.exception("Batch rollback failed", extra={"created_ids": created_ids})
        _http_error(409, "SCREENING_EXISTS", "Screening already exists")
    except Exception:
        logger.exception("Batch queue enqueue failed", extra={"created_ids": created_ids})
        try:
            purge_screening_jobs_by_ids(created_ids)
        except Exception:
            logger.exception("Batch rollback failed", extra={"created_ids": created_ids})
        _http_error(502, "QUEUE_FAILED", "Queue unavailable. Please retry.")

    output: list[Dict[str, Any]] = []
    for index in range(len(normalized_candidate_ids)):
        if index in existing_by_index:
            output.append(existing_by_index[index])
            continue
        output.append(created_by_index[index])
    return output


async def _create_screenings_for_candidate_jobs(
    candidate_id: str,
    job_ids: list[int | str],
    idempotency_key_prefix: str | None,
    log_id: str | None = None,
) -> list[Dict[str, Any]]:
    normalized_candidate_id = _normalize_candidate_id(candidate_id)
    normalized_job_ids = _normalize_job_ids(job_ids)
    normalized_prefix = _normalize_idempotency_prefix(idempotency_key_prefix)

    candidate = get_candidate(normalized_candidate_id)
    if not candidate:
        _http_error(404, "CANDIDATE_NOT_FOUND", "Candidate not found")

    for job_id in normalized_job_ids:
        job = get_job(job_id)
        if not job:
            _http_error(404, "JOB_NOT_FOUND", f"Job not found: {job_id}")

    existing_by_index: dict[int, Dict[str, Any]] = {}
    to_create: list[tuple[int, int, str | None]] = []
    for index, job_id in enumerate(normalized_job_ids):
        request_key = (
            _validate_idempotency_key(f"{normalized_prefix}-{index}")
            if normalized_prefix
            else None
        )
        if request_key:
            existing = find_screening_by_idempotency_key(request_key, include_result=False)
            if existing:
                if existing["job_id"] != job_id or existing["candidate_id"] != normalized_candidate_id:
                    _http_error(409, "IDEMPOTENCY_CONFLICT", "Idempotency key already used")
                existing_by_index[index] = existing
                continue
        to_create.append((index, job_id, request_key))

    created_ids: list[int] = []
    queue = get_queue()
    created_by_index: dict[int, Dict[str, Any]] = {}

    try:
        for index, job_id, request_key in to_create:
            screening = create_screening_job(job_id, normalized_candidate_id, request_key)
            created_ids.append(int(screening["id"]))
            queue.enqueue(run_screening_job, screening["id"], None)
            created_by_index[index] = screening
    except sqlite3.IntegrityError:
        try:
            purge_screening_jobs_by_ids(created_ids)
        except Exception:
            logger.exception("Candidate-jobs batch rollback failed", extra={"created_ids": created_ids})
        _http_error(409, "SCREENING_EXISTS", "Screening already exists")
    except Exception:
        logger.exception("Candidate-jobs batch queue enqueue failed", extra={"created_ids": created_ids})
        try:
            purge_screening_jobs_by_ids(created_ids)
        except Exception:
            logger.exception("Candidate-jobs batch rollback failed", extra={"created_ids": created_ids})
        _http_error(502, "QUEUE_FAILED", "Queue unavailable. Please retry.")

    output: list[Dict[str, Any]] = []
    for index in range(len(normalized_job_ids)):
        if index in existing_by_index:
            output.append(existing_by_index[index])
            continue
        output.append(created_by_index[index])
    return output
def _archive_screening(screening_id: int | str) -> Dict[str, Any]:
    screening = _resolve_screening_record(
        screening_id,
        include_result=False,
        include_archived=True,
    )
    screening_id_int = int(screening["id"])
    if screening["status"] in {"QUEUED", "RUNNING"}:
        _http_error(409, "SCREENING_ACTIVE", "Active screening jobs cannot be archived")
    if not archive_screening_job(screening_id_int):
        _http_error(404, "SCREENING_NOT_FOUND", "Screening job not found")
    archived = get_screening_job(screening_id_int, include_result=False, include_archived=True)
    if not archived:
        _http_error(404, "SCREENING_NOT_FOUND", "Screening job not found")
    return archived


def _purge_screening(screening_id: int | str) -> None:
    screening = _resolve_screening_record(
        screening_id,
        include_result=False,
        include_archived=True,
    )
    screening_id_int = int(screening["id"])
    if screening["status"] in {"QUEUED", "RUNNING"}:
        _http_error(409, "SCREENING_ACTIVE", "Active screening jobs cannot be purged")
    if not screening.get("archived_at"):
        _http_error(
            409,
            "SCREENING_NOT_ARCHIVED",
            "Screening must be archived before it can be purged",
        )
    review = get_review_by_screening_id(screening_id_int)
    if review:
        final_decision = get_final_decision_by_review_id(int(review["id"]))
        message = "Screening has linked review history and cannot be purged"
        if final_decision:
            message = "Screening has linked review and final decision history and cannot be purged"
        _http_error(409, "SCREENING_HAS_REVIEW_HISTORY", message)
    if not purge_screening_job(screening_id_int):
        _http_error(404, "SCREENING_NOT_FOUND", "Screening job not found")

load_dotenv()
router = APIRouter()

MATCHING_PREFS_URL = "http://matching:8003/prefs"
INTERNAL_TOKEN = os.getenv("INTERNAL_SERVICE_AUTH_TOKEN")

@router.get("/api/prefs")
async def get_prefs(request: Request):
    headers = {
        "X-Internal-Service-Token": INTERNAL_TOKEN
    }

    async with httpx.AsyncClient() as client:
        res = await client.get(MATCHING_PREFS_URL, headers=headers)
        return res.json()

@router.post("/api/prefs")
async def update_prefs(request: Request):
    body = await request.json()

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            MATCHING_PREFS_URL,
            json=body,
            headers={
                "X-Internal-Service-Token": INTERNAL_TOKEN
            },
        )

    return resp.json()

from shared.logging import r
@router.get("/logs/{log_id}")
def get_logs(log_id: str):
    key = f"logs:{log_id}"
    try:
        raw_logs = r.lrange(key, 0, -1)
    except redis_exceptions.RedisError:
        # Live console logs are auxiliary UI data; treat Redis outages as empty logs
        # instead of surfacing an internal dependency failure to the browser.
        return []
    return [json.loads(log) for log in raw_logs]



app.include_router(router)

