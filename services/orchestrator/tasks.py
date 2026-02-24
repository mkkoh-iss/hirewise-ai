"""Background tasks for screening jobs."""
from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Dict

from services.orchestrator.client import get_json, post_json
from services.orchestrator.db import (
    append_audit_chain_event,
    create_policy_guardrail_incident,
    create_recommendation_package,
    create_review_case_if_needed,
    get_screening_execution_context,
    list_policy_guardrail_incidents,
    list_screening_results_since,
    log_audit,
    resolve_policy_guardrail_incidents,
    set_screening_job_failed,
    set_screening_job_result,
    set_screening_job_running,
    upsert_policy_guardrail_state,
    update_review_constitution_metadata,
    update_screening_job_stage,
)
from services.orchestrator.engine import run_orchestration_pipeline
from services.orchestrator.recommendation_trust import (
    RECOMMENDATION_STATUS_UNTRUSTED,
    RecommendationVerification,
    evaluate_and_verify_screening_recommendation,
)

logger = logging.getLogger(__name__)

POLICY_GUARDRAIL_SCOPE = "GLOBAL"


def _read_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _read_int_env(name: str, default: int, *, minimum: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, value)


def _read_float_env(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_action(action: Any) -> str:
    return str(action or "").strip().upper() or "ESCALATE"


def _normalize_score_100(score: Any) -> float:
    if not isinstance(score, (int, float)):
        return 0.0
    value = float(score)
    if 0.0 <= value <= 1.0:
        value *= 100.0
    if value < 0.0:
        return 0.0
    if value > 100.0:
        return 100.0
    return value


def _extract_screening_result_payload(result_payload: Dict[str, Any] | None) -> Dict[str, Any]:
    if not isinstance(result_payload, dict):
        return {}
    nested = result_payload.get("screening_result")
    if isinstance(nested, dict):
        return nested
    return result_payload


def _extract_fairness_flags(screening_result: Dict[str, Any]) -> list[str]:
    trace = screening_result.get("reasoning_trace")
    if not isinstance(trace, dict):
        return []
    fairness_review = trace.get("fairness_review")
    if not isinstance(fairness_review, dict):
        return []
    fairness_audit = fairness_review.get("fairness_audit")
    if not isinstance(fairness_audit, dict):
        return []
    raw_flags = fairness_audit.get("flags")
    if not isinstance(raw_flags, list):
        return []
    flags: list[str] = []
    for item in raw_flags:
        cleaned = str(item).strip()
        if cleaned:
            flags.append(cleaned)
    return flags


def _default_guardrail_policy() -> Dict[str, Any]:
    return {
        "enabled": _read_bool_env("SCORING_GUARDRAIL_ENABLED", True),
        "rolling_window_days": _read_int_env("SCORING_GUARDRAIL_WINDOW_DAYS", 14, minimum=1),
        "min_sample_size": _read_int_env("SCORING_GUARDRAIL_MIN_SAMPLE_SIZE", 20, minimum=1),
        "acceptance_rate_floor": _read_float_env(
            "SCORING_GUARDRAIL_ACCEPTANCE_RATE_FLOOR",
            0.05,
            minimum=0.0,
            maximum=1.0,
        ),
        "rejection_rate_ceiling": _read_float_env(
            "SCORING_GUARDRAIL_REJECTION_RATE_CEILING",
            0.92,
            minimum=0.0,
            maximum=1.0,
        ),
        "median_score_floor": _read_float_env(
            "SCORING_GUARDRAIL_MEDIAN_SCORE_FLOOR",
            35.0,
            minimum=0.0,
            maximum=100.0,
        ),
        "fairness_flag_rate_ceiling": _read_float_env(
            "SCORING_GUARDRAIL_FAIRNESS_FLAG_RATE_CEILING",
            0.60,
            minimum=0.0,
            maximum=1.0,
        ),
        "action_on_breach": "FORCE_ESCALATE",
    }


def _resolve_guardrail_policy(verification: RecommendationVerification) -> Dict[str, Any]:
    policy = _default_guardrail_policy()
    source = "default"
    compatibility = verification.compatibility if isinstance(verification.compatibility, dict) else {}
    external = compatibility.get("scoring_guardrails")
    if isinstance(external, dict):
        source = "constitution"
        policy["enabled"] = bool(external.get("enabled", policy["enabled"]))
        try:
            policy["rolling_window_days"] = max(1, int(external.get("rolling_window_days", policy["rolling_window_days"])))
        except (TypeError, ValueError):
            pass
        try:
            policy["min_sample_size"] = max(1, int(external.get("min_sample_size", policy["min_sample_size"])))
        except (TypeError, ValueError):
            pass
        for key in (
            "acceptance_rate_floor",
            "rejection_rate_ceiling",
            "median_score_floor",
            "fairness_flag_rate_ceiling",
        ):
            raw = external.get(key)
            if isinstance(raw, (int, float)):
                policy[key] = float(raw)
        action_on_breach = str(external.get("action_on_breach") or "").strip().upper()
        if action_on_breach in {"FORCE_ESCALATE", "BLOCK_AUTO_DECISIONS"}:
            policy["action_on_breach"] = action_on_breach
    policy["policy_source"] = source
    policy["policy_version"] = verification.constitution_version or "unknown"
    policy["policy_hash"] = verification.constitution_hash or ""
    return policy


def _compute_guardrail_metrics(items: list[Dict[str, Any]]) -> Dict[str, Any]:
    action_counts = {"ACCEPT": 0, "REJECT": 0, "ESCALATE": 0}
    scores: list[float] = []
    fairness_flagged = 0
    for item in items:
        screening_result = _extract_screening_result_payload(item.get("result"))
        if not screening_result:
            continue
        action = _normalize_action(screening_result.get("action"))
        if action not in action_counts:
            action = "ESCALATE"
        action_counts[action] += 1
        score = _normalize_score_100(screening_result.get("score"))
        scores.append(score)
        if _extract_fairness_flags(screening_result):
            fairness_flagged += 1

    sample_size = int(sum(action_counts.values()))
    if sample_size <= 0:
        return {
            "sample_size": 0,
            "acceptance_rate": 0.0,
            "rejection_rate": 0.0,
            "escalation_rate": 0.0,
            "median_score": 0.0,
            "fairness_flag_rate": 0.0,
            "action_counts": action_counts,
        }
    return {
        "sample_size": sample_size,
        "acceptance_rate": action_counts["ACCEPT"] / float(sample_size),
        "rejection_rate": action_counts["REJECT"] / float(sample_size),
        "escalation_rate": action_counts["ESCALATE"] / float(sample_size),
        "median_score": float(median(scores)) if scores else 0.0,
        "fairness_flag_rate": fairness_flagged / float(sample_size),
        "action_counts": action_counts,
    }


def _evaluate_guardrail_status(metrics: Dict[str, Any], policy: Dict[str, Any]) -> tuple[str, list[str]]:
    if not bool(policy.get("enabled")):
        return "DISABLED", []

    sample_size = int(metrics.get("sample_size") or 0)
    min_sample_size = int(policy.get("min_sample_size") or 1)
    if sample_size < min_sample_size:
        return "HEALTHY", []

    triggered_rules: list[str] = []
    if float(metrics.get("acceptance_rate") or 0.0) < float(policy.get("acceptance_rate_floor") or 0.0):
        triggered_rules.append("ACCEPTANCE_RATE_BELOW_FLOOR")
    if float(metrics.get("rejection_rate") or 0.0) > float(policy.get("rejection_rate_ceiling") or 1.0):
        triggered_rules.append("REJECTION_RATE_ABOVE_CEILING")
    if float(metrics.get("median_score") or 0.0) < float(policy.get("median_score_floor") or 0.0):
        triggered_rules.append("MEDIAN_SCORE_BELOW_FLOOR")
    if float(metrics.get("fairness_flag_rate") or 0.0) > float(policy.get("fairness_flag_rate_ceiling") or 1.0):
        triggered_rules.append("FAIRNESS_FLAG_RATE_ABOVE_CEILING")

    if triggered_rules:
        return "BREACHED", triggered_rules
    return "HEALTHY", []


def _compose_guardrail_explanation(existing_explanation: str) -> str:
    note = (
        "Policy-level scoring guardrail detected unhealthy decision distribution; "
        "auto decision changed to manual review."
    )
    cleaned = (existing_explanation or "").strip()
    if not cleaned:
        return note
    if note.lower() in cleaned.lower():
        return cleaned
    return f"{cleaned} {note}"


def _apply_policy_guardrail(
    *,
    result: Dict[str, Any],
    verification: RecommendationVerification,
) -> None:
    policy = _resolve_guardrail_policy(verification)
    now = datetime.now(timezone.utc)
    window_days = int(policy.get("rolling_window_days") or 14)
    window_started_at = (now - timedelta(days=window_days)).isoformat()
    window_ended_at = now.isoformat()

    screening_rows = list_screening_results_since(since_created_at=window_started_at)
    screening_rows.append(
        {
            "id": 0,
            "job_id": int(result.get("screening_result", {}).get("job_id") or 0),
            "candidate_id": str(result.get("screening_result", {}).get("candidate_id") or ""),
            "result": dict(result),
            "created_at": window_ended_at,
        }
    )
    metrics = _compute_guardrail_metrics(screening_rows)
    status, triggered_rules = _evaluate_guardrail_status(metrics, policy)

    state_payload = upsert_policy_guardrail_state(
        scope_key=POLICY_GUARDRAIL_SCOPE,
        status=status,
        policy_version=str(policy.get("policy_version") or "unknown"),
        policy_hash=str(policy.get("policy_hash") or ""),
        policy_source=str(policy.get("policy_source") or "default"),
        window_started_at=window_started_at,
        window_ended_at=window_ended_at,
        sample_size=int(metrics["sample_size"]),
        acceptance_rate=float(metrics["acceptance_rate"]),
        rejection_rate=float(metrics["rejection_rate"]),
        escalation_rate=float(metrics["escalation_rate"]),
        median_score=float(metrics["median_score"]),
        fairness_flag_rate=float(metrics["fairness_flag_rate"]),
        triggered_rules=list(triggered_rules),
    )

    guardrail_trace_payload = {
        "scope": POLICY_GUARDRAIL_SCOPE,
        "status": status,
        "triggered_rules": list(triggered_rules),
        "policy_version": str(policy.get("policy_version") or "unknown"),
        "policy_hash": str(policy.get("policy_hash") or ""),
        "policy_source": str(policy.get("policy_source") or "default"),
        "window_started_at": window_started_at,
        "window_ended_at": window_ended_at,
        "metrics": metrics,
    }

    screening_result = result.get("screening_result")
    if not isinstance(screening_result, dict):
        screening_result = {}
        result["screening_result"] = screening_result
    trace = _ensure_reasoning_trace(screening_result)
    trace["policy_guardrail"] = guardrail_trace_payload
    orchestration_trace = result.get("trace")
    if isinstance(orchestration_trace, dict):
        orchestration_trace["policy_guardrail"] = guardrail_trace_payload

    if status == "BREACHED":
        incident_required = True
        open_incidents = list_policy_guardrail_incidents(
            scope_key=POLICY_GUARDRAIL_SCOPE,
            status="OPEN",
            limit=1,
        )
        if open_incidents:
            latest = open_incidents[0]
            if (
                set(latest.get("triggered_rules") or []) == set(triggered_rules)
                and str(latest.get("policy_hash") or "") == str(policy.get("policy_hash") or "")
            ):
                incident_required = False
        if incident_required:
            create_policy_guardrail_incident(
                scope_key=POLICY_GUARDRAIL_SCOPE,
                status="OPEN",
                policy_version=str(policy.get("policy_version") or "unknown"),
                policy_hash=str(policy.get("policy_hash") or ""),
                triggered_rules=list(triggered_rules),
                metrics=metrics,
            )
            append_audit_chain_event(
                event_id=f"guardrail-breach-{uuid.uuid4().hex[:12]}",
                event_type="POLICY_GUARDRAIL_BREACHED",
                payload={
                    "scope": POLICY_GUARDRAIL_SCOPE,
                    "triggered_rules": list(triggered_rules),
                    "metrics": metrics,
                    "policy_version": str(policy.get("policy_version") or "unknown"),
                    "actor_type": "SYSTEM",
                },
            )

        action_on_breach = str(policy.get("action_on_breach") or "FORCE_ESCALATE").upper()
        if action_on_breach in {"FORCE_ESCALATE", "BLOCK_AUTO_DECISIONS"}:
            screening_result["action"] = "ESCALATE"
            screening_result["should_escalate"] = True
            screening_result["explanation"] = _compose_guardrail_explanation(
                str(screening_result.get("explanation") or "")
            )
    else:
        resolved = resolve_policy_guardrail_incidents(
            scope_key=POLICY_GUARDRAIL_SCOPE,
            resolution_note=f"Guardrail recovered with status={status}.",
        )
        if resolved > 0:
            append_audit_chain_event(
                event_id=f"guardrail-resolved-{uuid.uuid4().hex[:12]}",
                event_type="POLICY_GUARDRAIL_RESOLVED",
                payload={
                    "scope": POLICY_GUARDRAIL_SCOPE,
                    "status": status,
                    "resolved_incidents": resolved,
                    "policy_version": str(policy.get("policy_version") or "unknown"),
                    "actor_type": "SYSTEM",
                },
            )

    # Keep a direct handle for downstream status panels.
    result["_policy_guardrail_state"] = state_payload


def _trust_payload(verification: RecommendationVerification) -> Dict[str, Any]:
    return {
        "status": verification.verification_status,
        "trusted": verification.trusted,
        "errors": list(verification.errors),
        "package_id": verification.package_id,
        "constitution_version": verification.constitution_version,
        "constitution_hash": verification.constitution_hash,
        "sse_version": verification.sse_version,
    }


def _compose_untrusted_explanation(existing_explanation: str) -> str:
    note = "Automated recommendation trust checks failed; routed to manual review."
    cleaned = (existing_explanation or "").strip()
    if not cleaned:
        return note
    if note.lower() in cleaned.lower():
        return cleaned
    return f"{cleaned} {note}"


def _ensure_reasoning_trace(screening_result: Dict[str, Any]) -> Dict[str, Any]:
    trace = screening_result.get("reasoning_trace")
    if isinstance(trace, dict):
        return trace
    trace = {}
    screening_result["reasoning_trace"] = trace
    return trace


def _apply_recommendation_trust_gate(
    *,
    result: Dict[str, Any],
    verification: RecommendationVerification,
) -> None:
    screening_result = result.get("screening_result")
    if not isinstance(screening_result, dict):
        screening_result = {}
        result["screening_result"] = screening_result

    trace = _ensure_reasoning_trace(screening_result)
    trust_payload = _trust_payload(verification)
    trace["recommendation_trust"] = trust_payload

    orchestration_trace = result.get("trace")
    if isinstance(orchestration_trace, dict):
        orchestration_trace["recommendation_trust"] = trust_payload

    action = str(screening_result.get("action") or "").strip().upper() or "ESCALATE"
    if not verification.trusted:
        screening_result["action"] = "ESCALATE"
        screening_result["should_escalate"] = True
        screening_result["explanation"] = _compose_untrusted_explanation(
            str(screening_result.get("explanation") or "")
        )
    else:
        screening_result["action"] = action
        screening_result["should_escalate"] = bool(screening_result.get("should_escalate")) or action == "ESCALATE"


def _fallback_recommendation_verification(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    error: str,
) -> RecommendationVerification:
    package_id = f"pkg-{uuid.uuid4().hex}"
    fallback_package = {
        "package_id": package_id,
        "job_id": int(job.get("id") or 0),
        "candidate_id": str(candidate.get("candidate_id") or ""),
        "stage": "APPLICATION",
        "decision": "ESCALATE",
        "score_components": {"match_score": 0.0},
        "evidence_ledger": [
            {
                "claim_id": "system-orchestration-fallback",
                "claim_text": "Primary orchestration pipeline failed before trust verification completed.",
                "claim_type": "SYSTEM",
                "confidence": 0.0,
                "citations": ["orchestrator.tasks"],
                "supporting_notes": "Manual review required by fail-safe policy.",
                "counter_evidence": [],
            }
        ],
        "unknowns": [
            {
                "unknown_id": "orchestration-failure",
                "description": "Automated pipeline failed before trustworthy recommendation could be produced.",
                "resolution_action": "Route to manual review and inspect worker logs.",
                "decision_impact": "Auto-reject blocked until reviewer resolution.",
            }
        ],
        "counterfactuals": {
            "requirement_removal": "Unavailable due orchestration failure.",
            "learnability_assumption": "Unavailable due orchestration failure.",
            "role_emphasis_shift": "Unavailable due orchestration failure.",
        },
        "fairness_flags": [],
        "override_hints": ["manual_review_required"],
        "decision_summary": {
            "paragraph": (
                "Decision ESCALATE is untrusted because the orchestration pipeline failed. "
                "Unknown automated state requires manual review before any final action."
            ),
            "claim_refs": ["system-orchestration-fallback"],
            "unknown_refs": ["orchestration-failure"],
            "fairness_refs": [],
            "policy_ref": "Constitution verification unavailable",
            "summary_source": "signed_template",
            "generated_at": "",
        },
        "created_at": "",
    }
    return RecommendationVerification(
        trusted=False,
        verification_status=RECOMMENDATION_STATUS_UNTRUSTED,
        errors=[error],
        package=fallback_package,
        envelope={},
        package_id=package_id,
        constitution_version="unknown",
        constitution_hash="",
        sse_version="unknown",
    )


def _manual_review_fallback_result(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
    error: str,
) -> tuple[Dict[str, Any], RecommendationVerification]:
    screening_result: Dict[str, Any] = {
        "candidate_id": str(candidate.get("candidate_id") or ""),
        "job_id": str(job.get("id") or ""),
        "action": "ESCALATE",
        "score": 0.0,
        "explanation": "Automated evaluation failed and has been escalated to manual review.",
        "reasoning_trace": {
            "trace_id": trace_id,
            "pipeline_error": error,
        },
        "should_escalate": True,
    }
    verification = _fallback_recommendation_verification(
        job=job,
        candidate=candidate,
        error=error,
    )
    result = {
        "screening_result": screening_result,
        "trace": {
            "trace_id": trace_id,
            "pipeline_error": error,
            "agentic_summary": "Pipeline failed; forced manual review fallback.",
        },
    }
    _apply_recommendation_trust_gate(result=result, verification=verification)
    return result, verification


def _persist_recommendation_package_for_review(
    *,
    review: Dict[str, Any],
    screening_id: int,
    verification: RecommendationVerification,
) -> None:
    package_payload = dict(verification.package or {})
    envelope_payload = dict(verification.envelope or {})
    if not package_payload:
        return

    package_id = str(package_payload.get("package_id") or verification.package_id or f"pkg-{uuid.uuid4().hex}")
    package_payload["package_id"] = package_id

    record = create_recommendation_package(
        package_id=package_id,
        review_id=int(review["id"]),
        screening_id=int(screening_id),
        job_id=int(review["job_id"]),
        candidate_id=str(review["candidate_id"]),
        constitution_version=verification.constitution_version or "unknown",
        constitution_hash=verification.constitution_hash,
        sse_version=verification.sse_version or "unknown",
        key_id=str(envelope_payload.get("key_id") or ""),
        digest=str(envelope_payload.get("digest") or ""),
        signature=str(envelope_payload.get("signature") or ""),
        package=package_payload,
        envelope=envelope_payload,
        verification_status=verification.verification_status,
        verification_errors=list(verification.errors),
    )

    update_review_constitution_metadata(
        review_id=int(review["id"]),
        constitution_version=verification.constitution_version or "unknown",
        constitution_hash=verification.constitution_hash,
    )

    append_audit_chain_event(
        event_id=f"screening-verify-{record['package_id']}",
        event_type="RECOMMENDATION_VERIFIED",
        payload={
            "review_id": int(review["id"]),
            "screening_id": int(screening_id),
            "package_id": record["package_id"],
            "verification_status": verification.verification_status,
            "error_count": len(verification.errors),
            "actor_type": "SYSTEM",
        },
    )


async def _flush_pending_stage_updates(
    pending_updates: list[tuple[str, asyncio.Task[None]]],
) -> None:
    if not pending_updates:
        return

    results = await asyncio.gather(*(task for _, task in pending_updates), return_exceptions=True)
    for (stage, _), update_result in zip(pending_updates, results):
        if isinstance(update_result, Exception):
            logger.warning(
                "Failed to persist screening stage update for stage=%s: %s",
                stage,
                update_result,
            )


async def _run_pipeline(
    screening_id: int,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
) -> Dict[str, Any]:
    pending_stage_updates: list[tuple[str, asyncio.Task[None]]] = []

    def _stage_callback(stage: str) -> None:
        update_task = asyncio.create_task(asyncio.to_thread(update_screening_job_stage, screening_id, stage))
        pending_stage_updates.append((stage, update_task))

    try:
        result = await run_orchestration_pipeline(
            job=job,
            candidate=candidate,
            trace_id=trace_id,
            job_id=str(job["id"]),
            post_json=post_json,
            stage_callback=_stage_callback,
            screening_id=screening_id,
            mode="async",
        )
        screening_result = result.get("screening_result")
        if not isinstance(screening_result, dict):
            raise RuntimeError("orchestration result missing screening_result")
        verification = await evaluate_and_verify_screening_recommendation(
            screening_id=screening_id,
            job=job,
            candidate=candidate,
            screening_result=screening_result,
            get_json=get_json,
            post_json=post_json,
        )
        _apply_recommendation_trust_gate(
            result=result,
            verification=verification,
        )
        result["_recommendation_verification"] = verification
        return result
    finally:
        await _flush_pending_stage_updates(pending_stage_updates)


def run_screening_job(screening_id: int) -> None:
    execution_context = get_screening_execution_context(screening_id)
    if not execution_context:
        return

    job = execution_context["job"]
    candidate = execution_context["candidate"]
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
        verification = result.pop("_recommendation_verification", None)
        if not isinstance(verification, RecommendationVerification):
            verification = _fallback_recommendation_verification(
                job=job,
                candidate=candidate,
                error="recommendation verification payload missing after orchestration",
            )
        _apply_policy_guardrail(
            result=result,
            verification=verification,
        )
    except Exception as exc:  # noqa: BLE001 - fail-safe to manual review on degraded automation
        logger.exception("Screening orchestration failed; forcing manual review", extra={"screening_id": screening_id})
        error_text = str(exc).strip() or "screening pipeline failed"
        result, verification = _manual_review_fallback_result(
            job=job,
            candidate=candidate,
            trace_id=trace_id,
            error=error_text,
        )

    set_screening_job_result(
        screening_id,
        result,
        trace_id=trace_id,
    )
    log_audit(trace_id, str(job["id"]), candidate["candidate_id"], result.get("trace", {}))

    review: Dict[str, Any] | None = None
    try:
        review = create_review_case_if_needed(screening_id, result.get("screening_result", {}))
    except Exception:
        logger.exception("Failed to create review case for screening_id=%s", screening_id)
        # Preserve completed screening state even if review queue persistence is unavailable.
        return

    if review is not None:
        try:
            _persist_recommendation_package_for_review(
                review=review,
                screening_id=screening_id,
                verification=verification,
            )
        except Exception:
            logger.exception(
                "Failed to persist recommendation package for screening_id=%s review_id=%s",
                screening_id,
                review.get("id"),
            )
