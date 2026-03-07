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
) -> Dict[str, Any]:
    try:
        return await post_json(url, payload, include_internal_auth=include_internal_auth)
    except TypeError:
        return await post_json(url, payload)


async def _post_sse_stream_compat(
    post_sse_stream: PostSseStream,
    url: str,
    payload: Dict[str, Any],
    *,
    include_internal_auth: bool,
    event_callback: StreamEventCallback,
) -> Dict[str, Any]:
    try:
        return await post_sse_stream(
            url,
            payload,
            include_internal_auth=include_internal_auth,
            event_callback=event_callback,
        )
    except TypeError:
        return await post_sse_stream(url, payload, event_callback=event_callback)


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

    score_components = package_payload.get("score_components")
    if not isinstance(score_components, dict):
        errors.append("score_components is required")

    deliberation = package_payload.get("deliberation_v2")
    if not isinstance(deliberation, dict):
        errors.append("deliberation_v2 is required")
    if isinstance(deliberation, dict):
        rounds = deliberation.get("rounds")
        if not isinstance(rounds, list) or len(rounds) != 3:
            errors.append("deliberation_v2.rounds must contain exactly 3 rounds")

    deliberation_v3 = package_payload.get("deliberation_v3")
    if DELIBERATION_V3_ENABLED and not isinstance(deliberation_v3, dict):
        errors.append("deliberation_v3 is required")
    if isinstance(deliberation_v3, dict):
        rounds = deliberation_v3.get("rounds")
        if not isinstance(rounds, list) or len(rounds) != 5:
            errors.append("deliberation_v3.rounds must contain exactly 5 rounds")
        council_assessments = deliberation_v3.get("council_assessments")
        if not isinstance(council_assessments, list) or len(council_assessments) < 6:
            errors.append("deliberation_v3.council_assessments must include all six agents")
        consensus = deliberation_v3.get("consensus")
        if not isinstance(consensus, dict):
            errors.append("deliberation_v3.consensus is required")

    explanation = package_payload.get("decision_summary")
    if explanation is not None and not isinstance(explanation, dict):
        errors.append("decision_summary must be an object when present")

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
    del get_json  # Unused in the unsigned verifier flow.

    payload = _build_sse_evaluate_payload(
        screening_result=screening_result,
        job=job,
        candidate=candidate,
    )
    event_callback = stream_event_callback or _noop_stream_event_callback
    use_stream = post_sse_stream is not None and _env_bool("DELIBERATION_V2_STREAM_ENABLED", True)

    try:
        if use_stream and post_sse_stream is not None:
            sse_response = await _post_sse_stream_compat(
                post_sse_stream,
                SSE_EVALUATE_V2_STREAM_URL,
                payload,
                include_internal_auth=True,
                event_callback=event_callback,
            )
        else:
            sse_response = await _post_json_compat(
                post_json,
                SSE_EVALUATE_V2_URL,
                payload,
                include_internal_auth=True,
            )
    except Exception as exc:  # noqa: BLE001
        package = _fallback_recommendation_payload(job=job, candidate=candidate, error=str(exc).strip() or "sse unavailable")
        return RecommendationVerification(
            trusted=False,
            verification_status=RECOMMENDATION_STATUS_UNTRUSTED,
            errors=["SSE_UNAVAILABLE"],
            package=package,
            package_id=str(package.get("package_id") or f"pkg-{uuid.uuid4().hex}"),
            sse_version="2.0.0",
            compatibility={},
            shadow_comparison={},
            primary_engine="v2",
            shadow_mode_enabled=False,
            critical_shadow_mismatch=False,
        )

    package_payload = dict(sse_response.get("package") or {})
    audit_event = sse_response.get("audit_event") if isinstance(sse_response.get("audit_event"), dict) else {}
    verifier_refs = _string_list(package_payload.get("verifier_refs"))
    audit_event_id = str(audit_event.get("event_id") or "").strip()
    if audit_event_id and audit_event_id not in verifier_refs:
        verifier_refs.append(audit_event_id)
    package_payload["verifier_refs"] = verifier_refs

    validation_errors = validate_recommendation_package_payload(
        package_payload,
        expected_job_id=int(job.get("id") or screening_result.get("job_id") or 0),
        expected_candidate_id=str(candidate.get("candidate_id") or screening_result.get("candidate_id") or ""),
    )

    if validation_errors:
        package = _fallback_recommendation_payload(
            job=job,
            candidate=candidate,
            error="; ".join(validation_errors),
        )
        package["verifier_refs"] = verifier_refs
        return RecommendationVerification(
            trusted=False,
            verification_status=RECOMMENDATION_STATUS_UNTRUSTED,
            errors=validation_errors,
            package=package,
            package_id=str(package.get("package_id") or f"pkg-{uuid.uuid4().hex}"),
            sse_version="2.0.0",
            compatibility={},
            shadow_comparison={},
            primary_engine="v2",
            shadow_mode_enabled=False,
            critical_shadow_mismatch=False,
        )

    score_components = package_payload.get("score_components") if isinstance(package_payload.get("score_components"), dict) else {}
    adjusted_score = score_components.get("adjusted_score", screening_result.get("score", 0.0))
    fairness_audit = payload["deliberation_inputs"].get("fairness_audit")
    explanation = payload["deliberation_inputs"].get("explanation")

    try:
        escalation_response = await _post_json_compat(
            post_json,
            ESCALATION_URL,
            {
                "adjusted_score": adjusted_score,
                "matching_score": payload["deliberation_inputs"].get("matching_score", {}),
                "fairness_audit": fairness_audit,
                "explanation": explanation,
                "explanation_review": payload["deliberation_inputs"]["stage_reviews"].get("explanation_review", {}),
                "sse_deliberation": {
                    "council_recommendation": package_payload.get("council_recommendation"),
                    "council_confidence": package_payload.get("council_confidence"),
                    "deliberation_v2": package_payload.get("deliberation_v2", {}),
                    "deliberation_v3": package_payload.get("deliberation_v3", {}),
                },
            },
            include_internal_auth=True,
        )
    except Exception as exc:  # noqa: BLE001
        fallback = _fallback_recommendation_payload(
            job=job,
            candidate=candidate,
            error=str(exc).strip() or "escalation unavailable",
        )
        fallback["verifier_refs"] = verifier_refs
        return RecommendationVerification(
            trusted=False,
            verification_status=RECOMMENDATION_STATUS_UNTRUSTED,
            errors=["ESCALATION_UNAVAILABLE"],
            package=fallback,
            package_id=str(fallback.get("package_id") or f"pkg-{uuid.uuid4().hex}"),
            sse_version="2.0.0",
            compatibility={},
            shadow_comparison={},
            primary_engine="v2",
            shadow_mode_enabled=False,
            critical_shadow_mismatch=False,
        )

    escalation_decision = dict(escalation_response.get("escalation_decision") or {})
    final_action = str(escalation_decision.get("action") or package_payload.get("decision") or "ESCALATE").upper()
    if final_action not in REVIEW_ALLOWED_ACTIONS:
        final_action = "ESCALATE"
    package_payload["final_action"] = final_action
    package_payload["decision"] = final_action
    package_payload["escalation_decision"] = escalation_decision
    package_payload["verifier_refs"] = verifier_refs
    package_payload.setdefault("timeline_events", [])

    return RecommendationVerification(
        trusted=True,
        verification_status=RECOMMENDATION_STATUS_TRUSTED,
        errors=[],
        package=package_payload,
        package_id=str(package_payload.get("package_id") or f"pkg-{uuid.uuid4().hex}"),
        sse_version="2.0.0",
        compatibility={},
        shadow_comparison={},
        primary_engine="v2",
        shadow_mode_enabled=False,
        critical_shadow_mismatch=False,
    )
