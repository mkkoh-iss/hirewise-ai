"""Unsigned SSE deliberation bridge and verifier validation helpers."""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict

from services.orchestrator.client import ESCALATION_URL, SSE_EVALUATE_V2_STREAM_URL, SSE_EVALUATE_V2_URL

GetJson = Callable[..., Awaitable[Dict[str, Any]]]
PostJson = Callable[..., Awaitable[Dict[str, Any]]]
PostSseStream = Callable[..., Awaitable[Dict[str, Any]]]
StreamEventCallback = Callable[[Dict[str, Any]], Awaitable[None]]

RECOMMENDATION_STATUS_TRUSTED = "TRUSTED"
RECOMMENDATION_STATUS_UNTRUSTED = "UNTRUSTED_OUTPUT"
REVIEW_ALLOWED_ACTIONS = {"ACCEPT", "REJECT", "ESCALATE"}


@dataclass(slots=True)
class RecommendationVerification:
    trusted: bool
    verification_status: str
    errors: list[str]
    package: Dict[str, Any]
    package_id: str
    sse_version: str
    compatibility: Dict[str, Any] | None = None
    shadow_comparison: Dict[str, Any] | None = None
    primary_engine: str = "v2"
    shadow_mode_enabled: bool = False
    critical_shadow_mismatch: bool = False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


DELIBERATION_V3_ENABLED = _env_bool("DELIBERATION_V3_ENABLED", True)


async def _noop_stream_event_callback(_event: Dict[str, Any]) -> None:
    return None


async def _post_json_compat(
    post_json: PostJson,
    url: str,
    payload: Dict[str, Any],
    *,
    include_internal_auth: bool,
    **extra_kwargs: Any,
) -> Dict[str, Any]:
    try:
        return await post_json(
            url,
            payload,
            include_internal_auth=include_internal_auth,
            **extra_kwargs,
        )
    except TypeError:
        return await post_json(url, payload, **extra_kwargs)


async def _post_sse_stream_compat(
    post_sse_stream: PostSseStream,
    url: str,
    payload: Dict[str, Any],
    *,
    include_internal_auth: bool,
    event_callback: StreamEventCallback,
    **extra_kwargs: Any,
) -> Dict[str, Any]:
    try:
        return await post_sse_stream(
            url,
            payload,
            include_internal_auth=include_internal_auth,
            on_event=event_callback,
            **extra_kwargs,
        )
    except TypeError:
        try:
            return await post_sse_stream(url, payload, on_event=event_callback, **extra_kwargs)
        except TypeError:
            return await post_sse_stream(url, payload, event_callback=event_callback, **extra_kwargs)


def _string_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    values: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text:
            values.append(text)
    return values


def validate_recommendation_package_payload(
    package_payload: Dict[str, Any],
    *,
    expected_job_id: int | None = None,
    expected_candidate_id: str | None = None,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(package_payload, dict):
        return ["package must be an object"]

    if not str(package_payload.get("package_id") or "").strip():
        errors.append("package_id is required")

    decision = str(package_payload.get("final_action") or package_payload.get("decision") or "").strip().upper()
    if decision not in REVIEW_ALLOWED_ACTIONS:
        errors.append("decision is invalid")

    try:
        job_id = int(package_payload.get("job_id"))
    except (TypeError, ValueError):
        errors.append("job_id is invalid")
    else:
        if expected_job_id is not None and job_id != int(expected_job_id):
            errors.append("job_id mismatch")

    candidate_id = str(package_payload.get("candidate_id") or "").strip()
    if not candidate_id:
        errors.append("candidate_id is required")
    elif expected_candidate_id is not None and candidate_id != str(expected_candidate_id):
        errors.append("candidate_id mismatch")

    return errors


def _fallback_recommendation_payload(*, job: Dict[str, Any], candidate: Dict[str, Any], error: str) -> Dict[str, Any]:
    package_id = f"pkg-{uuid.uuid4().hex}"
    return {
        "package_id": package_id,
        "job_id": int(job.get("id") or 0),
        "candidate_id": str(candidate.get("candidate_id") or ""),
        "stage": "APPLICATION",
        "decision": "ESCALATE",
        "final_action": "ESCALATE",
        "council_recommendation": "ESCALATE",
        "council_confidence": 0.0,
        "score_components": {
            "merit_score": 0.0,
            "fairness_penalty_points": 0,
            "adjusted_score": 0.0,
            "confidence_score": 0.0,
        },
        "decision_summary": {
            "paragraph": "Decision ESCALATE is required because the deliberation package was unavailable or invalid.",
            "claim_refs": [],
            "unknown_refs": ["verifier-degraded"],
            "fairness_refs": [],
            "policy_ref": "verifier-audit",
            "summary_source": "derived_degraded",
            "generated_at": _utc_now_iso(),
        },
        "deliberation_v2": {
            "model_version": str(os.getenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")),
            "reasoning_effort": str(os.getenv("OPENAI_REASONING_EFFORT", "xhigh")),
            "rounds": [],
            "agent_assessments": [],
            "challenges": [],
            "rebuttals": [],
            "recommendation_revisions": [],
            "disagreements": [
                {
                    "disagreement_id": "verifier-degraded",
                    "topic": "deliberation_unavailable",
                    "positions": [error],
                    "severity": "CRITICAL",
                    "resolution_status": "UNRESOLVED",
                }
            ],
            "consensus": {
                "decision": "ESCALATE",
                "confidence": 0.0,
                "consensus_summary": error,
                "supporting_assessment_ids": [],
                "unresolved_disagreement_ids": ["verifier-degraded"],
                "justification_refs": [],
            },
            "timeline_cursor": None,
            "shadow_comparison": {},
        },
        "deliberation_v3": {
            "model_version": str(os.getenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")),
            "reasoning_effort": str(os.getenv("OPENAI_REASONING_EFFORT", "xhigh")),
            "rounds": [],
            "council_assessments": [],
            "challenges": [],
            "rebuttals": [],
            "recommendation_revisions": [],
            "conflicts": [
                {
                    "conflict_id": "verifier-degraded",
                    "round_index": 4,
                    "phase": "conflict_resolution",
                    "summary": error,
                    "agents": ["verifier"],
                    "severity": "CRITICAL",
                    "unresolved": True,
                    "disputed_points": [error],
                    "human_review_implication": "Verifier could not trust the deliberation payload.",
                    "source_challenge_ids": [],
                }
            ],
            "consensus": {
                "decision": "ESCALATE",
                "confidence": 0.0,
                "consensus_summary": error,
                "agreement_points": [],
                "supporting_assessment_ids": [],
                "unresolved_conflict_ids": ["verifier-degraded"],
                "justification_refs": [],
                "accept_justification": None,
                "reject_justification": None,
                "escalate_justification": error,
                "persistent_tensions": [error],
                "next_step": "Escalate to human review.",
            },
            "timeline_cursor": None,
            "shadow_comparison": {},
        },
        "verifier_refs": [],
        "timeline_events": [],
        "created_at": _utc_now_iso(),
    }


def _build_sse_evaluate_payload(
    *,
    screening_result: Dict[str, Any],
    job: Dict[str, Any],
    candidate: Dict[str, Any],
) -> Dict[str, Any]:
    trace = screening_result.get("reasoning_trace") if isinstance(screening_result.get("reasoning_trace"), dict) else {}
    job_review = trace.get("job_requirement_review") if isinstance(trace.get("job_requirement_review"), dict) else {}
    resume_review = trace.get("resume_analysis_review") if isinstance(trace.get("resume_analysis_review"), dict) else {}
    if not resume_review:
        resume_review = trace.get("resume_analysis") if isinstance(trace.get("resume_analysis"), dict) else {}
    matching_review = trace.get("matching_review") if isinstance(trace.get("matching_review"), dict) else {}
    fairness_review = trace.get("fairness_review") if isinstance(trace.get("fairness_review"), dict) else {}
    explanation_review = trace.get("explanation_review") if isinstance(trace.get("explanation_review"), dict) else {}

    return {
        "job_package": {
            "job_id": int(job.get("id") or screening_result.get("job_id") or 0),
            "job_family": str(job.get("title") or job.get("job_family") or "generalist"),
            "stage": "APPLICATION",
            "requirements": dict(job_review.get("structured_job_requirements") or job.get("structured_requirements") or {}),
            "role_success_profile": {
                "mandatory_skills": list(job.get("mandatory_skills") or []),
                "preferred_skills": list(job.get("preferred_skills") or []),
            },
            "created_at": str(job.get("created_at") or _utc_now_iso()),
        },
        "candidate_package": {
            "candidate_id": str(candidate.get("candidate_id") or screening_result.get("candidate_id") or ""),
            "resume_artifacts": [
                {
                    "source_type": str(candidate.get("source_type") or "resume"),
                    "text": str(candidate.get("extracted_text") or ""),
                }
            ],
            "portfolio_links": _string_list(candidate.get("portfolio_links")),
            "application_metadata": {},
            "stage_inputs": {},
        },
        "deliberation_inputs": {
            "stage_reviews": {
                "job_requirement_review": job_review,
                "resume_analysis_review": resume_review,
                "matching_review": matching_review,
                "fairness_review": fairness_review,
                "explanation_review": explanation_review,
            },
            "matching_score": dict(matching_review.get("matching_score") or {}),
            "fairness_audit": dict(fairness_review.get("fairness_audit") or {}),
            "explanation": dict(explanation_review.get("explanation") or {}),
        },
    }


async def evaluate_and_verify_screening_recommendation(
    *,
    screening_id: int,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    screening_result: Dict[str, Any],
    get_json: GetJson,
    post_json: PostJson,
    post_sse_stream: PostSseStream | None = None,
    stream_event_callback: StreamEventCallback | None = None,
) -> RecommendationVerification:
    """Verify the pipeline-produced screening result.

    With SSE deliberation removed and escalation running inside the pipeline,
    this function now packages and validates the already-computed result
    without making additional service calls.
    """
    del get_json, post_sse_stream, stream_event_callback  # No longer needed.

    reasoning_trace = screening_result.get("reasoning_trace") or {}
    escalation_decision = reasoning_trace.get("escalation_decision", {}).get("escalation_decision", {})
    if not escalation_decision:
        escalation_decision = screening_result.get("escalation_decision", {})

    final_action = str(
        escalation_decision.get("action")
        or screening_result.get("action")
        or "ESCALATE"
    ).strip().upper()
    if final_action not in REVIEW_ALLOWED_ACTIONS:
        final_action = "ESCALATE"

    package_id = f"pkg-{uuid.uuid4().hex}"
    package_payload: Dict[str, Any] = {
        "package_id": package_id,
        "screening_id": screening_id,
        "job_id": int(job.get("id") or screening_result.get("job_id") or 0),
        "candidate_id": str(candidate.get("candidate_id") or screening_result.get("candidate_id") or ""),
        "decision": final_action,
        "final_action": final_action,
        "score": screening_result.get("score", 0),
        "confidence": screening_result.get("confidence", 0),
        "escalation_decision": escalation_decision,
        "council_recommendation": final_action,
        "council_confidence": screening_result.get("confidence", 0),
        "verifier_refs": [],
        "timeline_events": [],
        "created_at": _utc_now_iso(),
    }

    validation_errors = validate_recommendation_package_payload(
        package_payload,
        expected_job_id=int(job.get("id") or screening_result.get("job_id") or 0),
        expected_candidate_id=str(candidate.get("candidate_id") or screening_result.get("candidate_id") or ""),
    )

    if validation_errors:
        fallback = _fallback_recommendation_payload(
            job=job,
            candidate=candidate,
            error="; ".join(validation_errors),
        )
        return RecommendationVerification(
            trusted=False,
            verification_status=RECOMMENDATION_STATUS_UNTRUSTED,
            errors=validation_errors,
            package=fallback,
            package_id=str(fallback.get("package_id") or package_id),
            sse_version="2.0.0",
            compatibility={},
            shadow_comparison={},
            primary_engine="v2",
            shadow_mode_enabled=False,
            critical_shadow_mismatch=False,
        )

    return RecommendationVerification(
        trusted=True,
        verification_status=RECOMMENDATION_STATUS_TRUSTED,
        errors=[],
        package=_strip_sensitive_fields(package_payload),
        package_id=package_id,
        sse_version="2.0.0",
        compatibility={},
        shadow_comparison={},
        primary_engine="v2",
        shadow_mode_enabled=False,
        critical_shadow_mismatch=False,
    )


_SENSITIVE_PACKAGE_KEYS = frozenset({
    "raw_deliberation_trace",
    "model_version",
    "reasoning_effort",
    "resume_text",
    "raw_resume",
    "openai_response",
})


def _strip_sensitive_fields(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Remove internal model traces and raw resume text from the package."""
    if not isinstance(payload, dict):
        return payload
    cleaned: Dict[str, Any] = {}
    for key, value in payload.items():
        if key in _SENSITIVE_PACKAGE_KEYS:
            continue
        if isinstance(value, dict):
            cleaned[key] = _strip_sensitive_fields(value)
        elif isinstance(value, list):
            cleaned[key] = [
                _strip_sensitive_fields(item) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            cleaned[key] = value
    return cleaned
