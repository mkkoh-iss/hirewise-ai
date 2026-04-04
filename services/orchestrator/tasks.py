"""Background tasks for screening jobs."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Dict, List

from services.orchestrator.client import (
    DownstreamServiceError,
    ESCALATION_URL,
    JOB_REQUIREMENT_URL,
    SSE_EVALUATE_V2_STREAM_URL,
    SSE_EVALUATE_V2_URL,
    get_json,
    post_json,
    post_sse_json_stream,
)
from services.orchestrator.db import (
    CANDIDATE_GENERATION_JOB_STATUSES,
    JOB_GENERATION_JOB_STATUSES,
    append_audit_chain_event,
    append_screening_timeline_event,
    create_job,
    create_candidate,
    create_policy_guardrail_incident,
    create_recommendation_package,
    create_review_case_if_needed,
    get_candidate_generation_job,
    get_job_generation_job,
    get_screening_execution_context,
    list_candidates,
    list_jobs,
    list_policy_guardrail_incidents,
    list_screening_results_since,
    log_audit,
    latest_screening_timeline_seq,
    resolve_policy_guardrail_incidents,
    set_candidate_generation_job_completed,
    set_candidate_generation_job_failed,
    set_candidate_generation_job_running,
    set_job_generation_job_completed,
    set_job_generation_job_failed,
    set_job_generation_job_running,
    set_screening_job_failed,
    set_screening_job_result,
    set_screening_job_running,
    set_screening_job_workflow_state,
    update_candidate_generation_job_progress,
    update_job_generation_job_progress,
    update_screening_job_stage,
    upsert_policy_guardrail_state,
)
from shared.restricted_reasoning import encrypt_restricted_payload, redact_sensitive_text
from services.orchestrator.engine import run_orchestration_pipeline
from services.orchestrator.generation import (
    GenerationError,
    GeneratedJobDraft,
    GenerationRequest,
    build_candidate_id,
    generate_job_draft,
    generate_candidates,
)
from services.orchestrator.workflow_state import (
    WORKFLOW_STATE_BLOCKED,
    WORKFLOW_STATE_IN_PROGRESS,
    WORKFLOW_STATE_RETRYING,
    WorkflowStateTransitionError,
)
from services.orchestrator.recommendation_trust import (
    RECOMMENDATION_STATUS_UNTRUSTED,
    RecommendationVerification,
    evaluate_and_verify_screening_recommendation,
)

logger = logging.getLogger(__name__)

POLICY_GUARDRAIL_SCOPE = "GLOBAL"
TIMELINE_PAYLOAD_MAX_CHARS = max(512, int(os.getenv("SCREENING_TIMELINE_EVENT_MAX_CHARS", "12000")))
TIMELINE_ALLOWED_EVENT_TYPES = {
    "round_started",
    "agent_assessment",
    "stage_completed",
    "challenge",
    "rebuttal",
    "recommendation_revision",
    "conflict_recorded",
    "conflict_resolved",
    "consensus",
    "verifier_persisted",
    "package_ready",
}
DELIBERATION_STREAM_LAG_ALERT_SECS = max(
    1.0,
    float(os.getenv("DELIBERATION_STREAM_LAG_ALERT_SECS", "12")),
)
TIMELINE_WRITE_RETRY_ALERT_THRESHOLD = max(
    1,
    int(os.getenv("TIMELINE_WRITE_RETRY_ALERT_THRESHOLD", "1")),
)


class PipelineGovernanceError(RuntimeError):
    """Raised when pipeline execution fails with workflow-governance context."""

    def __init__(
        self,
        message: str,
        *,
        governance: Dict[str, Any],
        stage_failure: Dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.governance = dict(governance)
        self.stage_failure = dict(stage_failure or {})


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


def _restricted_agent_assessment_text(payload: Dict[str, Any], raw_text: str | None = None) -> str | None:
    for candidate in (
        raw_text,
        payload.get("rationale"),
        payload.get("remarks_summary"),
        payload.get("detailed_remarks"),
        payload.get("summary"),
    ):
        cleaned = str(candidate or "").strip()
        if cleaned:
            return cleaned
    return None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_datetime_safe(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _bounded_timeline_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    serialized = json.dumps(payload, ensure_ascii=True)
    if len(serialized) <= TIMELINE_PAYLOAD_MAX_CHARS:
        return payload
    trimmed = serialized[:TIMELINE_PAYLOAD_MAX_CHARS]
    return {
        "truncated": True,
        "truncated_at_chars": TIMELINE_PAYLOAD_MAX_CHARS,
        "payload_excerpt": trimmed,
    }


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
    compatibility = verification.compatibility if isinstance(verification.compatibility, dict) else {}
    external = compatibility.get("scoring_guardrails")
    if isinstance(external, dict):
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
    policy["policy_source"] = "verifier"
    policy["policy_version"] = "verifier-audit-v2"
    policy["policy_hash"] = ""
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


def _persist_stage_marker_event(*, screening_id: int, stage: str) -> None:
    append_screening_timeline_event(
        screening_id=int(screening_id),
        phase="pipeline",
        event_type="stage_marker",
        payload={
            "stage": str(stage or "").strip()[:80],
            "status": "RUNNING",
            "created_at": _utc_now_iso(),
        },
        agent_id=str(stage or "").strip()[:80] or None,
        visibility="STRUCTURED",
    )


def _persist_stage_completed_event(
    *,
    screening_id: int,
    stage: str,
    event: Dict[str, Any],
) -> None:
    """Persist a stage_completed timeline event with the agent's detailed remarks."""
    envelope = event.get("agent_output_envelope") if isinstance(event.get("agent_output_envelope"), dict) else {}
    review = event.get("review") if isinstance(event.get("review"), dict) else {}

    raw_text = _restricted_agent_assessment_text(
        review,
        raw_text=str(review.get("detailed_remarks") or "").strip() or None,
    )

    raw_ciphertext = None
    if raw_text:
        try:
            raw_ciphertext = encrypt_restricted_payload(raw_text)
        except Exception:
            raw_ciphertext = None

    payload: Dict[str, Any] = {
        "stage": str(stage or "").strip()[:80],
        "status": "COMPLETED",
        "created_at": _utc_now_iso(),
    }
    for key in ("canonical_status", "model_version", "persona_version", "score", "confidence"):
        val = envelope.get(key)
        if val is not None:
            payload[key] = val
    reason_codes = envelope.get("reason_codes")
    if isinstance(reason_codes, list):
        payload["reason_codes"] = reason_codes

    append_screening_timeline_event(
        screening_id=int(screening_id),
        phase="pipeline",
        event_type="stage_completed",
        payload=_bounded_timeline_payload(payload),
        agent_id=str(stage or "").strip()[:80] or None,
        visibility="RESTRICTED" if raw_ciphertext else "STRUCTURED",
        raw_ciphertext=raw_ciphertext,
    )


def _persist_v2_stream_event(
    *,
    screening_id: int,
    event: Dict[str, Any],
) -> int | None:
    if not isinstance(event, dict):
        return None
    event_type = str(event.get("event_type") or "").strip().lower()
    if event_type not in TIMELINE_ALLOWED_EVENT_TYPES:
        return None

    phase = str(event.get("phase") or "unknown").strip()[:80] or "unknown"
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    payload = dict(payload)
    if not payload:
        for key in ("round_index", "status", "started_at", "ended_at"):
            if key in event:
                payload[key] = event.get(key)
    created_at = str(event.get("created_at") or _utc_now_iso())
    lag_seconds = 0.0
    created_at_dt = _parse_iso_datetime_safe(created_at)
    if created_at_dt is not None:
        lag_seconds = max(0.0, (datetime.now(timezone.utc) - created_at_dt).total_seconds())
    agent_id = str(event.get("agent_id") or payload.get("agent") or "").strip()[:80] or None
    target_agent = str(event.get("target_agent") or payload.get("target_agent") or "").strip()[:80] or None
    raw_text: str | None = None
    if event_type == "agent_assessment":
        raw_text = _restricted_agent_assessment_text(payload)
        if raw_text:
            payload["rationale"] = redact_sensitive_text(raw_text)

    raw_ciphertext = None
    if raw_text:
        try:
            raw_ciphertext = encrypt_restricted_payload(raw_text)
        except Exception:
            raw_ciphertext = None

    event_record = append_screening_timeline_event(
        screening_id=int(screening_id),
        phase=phase,
        event_type=event_type,
        payload=_bounded_timeline_payload(payload),
        agent_id=agent_id,
        target_agent=target_agent,
        visibility="RESTRICTED" if raw_ciphertext else "STRUCTURED",
        raw_ciphertext=raw_ciphertext,
        created_at=created_at,
    )
    write_retries = int(event_record.get("write_retries") or 0)
    if write_retries >= TIMELINE_WRITE_RETRY_ALERT_THRESHOLD:
        append_audit_chain_event(
            event_id=f"timeline-write-retry-{uuid.uuid4().hex[:12]}",
            event_type="TIMELINE_WRITE_RETRIED",
            payload={
                "screening_id": int(screening_id),
                "event_type": event_type,
                "phase": phase,
                "write_retries": int(write_retries),
                "actor_type": "SYSTEM",
            },
        )
    if lag_seconds >= DELIBERATION_STREAM_LAG_ALERT_SECS:
        append_audit_chain_event(
            event_id=f"deliberation-stream-lag-{uuid.uuid4().hex[:12]}",
            event_type="DELIBERATION_STREAM_LAG",
            payload={
                "screening_id": int(screening_id),
                "event_type": event_type,
                "phase": phase,
                "lag_seconds": round(float(lag_seconds), 3),
                "created_at": created_at,
                "actor_type": "SYSTEM",
            },
        )
    return int(event_record.get("seq") or 0)


def _persist_deliberation_v2_timeline(
    *,
    screening_id: int,
    verification: RecommendationVerification,
    result: Dict[str, Any],
) -> int | None:
    package = verification.package if isinstance(verification.package, dict) else {}
    deliberation_v3 = package.get("deliberation_v3")
    deliberation = deliberation_v3 if isinstance(deliberation_v3, dict) else package.get("deliberation_v2")
    if not isinstance(deliberation, dict):
        return None

    existing_latest_seq = latest_screening_timeline_seq(int(screening_id))
    latest_seq = existing_latest_seq if existing_latest_seq > 0 else None

    def _append(
        *,
        phase: str,
        event_type: str,
        payload: Dict[str, Any],
        agent_id: str | None = None,
        target_agent: str | None = None,
        raw_text: str | None = None,
    ) -> int:
        if event_type == "agent_assessment":
            raw_text = _restricted_agent_assessment_text(payload, raw_text=raw_text)
            if raw_text:
                payload = dict(payload)
                payload["rationale"] = redact_sensitive_text(raw_text)
        raw_ciphertext = None
        if raw_text:
            try:
                raw_ciphertext = encrypt_restricted_payload(raw_text)
            except Exception:
                raw_ciphertext = None
        event = append_screening_timeline_event(
            screening_id=int(screening_id),
            phase=phase,
            event_type=event_type,
            payload=_bounded_timeline_payload(payload),
            agent_id=agent_id,
            target_agent=target_agent,
            visibility="RESTRICTED" if raw_ciphertext else "STRUCTURED",
            raw_ciphertext=raw_ciphertext,
        )
        write_retries = int(event.get("write_retries") or 0)
        if write_retries >= TIMELINE_WRITE_RETRY_ALERT_THRESHOLD:
            append_audit_chain_event(
                event_id=f"timeline-write-retry-{uuid.uuid4().hex[:12]}",
                event_type="TIMELINE_WRITE_RETRIED",
                payload={
                    "screening_id": int(screening_id),
                    "event_type": event_type,
                    "phase": phase,
                    "write_retries": int(write_retries),
                    "actor_type": "SYSTEM",
                },
            )
        return int(event["seq"])

    if existing_latest_seq <= 0:
        for round_meta in deliberation.get("rounds", []):
            if not isinstance(round_meta, dict):
                continue
            latest_seq = _append(
                phase=str(round_meta.get("phase") or "unknown"),
                event_type="round_started",
                payload={
                    "round_index": int(round_meta.get("round_index") or 0),
                    "status": str(round_meta.get("status") or ""),
                    "started_at": str(round_meta.get("started_at") or ""),
                    "ended_at": str(round_meta.get("ended_at") or ""),
                },
            )

        assessment_list = deliberation.get("council_assessments")
        if not isinstance(assessment_list, list):
            assessment_list = deliberation.get("agent_assessments", [])
        for assessment in assessment_list:
            if not isinstance(assessment, dict):
                continue
            latest_seq = _append(
                phase="initial_analysis",
                event_type="agent_assessment",
                payload=dict(assessment),
                agent_id=str(assessment.get("agent") or ""),
            )

        for challenge in deliberation.get("challenges", []):
            if not isinstance(challenge, dict):
                continue
            latest_seq = _append(
                phase=str(challenge.get("phase") or "challenge_round_1"),
                event_type="challenge",
                payload=challenge,
                agent_id=str(challenge.get("challenger_agent") or ""),
                target_agent=str(challenge.get("target_agent") or ""),
            )

        for rebuttal in deliberation.get("rebuttals", []):
            if not isinstance(rebuttal, dict):
                continue
            latest_seq = _append(
                phase=str(rebuttal.get("phase") or "rebuttal_and_revision"),
                event_type="rebuttal",
                payload=rebuttal,
                agent_id=str(rebuttal.get("rebutting_agent") or ""),
            )

        for revision in deliberation.get("recommendation_revisions", []):
            if not isinstance(revision, dict):
                continue
            latest_seq = _append(
                phase=str(revision.get("phase") or "rebuttal_and_revision"),
                event_type="recommendation_revision",
                payload=revision,
                agent_id=str(revision.get("agent") or ""),
            )

        conflict_list = deliberation.get("conflicts")
        if isinstance(conflict_list, list):
            for conflict in conflict_list:
                if not isinstance(conflict, dict):
                    continue
                unresolved = bool(conflict.get("unresolved", True))
                latest_seq = _append(
                    phase=str(conflict.get("phase") or "conflict_resolution"),
                    event_type="conflict_recorded" if unresolved else "conflict_resolved",
                    payload=conflict,
                    agent_id="council",
                )

        consensus = deliberation.get("consensus")
        if isinstance(consensus, dict):
            latest_seq = _append(
                phase="consensus",
                event_type="consensus",
                payload=consensus,
            )
            latest_seq = _append(
                phase="consensus",
                event_type="package_ready",
                payload={"package_id": package.get("package_id"), "decision": package.get("decision")},
            )

    if latest_seq is not None:
        screening_result = result.get("screening_result")
        if isinstance(screening_result, dict):
            trace = _ensure_reasoning_trace(screening_result)
            trace["deliberation_v2"] = {
                "timeline_cursor": int(latest_seq),
                "model_version": deliberation.get("model_version"),
                "reasoning_effort": deliberation.get("reasoning_effort"),
                "round_count": len(deliberation.get("rounds", []))
                if isinstance(deliberation.get("rounds"), list)
                else 0,
            }
            if isinstance(deliberation_v3, dict):
                trace["deliberation_v3"] = {
                    "timeline_cursor": int(latest_seq),
                    "model_version": deliberation_v3.get("model_version"),
                    "reasoning_effort": deliberation_v3.get("reasoning_effort"),
                    "round_count": len(deliberation_v3.get("rounds", []))
                    if isinstance(deliberation_v3.get("rounds"), list)
                    else 0,
                    "conflict_count": len(deliberation_v3.get("conflicts", []))
                    if isinstance(deliberation_v3.get("conflicts"), list)
                    else 0,
                }
        orchestration_trace = result.get("trace")
        if isinstance(orchestration_trace, dict):
            orchestration_trace["deliberation_v2"] = {
                "timeline_cursor": int(latest_seq),
                "model_version": deliberation.get("model_version"),
                "reasoning_effort": deliberation.get("reasoning_effort"),
            }
            if isinstance(deliberation_v3, dict):
                orchestration_trace["deliberation_v3"] = {
                    "timeline_cursor": int(latest_seq),
                    "model_version": deliberation_v3.get("model_version"),
                    "reasoning_effort": deliberation_v3.get("reasoning_effort"),
                }
    return latest_seq


def _persist_analysis_runtime_timeline(
    *,
    screening_id: int,
    result: Dict[str, Any],
) -> None:
    screening_result = result.get("screening_result")
    if not isinstance(screening_result, dict):
        return
    reasoning_trace = screening_result.get("reasoning_trace")
    if not isinstance(reasoning_trace, dict):
        return
    runtime = reasoning_trace.get("analysis_runtime")
    if not isinstance(runtime, dict) or not runtime:
        return
    agent_output_envelopes = reasoning_trace.get("agent_output_envelopes")
    if not isinstance(agent_output_envelopes, dict):
        agent_output_envelopes = {}

    degraded_agents: List[Dict[str, Any]] = []
    for agent, payload in runtime.items():
        if not isinstance(payload, dict):
            continue
        if str(payload.get("status") or "").strip().lower() != "degraded":
            continue
        degraded_agents.append(
            {
                "agent": str(agent),
                "error_code": str(payload.get("error_code") or "MODEL_UNAVAILABLE"),
            }
        )

    envelope_summary: Dict[str, Dict[str, Any]] = {}
    for agent, envelope in agent_output_envelopes.items():
        if not isinstance(envelope, dict):
            continue
        envelope_summary[str(agent)] = {
            "canonical_status": str(envelope.get("canonical_status") or ""),
            "model_version": str(envelope.get("model_version") or ""),
            "persona_version": str(envelope.get("persona_version") or ""),
            "reason_codes": list(envelope.get("reason_codes") or []),
            "started_at": str(envelope.get("started_at") or ""),
            "completed_at": str(envelope.get("completed_at") or ""),
            "score": envelope.get("score"),
            "confidence": envelope.get("confidence"),
        }

    append_screening_timeline_event(
        screening_id=int(screening_id),
        phase="analysis_runtime",
        event_type="analysis_runtime_summary",
        payload={
            "analysis_engine": reasoning_trace.get("analysis_engine"),
            "analysis_runtime_version": reasoning_trace.get("analysis_runtime_version"),
            "degraded_agents": degraded_agents,
            "agent_count": len(runtime),
            "degraded_count": len(degraded_agents),
            "agent_output_envelopes": envelope_summary,
        },
        visibility="STRUCTURED",
    )


def _trust_payload(verification: RecommendationVerification) -> Dict[str, Any]:
    return {
        "status": verification.verification_status,
        "trusted": verification.trusted,
        "errors": list(verification.errors),
        "package_id": verification.package_id,
        "sse_version": verification.sse_version,
        "primary_engine": verification.primary_engine,
        "shadow_mode_enabled": verification.shadow_mode_enabled,
        "critical_shadow_mismatch": verification.critical_shadow_mismatch,
        "shadow_comparison": dict(verification.shadow_comparison or {}),
    }


def _emit_v2_operational_alerts(
    *,
    screening_id: int,
    verification: RecommendationVerification,
) -> None:
    if str(verification.primary_engine or "").lower() == "v2" and not verification.trusted:
        append_audit_chain_event(
            event_id=f"deliberation-v2-trust-failure-{uuid.uuid4().hex[:12]}",
            event_type="DELIBERATION_V2_TRUST_FAILURE",
            payload={
                "screening_id": int(screening_id),
                "verification_status": verification.verification_status,
                "error_count": len(verification.errors or []),
                "actor_type": "SYSTEM",
            },
        )

    dual_run = verification.shadow_comparison if isinstance(verification.shadow_comparison, dict) else {}
    if dual_run.get("critical_mismatch"):
        append_audit_chain_event(
            event_id=f"deliberation-shadow-mismatch-{uuid.uuid4().hex[:12]}",
            event_type="DELIBERATION_SHADOW_CRITICAL_MISMATCH",
            payload={
                "screening_id": int(screening_id),
                "primary_engine": str(dual_run.get("primary_engine") or verification.primary_engine or ""),
                "shadow_engine": str(dual_run.get("shadow_engine") or ""),
                "primary_action": str(dual_run.get("primary_action") or ""),
                "shadow_action": str(dual_run.get("shadow_action") or ""),
                "score_delta": float(dual_run.get("score_delta") or 0.0),
                "confidence_delta": float(dual_run.get("confidence_delta") or 0.0),
                "actor_type": "SYSTEM",
            },
        )


def _compose_untrusted_explanation(existing_explanation: str) -> str:
    note = "Automated recommendation validation failed; routed to manual review."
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


def _record_governance_entry(governance: Dict[str, Any], bucket: str, payload: Dict[str, Any]) -> None:
    if not isinstance(payload, dict):
        return
    entries = governance.setdefault(bucket, [])
    if not isinstance(entries, list):
        entries = []
        governance[bucket] = entries
    entries.append(dict(payload))


def _compose_runtime_governance_explanation(existing_explanation: str, stages: list[Dict[str, Any]]) -> str:
    impacted_stages = [
        str(item.get("stage_name") or item.get("stage") or "").strip()
        for item in stages
        if isinstance(item, dict)
    ]
    impacted_stages = [stage for stage in impacted_stages if stage]
    stage_summary = ", ".join(dict.fromkeys(impacted_stages)) or "one or more pipeline stages"
    note = f"Automated workflow degraded in {stage_summary}; routed to manual review."
    cleaned = (existing_explanation or "").strip()
    if not cleaned:
        return note
    if note.lower() in cleaned.lower():
        return cleaned
    return f"{cleaned} {note}"


def _apply_workflow_governance(
    *,
    result: Dict[str, Any],
    governance: Dict[str, Any],
    force_manual_review: bool = False,
) -> None:
    screening_result = result.get("screening_result")
    if not isinstance(screening_result, dict):
        screening_result = {}
        result["screening_result"] = screening_result

    trace = _ensure_reasoning_trace(screening_result)
    orchestration_trace = result.get("trace")

    governance_payload: Dict[str, Any] = {}
    for key in ("retry_events", "retry_recoveries", "degraded_stages", "failed_stages", "blocked_stages"):
        values = governance.get(key)
        if isinstance(values, list) and values:
            governance_payload[key] = [dict(item) for item in values if isinstance(item, dict)]

    manual_review_triggers = [
        *governance_payload.get("degraded_stages", []),
        *governance_payload.get("blocked_stages", []),
    ]
    governance_payload["manual_review_required"] = bool(manual_review_triggers or force_manual_review)
    # Only force ESCALATE if scoring-critical stages are degraded.
    # Non-critical stages (job_requirement, explanation) being degraded
    # should not override the escalation agent's policy decision.
    _SCORING_CRITICAL_STAGES = {"resume_analysis", "matching", "fairness", "escalation"}
    critical_triggers = [
        item for item in manual_review_triggers
        if str(item.get("stage_name") or item.get("tool_name") or "").strip() in _SCORING_CRITICAL_STAGES
    ]
    if manual_review_triggers:
        reason_codes: list[str] = []
        for item in manual_review_triggers:
            code = str(item.get("reason_code") or "").strip().upper()
            if code and code not in reason_codes:
                reason_codes.append(code)
        governance_payload["manual_review_reason_codes"] = reason_codes
    if critical_triggers:
        screening_result["action"] = "ESCALATE"
        screening_result["should_escalate"] = True
        screening_result["explanation"] = _compose_runtime_governance_explanation(
            str(screening_result.get("explanation") or ""),
            manual_review_triggers,
        )

    trace["workflow_governance"] = governance_payload
    if isinstance(orchestration_trace, dict):
        orchestration_trace["workflow_governance"] = governance_payload


def _persist_stage_retry_event(*, screening_id: int, stage: str, event: Dict[str, Any]) -> None:
    set_screening_job_workflow_state(int(screening_id), WORKFLOW_STATE_RETRYING)
    append_screening_timeline_event(
        screening_id=int(screening_id),
        phase="pipeline",
        event_type="stage_retrying",
        payload={
            "stage": str(stage or "").strip()[:80],
            "status": "RETRYING",
            "attempt_number": int(event.get("attempt_number") or 0),
            "next_attempt_number": int(event.get("next_attempt_number") or 0),
            "max_attempts": int(event.get("max_attempts") or 0),
            "backoff_seconds": float(event.get("backoff_seconds") or 0.0),
            "reason_code": str(event.get("reason_code") or "").strip().upper(),
            "retryable": bool(event.get("retryable")),
            "boundary": str(event.get("boundary") or "downstream_http"),
            "http_status": event.get("http_status"),
            "created_at": _utc_now_iso(),
        },
        agent_id=str(stage or "").strip()[:80] or None,
        visibility="STRUCTURED",
    )


def _persist_stage_retry_recovered_event(*, screening_id: int, stage: str, event: Dict[str, Any]) -> None:
    set_screening_job_workflow_state(int(screening_id), WORKFLOW_STATE_IN_PROGRESS)
    last_retry = event.get("last_retry") if isinstance(event.get("last_retry"), dict) else {}
    append_screening_timeline_event(
        screening_id=int(screening_id),
        phase="pipeline",
        event_type="stage_retry_recovered",
        payload={
            "stage": str(stage or "").strip()[:80],
            "status": "IN_PROGRESS",
            "retry_attempts": int(event.get("retry_attempts") or 0),
            "reason_code": str(last_retry.get("reason_code") or "").strip().upper(),
            "boundary": str(last_retry.get("boundary") or "downstream_http"),
            "created_at": _utc_now_iso(),
        },
        agent_id=str(stage or "").strip()[:80] or None,
        visibility="STRUCTURED",
    )


def _persist_stage_degraded_event(*, screening_id: int, stage: str, event: Dict[str, Any]) -> None:
    runtime = event.get("analysis_runtime") if isinstance(event.get("analysis_runtime"), dict) else {}
    append_screening_timeline_event(
        screening_id=int(screening_id),
        phase="pipeline",
        event_type="stage_degraded",
        payload={
            "stage": str(stage or "").strip()[:80],
            "status": "DEGRADED",
            "reason_code": str(event.get("reason_code") or "").strip().upper(),
            "failure_bucket": str(event.get("failure_bucket") or "").strip().lower(),
            "retryable": False,
            "manual_review_required": True,
            "provider_status": str(runtime.get("provider_status") or "").strip().lower(),
            "response_status": str(runtime.get("response_status") or "").strip().lower(),
            "incomplete_reason": str(runtime.get("incomplete_reason") or "").strip().lower(),
            "output_source": str(runtime.get("output_source") or "").strip().lower(),
            "created_at": _utc_now_iso(),
        },
        agent_id=str(stage or "").strip()[:80] or None,
        visibility="STRUCTURED",
    )


def _persist_stage_failure_events(*, screening_id: int, stage: str, failure: Dict[str, Any]) -> None:
    failure_payload = {
        "stage": str(stage or "").strip()[:80],
        "status": "FAILED",
        "reason_code": str(failure.get("reason_code") or "").strip().upper(),
        "retryable": bool(failure.get("retryable")),
        "boundary": str(failure.get("boundary") or "downstream_http"),
        "http_status": failure.get("http_status"),
        "error": redact_sensitive_text(str(failure.get("error") or "")),
        "created_at": _utc_now_iso(),
    }
    append_screening_timeline_event(
        screening_id=int(screening_id),
        phase="pipeline",
        event_type="stage_failed",
        payload=failure_payload,
        agent_id=str(stage or "").strip()[:80] or None,
        visibility="STRUCTURED",
    )
    if bool(failure.get("blocked")):
        set_screening_job_workflow_state(int(screening_id), WORKFLOW_STATE_BLOCKED)
        append_screening_timeline_event(
            screening_id=int(screening_id),
            phase="pipeline",
            event_type="stage_blocked",
            payload={
                **failure_payload,
                "status": "BLOCKED",
                "manual_review_required": True,
            },
            agent_id=str(stage or "").strip()[:80] or None,
            visibility="STRUCTURED",
        )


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

    package = verification.package if isinstance(verification.package, dict) else {}
    score_components = package.get("score_components") if isinstance(package.get("score_components"), dict) else {}
    escalation_decision = package.get("escalation_decision") if isinstance(package.get("escalation_decision"), dict) else {}
    final_action = (
        str(escalation_decision.get("action") or package.get("final_action") or package.get("decision") or "")
        .strip()
        .upper()
        or "ESCALATE"
    )
    council_confidence = package.get("council_confidence")
    final_confidence = escalation_decision.get("confidence", council_confidence)
    if isinstance(final_confidence, (int, float)):
        final_confidence_value = float(final_confidence)
        if final_confidence_value > 1.0:
            final_confidence_value = final_confidence_value / 100.0
        screening_result["confidence"] = max(0.0, min(1.0, final_confidence_value))
    adjusted_score = score_components.get("adjusted_score")
    if isinstance(adjusted_score, (int, float)):
        screening_result["score"] = float(adjusted_score)
    if isinstance(package.get("deliberation_v2"), dict) or isinstance(package.get("deliberation_v3"), dict):
        trace["sse_deliberation"] = {
            "council_recommendation": str(package.get("council_recommendation") or package.get("decision") or "").upper(),
            "council_confidence": float(package.get("council_confidence", 0.0) or 0.0),
            "deliberation_v2": dict(package.get("deliberation_v2") or {}),
            "deliberation_v3": dict(package.get("deliberation_v3") or {}),
        }
    if escalation_decision:
        trace["escalation_decision"] = {
            "escalation_decision": escalation_decision,
        }
    trace["verifier_audit"] = {
        "package_id": verification.package_id,
        "status": verification.verification_status,
        "error_count": len(verification.errors),
    }

    if not verification.trusted:
        screening_result["action"] = "ESCALATE"
        screening_result["should_escalate"] = True
        screening_result["explanation"] = _compose_untrusted_explanation(
            str(screening_result.get("explanation") or "")
        )
    else:
        screening_result["action"] = final_action
        screening_result["should_escalate"] = final_action == "ESCALATE"


def apply_recommendation_verification_result(
    *,
    result: Dict[str, Any],
    verification: RecommendationVerification,
) -> None:
    _apply_recommendation_trust_gate(result=result, verification=verification)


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
        "final_action": "ESCALATE",
        "score_components": {
            "merit_score": 0.0,
            "fairness_penalty_points": 0,
            "adjusted_score": 0.0,
            "confidence_score": 0.0,
        },
        "evidence_ledger": [
            {
                "claim_id": "system-orchestration-fallback",
                "claim_text": "Primary orchestration pipeline failed before recommendation validation completed.",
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
                "Decision ESCALATE is degraded because the orchestration pipeline failed. "
                "Unknown automated state requires manual review before any final action."
            ),
            "claim_refs": ["system-orchestration-fallback"],
            "unknown_refs": ["orchestration-failure"],
            "fairness_refs": [],
            "policy_ref": "verifier-audit",
            "summary_source": "derived_degraded",
            "generated_at": "",
        },
        "verifier_refs": [],
        "created_at": "",
    }
    return RecommendationVerification(
        trusted=False,
        verification_status=RECOMMENDATION_STATUS_UNTRUSTED,
        errors=[error],
        package=fallback_package,
        package_id=package_id,
        sse_version="2.0.0",
    )


def _manual_review_fallback_result(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
    error: str,
    governance: Dict[str, Any] | None = None,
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
    if isinstance(governance, dict):
        _apply_workflow_governance(
            result=result,
            governance=governance,
            force_manual_review=True,
        )
    return result, verification


def _persist_recommendation_package_for_review(
    *,
    review: Dict[str, Any],
    screening_id: int,
    verification: RecommendationVerification,
) -> None:
    package_payload = dict(verification.package or {})
    if not package_payload:
        return

    package_id = str(verification.package_id or package_payload.get("package_id") or f"pkg-{uuid.uuid4().hex}")
    package_payload["package_id"] = package_id
    audit_event_id = f"screening-verify-{package_id}"
    verifier_refs = [str(item).strip() for item in package_payload.get("verifier_refs", []) if str(item).strip()]
    if audit_event_id not in verifier_refs:
        verifier_refs.append(audit_event_id)
    package_payload["verifier_refs"] = verifier_refs

    record = create_recommendation_package(
        package_id=package_id,
        review_id=int(review["id"]),
        screening_id=int(screening_id),
        job_id=int(review["job_id"]),
        candidate_id=str(review["candidate_id"]),
        sse_version=verification.sse_version or "unknown",
        package=package_payload,
        verification_status=verification.verification_status,
        verification_errors=list(verification.errors),
    )

    package_record = record.get("package", {}) if isinstance(record.get("package"), dict) else {}
    timeline_events = package_record.get("timeline_events", []) if isinstance(package_record.get("timeline_events"), list) else []
    workflow_id = ""
    public_workflow_id = ""
    workflow_state = ""
    reason_codes: list[str] = []
    stage_event_count = 0
    for event in timeline_events:
        if not isinstance(event, dict):
            continue
        workflow_id = workflow_id or str(event.get("workflow_id") or "").strip()
        public_workflow_id = public_workflow_id or str(event.get("public_workflow_id") or "").strip()
        workflow_state = workflow_state or str(event.get("workflow_state") or "").strip()
        codes = event.get("reason_codes")
        if isinstance(codes, list):
            for code in codes:
                normalized = str(code or "").strip()
                if normalized and normalized not in reason_codes:
                    reason_codes.append(normalized)
        if str(event.get("event_type") or "").strip() == "agent_output_envelope":
            stage_event_count += 1

    append_audit_chain_event(
        event_id=audit_event_id,
        event_type="RECOMMENDATION_VERIFIED",
        payload={
            "review_id": int(review["id"]),
            "screening_id": int(screening_id),
            "package_id": record["package_id"],
            "verification_status": verification.verification_status,
            "error_count": len(verification.errors),
            "workflow_id": workflow_id,
            "public_workflow_id": public_workflow_id,
            "workflow_state": workflow_state,
            "sse_version": verification.sse_version or "unknown",
            "verifier_refs": verifier_refs,
            "reason_codes": reason_codes,
            "stage_event_count": int(stage_event_count),
            "actor_type": "SYSTEM",
        },
    )
    append_screening_timeline_event(
        screening_id=int(screening_id),
        phase="consensus",
        event_type="verifier_persisted",
        payload={
            "review_id": int(review["id"]),
            "package_id": record["package_id"],
            "verification_status": verification.verification_status,
            "verifier_refs": list(package_record.get("verifier_refs") or verifier_refs),
            "sse_version": verification.sse_version or "unknown",
            "workflow_id": workflow_id,
            "public_workflow_id": public_workflow_id,
            "workflow_state": workflow_state,
            "reason_codes": reason_codes,
            "stage_event_count": int(stage_event_count),
        },
        agent_id="verifier",
        visibility="STRUCTURED",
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
    log_id: str | None = None
    
) -> Dict[str, Any]:
    pending_stage_updates: list[tuple[str, asyncio.Task[None]]] = []
    governance: Dict[str, Any] = {
        "retry_events": [],
        "retry_recoveries": [],
        "degraded_stages": [],
        "failed_stages": [],
        "blocked_stages": [],
    }

    def _persist_stage_and_status_update(screening_job_id: int, stage: str) -> None:
        try:
            set_screening_job_workflow_state(screening_job_id, WORKFLOW_STATE_IN_PROGRESS)
        except WorkflowStateTransitionError:
            logger.debug(
                "Skipping workflow state refresh for screening_id=%s stage=%s because the workflow is already terminal or escalated",
                screening_job_id,
                stage,
            )
        except Exception:
            logger.warning(
                "Failed to refresh workflow state for screening_id=%s stage=%s",
                screening_job_id,
                stage,
                exc_info=True,
            )
        update_screening_job_stage(screening_job_id, stage)
        try:
            _persist_stage_marker_event(screening_id=screening_job_id, stage=stage)
        except Exception:
            logger.warning(
                "Failed to persist screening stage marker for stage=%s", stage, exc_info=True
            )

    def _stage_callback(stage: str) -> None:
        update_task = asyncio.create_task(
            asyncio.to_thread(_persist_stage_and_status_update, screening_id, stage)
        )
        pending_stage_updates.append((stage, update_task))

    async def _retry_event_callback(stage: str, event: Dict[str, Any]) -> None:
        payload = dict(event)
        _record_governance_entry(governance, "retry_events", payload)
        await asyncio.to_thread(
            _persist_stage_retry_event,
            screening_id=screening_id,
            stage=stage,
            event=payload,
        )

    async def _recovered_event_callback(stage: str, event: Dict[str, Any]) -> None:
        payload = dict(event)
        _record_governance_entry(governance, "retry_recoveries", payload)
        await asyncio.to_thread(
            _persist_stage_retry_recovered_event,
            screening_id=screening_id,
            stage=stage,
            event=payload,
        )

    async def _degraded_event_callback(stage: str, event: Dict[str, Any]) -> None:
        payload = dict(event)
        _record_governance_entry(governance, "degraded_stages", payload)
        await asyncio.to_thread(
            _persist_stage_degraded_event,
            screening_id=screening_id,
            stage=stage,
            event=payload,
        )

    async def _failure_event_callback(stage: str, failure: Dict[str, Any]) -> None:
        payload = dict(failure)
        _record_governance_entry(governance, "failed_stages", payload)
        if bool(payload.get("blocked")):
            _record_governance_entry(governance, "blocked_stages", payload)
        await asyncio.to_thread(
            _persist_stage_failure_events,
            screening_id=screening_id,
            stage=stage,
            failure=payload,
        )

    async def _completed_event_callback(stage: str, event: Dict[str, Any]) -> None:
        payload = dict(event)
        await asyncio.to_thread(
            _persist_stage_completed_event,
            screening_id=screening_id,
            stage=stage,
            event=payload,
        )

    async def _verification_post_json(url: str, payload: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        stage = "sse_deliberation" if url in {SSE_EVALUATE_V2_URL, SSE_EVALUATE_V2_STREAM_URL} else "verifier_escalation"

        async def _on_retry(event: Dict[str, Any]) -> None:
            retry_event = {
                **dict(event),
                "stage_name": stage,
                "tool_name": stage,
            }
            await _retry_event_callback(stage, retry_event)

        try:
            return await post_json(url, payload, on_retry=_on_retry, **kwargs)
        except TypeError:
            try:
                return await post_json(url, payload, **kwargs)
            except DownstreamServiceError as exc:
                failure = {
                    "stage_name": stage,
                    "tool_name": stage,
                    "boundary": exc.boundary,
                    "reason_code": exc.reason_code,
                    "retryable": bool(exc.retryable),
                    "blocked": True,
                    "http_status": exc.http_status,
                    "error": str(exc).strip(),
                }
                await _failure_event_callback(stage, failure)
                raise
        except DownstreamServiceError as exc:
            failure = {
                "stage_name": stage,
                "tool_name": stage,
                "boundary": exc.boundary,
                "reason_code": exc.reason_code,
                "retryable": bool(exc.retryable),
                "blocked": True,
                "http_status": exc.http_status,
                "error": str(exc).strip(),
            }
            await _failure_event_callback(stage, failure)
            raise

    async def _verification_post_sse_stream(url: str, payload: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        stage = "sse_deliberation"

        async def _on_retry(event: Dict[str, Any]) -> None:
            retry_event = {
                **dict(event),
                "stage_name": stage,
                "tool_name": stage,
            }
            await _retry_event_callback(stage, retry_event)

        try:
            return await post_sse_json_stream(url, payload, on_retry=_on_retry, **kwargs)
        except TypeError:
            try:
                return await post_sse_json_stream(url, payload, **kwargs)
            except DownstreamServiceError as exc:
                failure = {
                    "stage_name": stage,
                    "tool_name": stage,
                    "boundary": exc.boundary,
                    "reason_code": exc.reason_code,
                    "retryable": bool(exc.retryable),
                    "blocked": True,
                    "http_status": exc.http_status,
                    "error": str(exc).strip(),
                }
                await _failure_event_callback(stage, failure)
                raise
        except DownstreamServiceError as exc:
            failure = {
                "stage_name": stage,
                "tool_name": stage,
                "boundary": exc.boundary,
                "reason_code": exc.reason_code,
                "retryable": bool(exc.retryable),
                "blocked": True,
                "http_status": exc.http_status,
                "error": str(exc).strip(),
            }
            await _failure_event_callback(stage, failure)
            raise

    try:
        try:
            result = await run_orchestration_pipeline(
                job=job,
                candidate=candidate,
                trace_id=trace_id,
                job_id=str(job["id"]),
                post_json=post_json,
                stage_callback=_stage_callback,
                retry_event_callback=_retry_event_callback,
                degraded_event_callback=_degraded_event_callback,
                failure_event_callback=_failure_event_callback,
                recovered_event_callback=_recovered_event_callback,
                completed_event_callback=_completed_event_callback,
                screening_id=screening_id,
                mode="async",
                log_id=log_id
            )

            # ── Fix 1.3: Fail pipeline when ALL agent stages are degraded ──
            _CORE_AGENT_STAGES = {"job_requirement", "resume_analysis", "matching", "fairness", "explanation", "escalation"}
            degraded_stage_names = {
                str(d.get("stage_name") or d.get("tool_name") or "").strip()
                for d in governance.get("degraded_stages", [])
                if isinstance(d, dict)
            }
            if _CORE_AGENT_STAGES <= degraded_stage_names:
                raise RuntimeError(
                    "All agent stages returned degraded results — the screening cannot produce a reliable decision. "
                    "Check that OPENAI_API_KEY is set and downstream services are reachable."
                )

            screening_result = result.get("screening_result")
            if not isinstance(screening_result, dict):
                raise RuntimeError("orchestration result missing screening_result")

            async def _stream_event_callback(event: Dict[str, Any]) -> None:
                await asyncio.to_thread(
                    _persist_v2_stream_event,
                    screening_id=screening_id,
                    event=event,
                )

            verification = await evaluate_and_verify_screening_recommendation(
                screening_id=screening_id,
                job=job,
                candidate=candidate,
                screening_result=screening_result,
                get_json=get_json,
                post_json=_verification_post_json,
                post_sse_stream=_verification_post_sse_stream,
                stream_event_callback=_stream_event_callback,
            )
            _apply_recommendation_trust_gate(
                result=result,
                verification=verification,
            )
            _apply_workflow_governance(result=result, governance=governance)
            result["_recommendation_verification"] = verification
            return result
        except Exception as exc:
            stage_failure = getattr(exc, "failure", None)
            raise PipelineGovernanceError(
                str(exc).strip() or "screening pipeline failed",
                governance=governance,
                stage_failure=stage_failure if isinstance(stage_failure, dict) else None,
            ) from exc
    finally:
        await _flush_pending_stage_updates(pending_stage_updates)


def run_screening_job(screening_id: int, log_id: str | None = None) -> None:
    execution_context = get_screening_execution_context(screening_id)
    if not execution_context:
        return

    screening = execution_context.get("screening") if isinstance(execution_context.get("screening"), dict) else {}
    job = execution_context["job"]
    raw_candidate = execution_context["candidate"]
    candidate = (
        {
            **raw_candidate,
            "workflow_id": screening.get("workflow_id"),
            "public_workflow_id": screening.get("public_workflow_id"),
            "workflow_state": screening.get("workflow_state"),
        }
        if isinstance(raw_candidate, dict)
        else raw_candidate
    )
    if not job or not candidate:
        set_screening_job_failed(
            screening_id,
            "Job or candidate not found.",
        )
        return

    trace_id = str(uuid.uuid4())
    set_screening_job_running(screening_id, trace_id)

    try:
        result = asyncio.run(_run_pipeline(screening_id, job, candidate, trace_id, log_id))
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
        _persist_deliberation_v2_timeline(
            screening_id=screening_id,
            verification=verification,
            result=result,
        )
        _persist_analysis_runtime_timeline(
            screening_id=screening_id,
            result=result,
        )
        _emit_v2_operational_alerts(
            screening_id=screening_id,
            verification=verification,
        )
    except Exception as exc:  # noqa: BLE001 - fail-safe to manual review on degraded automation
        logger.exception("Screening orchestration failed; forcing manual review", extra={"screening_id": screening_id})
        error_text = str(exc).strip() or "screening pipeline failed"
        governance = (
            dict(exc.governance)
            if isinstance(getattr(exc, "governance", None), dict)
            else {
                "retry_events": [],
                "retry_recoveries": [],
                "degraded_stages": [],
                "failed_stages": [],
                "blocked_stages": [],
            }
        )
        append_screening_timeline_event(
            screening_id=int(screening_id),
            phase="error",
            event_type="degraded",
            payload={
                "status": "FAILED",
                "reason": "pipeline_exception",
                "error": redact_sensitive_text(error_text),
                "created_at": _utc_now_iso(),
            },
            visibility="STRUCTURED",
        )
        result, verification = _manual_review_fallback_result(
            job=job,
            candidate=candidate,
            trace_id=trace_id,
            error=error_text,
            governance=governance,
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


def _candidate_generation_job_is_terminal(status: str) -> bool:
    normalized = str(status or "").strip().upper()
    if normalized not in CANDIDATE_GENERATION_JOB_STATUSES:
        return True
    return normalized in {"CANCELLED", "SUCCEEDED", "COMPLETED_WITH_ERRORS", "FAILED"}


def _candidate_generation_job_is_cancelled(status: str) -> bool:
    return str(status or "").strip().upper() == "CANCELLED"


def _candidate_generation_job_cancelled(job_id: int) -> bool:
    current = get_candidate_generation_job(int(job_id))
    if not current:
        return True
    return _candidate_generation_job_is_cancelled(str(current.get("status") or ""))


def _candidate_generation_safe_error_message(exc: GenerationError) -> str:
    safe_messages = {
        "OPENAI_NOT_CONFIGURED": "Candidate generation is unavailable: model provider is not configured.",
        "OPENAI_QUOTA_EXCEEDED": "Candidate generation is unavailable: OpenAI quota exceeded.",
        "OPENAI_AUTH_FAILED": "Candidate generation is unavailable: OpenAI authentication failed.",
        "OPENAI_RATE_LIMITED": "Candidate generation is temporarily rate-limited.",
        "OPENAI_FAILED": "Candidate generation service is unavailable.",
        "OPENAI_INVALID_RESPONSE": "Candidate generation returned an invalid response.",
        "OPENAI_VALIDATION_FAILED": "Candidate generation returned unusable content.",
    }
    return safe_messages.get(exc.code, "Candidate generation failed.")


def _candidate_generation_normalize_resume(resume_text: str) -> str:
    lowered = str(resume_text or "").lower()
    alnum_only = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in lowered)
    return " ".join(alnum_only.split())


def _candidate_generation_resume_hash(normalized_resume_text: str) -> str:
    normalized = _candidate_generation_normalize_resume(normalized_resume_text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _candidate_generation_resume_tokens(normalized_resume_text: str) -> set[str]:
    return {
        token
        for token in normalized_resume_text.split()
        if len(token) >= 2 or token.isdigit()
    }


def _candidate_generation_resume_is_distinct(
    normalized_resume_text: str,
    candidate_tokens: set[str],
    seen_resume_fingerprints: list[tuple[str, set[str]]],
    *,
    similarity_threshold: float,
) -> bool:
    if not normalized_resume_text:
        return False
    for seen_normalized, seen_tokens in seen_resume_fingerprints:
        if normalized_resume_text == seen_normalized:
            return False
        union_count = len(candidate_tokens | seen_tokens)
        if union_count == 0:
            return False
        jaccard_similarity = len(candidate_tokens & seen_tokens) / float(union_count)
        if jaccard_similarity >= similarity_threshold:
            return False
    return True


def run_candidate_generation_job(job_id: int) -> None:
    job = get_candidate_generation_job(job_id)
    if not job:
        return
    if _candidate_generation_job_is_terminal(str(job.get("status") or "")):
        return

    if not set_candidate_generation_job_running(job_id):
        # Another worker may have moved this job into a terminal state.
        return

    running_job = get_candidate_generation_job(job_id)
    if not running_job:
        return

    requested_count = max(0, int(running_job.get("requested_count") or 0))
    if requested_count <= 0:
        set_candidate_generation_job_failed(job_id, "Requested count must be greater than zero.")
        return

    max_resume_chars = int(os.getenv("MAX_TEXT_CHARS", "50000"))
    max_distinct_retries = _read_int_env("CANDIDATE_GENERATION_MAX_DISTINCT_RETRIES", 3, minimum=0)
    max_id_retries = _read_int_env("CANDIDATE_GENERATION_MAX_ID_RETRIES", 3, minimum=1)
    distinct_similarity_threshold = _read_float_env(
        "CANDIDATE_GENERATION_DISTINCTNESS_SIMILARITY",
        0.93,
        minimum=0.5,
        maximum=1.0,
    )

    role_target = str(running_job.get("role_target") or "").strip()
    seniority = str(running_job.get("seniority") or "mid").strip() or "mid"
    location = str(running_job.get("location") or "Remote").strip() or "Remote"
    candidate_id_prefix = str(running_job.get("candidate_id_prefix") or "").strip() or None
    experience_years_raw = running_job.get("experience_years")
    experience_years = (
        float(experience_years_raw)
        if isinstance(experience_years_raw, (int, float))
        else None
    )
    skills = list(running_job.get("skills") or [])

    created_count = 0
    failed_count = 0
    duplicate_retry_count = 0
    created_candidate_ids: list[str] = []
    seen_resume_hashes: set[str] = set()
    seen_resume_fingerprints: list[tuple[str, set[str]]] = []
    latest_error: str | None = None

    # Treat existing records as part of the uniqueness baseline so new bulk runs
    # avoid generating profiles that are too similar to current stored candidates.
    existing_names: list[str] = []
    for existing_candidate in list_candidates(include_archived=False):
        cand_name = str(existing_candidate.get("candidate_name") or "").strip()
        if cand_name:
            existing_names.append(cand_name)
        normalized_existing_resume = _candidate_generation_normalize_resume(
            str(existing_candidate.get("extracted_text") or "")
        )
        if not normalized_existing_resume:
            continue
        seen_resume_hashes.add(_candidate_generation_resume_hash(normalized_existing_resume))
        seen_resume_fingerprints.append(
            (
                normalized_existing_resume,
                _candidate_generation_resume_tokens(normalized_existing_resume),
            )
        )

    try:
        for _ in range(requested_count):
            if _candidate_generation_job_cancelled(int(job_id)):
                return

            generated_candidate = None
            distinct_retries = 0

            while generated_candidate is None:
                if _candidate_generation_job_cancelled(int(job_id)):
                    return
                try:
                    generated = asyncio.run(
                        generate_candidates(
                            GenerationRequest(
                                role_target=role_target,
                                seniority=seniority,
                                experience_years=experience_years,
                                skills=skills,
                                location=location,
                                count=1,
                            ),
                            max_resume_chars=max_resume_chars,
                            existing_names=existing_names,
                        )
                    )
                    if not generated:
                        raise GenerationError(
                            "OPENAI_VALIDATION_FAILED",
                            "Candidate generation returned no candidate records.",
                        )
                    candidate = generated[0]
                except GenerationError as exc:
                    failed_count += 1
                    latest_error = _candidate_generation_safe_error_message(exc)
                    break
                except Exception:
                    logger.exception(
                        "Candidate generation worker failed during model request",
                        extra={"candidate_generation_job_id": int(job_id)},
                    )
                    failed_count += 1
                    latest_error = "Candidate generation service is unavailable."
                    break

                normalized_resume = _candidate_generation_normalize_resume(candidate.resume_text)
                candidate_hash = _candidate_generation_resume_hash(normalized_resume)
                candidate_tokens = _candidate_generation_resume_tokens(normalized_resume)

                if candidate_hash in seen_resume_hashes or not _candidate_generation_resume_is_distinct(
                    normalized_resume,
                    candidate_tokens,
                    seen_resume_fingerprints,
                    similarity_threshold=distinct_similarity_threshold,
                ):
                    duplicate_retry_count += 1
                    distinct_retries += 1
                    if distinct_retries > max_distinct_retries:
                        failed_count += 1
                        latest_error = (
                            "Unable to generate a distinct fictional resume within retry limits."
                        )
                        break
                    continue

                seen_resume_hashes.add(candidate_hash)
                seen_resume_fingerprints.append((normalized_resume, candidate_tokens))
                generated_candidate = candidate

            if generated_candidate is not None:
                if _candidate_generation_job_cancelled(int(job_id)):
                    return
                persisted = None
                id_retries = 0
                while persisted is None and id_retries < max_id_retries:
                    generated_id = build_candidate_id(candidate_id_prefix)
                    try:
                        persisted = create_candidate(
                            generated_id,
                            "generated",
                            generated_candidate.resume_text,
                        )
                    except sqlite3.IntegrityError:
                        id_retries += 1

                if persisted is None:
                    failed_count += 1
                    latest_error = "Failed to persist generated candidate due to ID collisions."
                else:
                    created_count += 1
                    created_candidate_ids.append(str(persisted["candidate_id"]))
                    cand_name = generated_candidate.candidate_name.strip()
                    if cand_name:
                        existing_names.append(cand_name)

            update_candidate_generation_job_progress(
                int(job_id),
                created_count=created_count,
                failed_count=failed_count,
                duplicate_retry_count=duplicate_retry_count,
                created_candidate_ids=created_candidate_ids,
            )
            if _candidate_generation_job_cancelled(int(job_id)):
                return
    except Exception:
        logger.exception(
            "Candidate generation worker failed unexpectedly",
            extra={"candidate_generation_job_id": int(job_id)},
        )
        set_candidate_generation_job_failed(
            int(job_id),
            "Candidate generation job failed unexpectedly.",
        )
        return

    if _candidate_generation_job_cancelled(int(job_id)):
        return

    if failed_count > 0:
        summary = f"{failed_count} of {requested_count} fictional resume(s) failed."
        if latest_error:
            summary = f"{summary} Last error: {latest_error}"
        set_candidate_generation_job_completed(
            int(job_id),
            completed_with_errors=True,
            error=summary,
        )
        return

    set_candidate_generation_job_completed(
        int(job_id),
        completed_with_errors=False,
        error=None,
    )


def _job_generation_job_is_terminal(status: str) -> bool:
    normalized = str(status or "").strip().upper()
    if normalized not in JOB_GENERATION_JOB_STATUSES:
        return True
    return normalized in {"CANCELLED", "SUCCEEDED", "COMPLETED_WITH_ERRORS", "FAILED"}


def _job_generation_job_is_cancelled(status: str) -> bool:
    return str(status or "").strip().upper() == "CANCELLED"


def _job_generation_job_cancelled(job_id: int) -> bool:
    current = get_job_generation_job(int(job_id))
    if not current:
        return True
    return _job_generation_job_is_cancelled(str(current.get("status") or ""))


def _job_generation_safe_error_message(exc: GenerationError) -> str:
    safe_messages = {
        "OPENAI_NOT_CONFIGURED": "Job generation is unavailable: model provider is not configured.",
        "OPENAI_QUOTA_EXCEEDED": "Job generation is unavailable: OpenAI quota exceeded.",
        "OPENAI_AUTH_FAILED": "Job generation is unavailable: OpenAI authentication failed.",
        "OPENAI_RATE_LIMITED": "Job generation is temporarily rate-limited.",
        "OPENAI_FAILED": "Job generation service is unavailable.",
        "OPENAI_INVALID_RESPONSE": "Job generation returned an invalid response.",
        "OPENAI_VALIDATION_FAILED": "Job generation returned unusable content.",
    }
    return safe_messages.get(exc.code, "Job generation failed.")


def _job_generation_normalize_text(text: str) -> str:
    lowered = str(text or "").lower()
    alnum_only = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in lowered)
    return " ".join(alnum_only.split())


def _job_generation_signature(
    *,
    title: str,
    description: str,
    mandatory_skills: list[str],
    preferred_skills: list[str],
) -> str:
    normalized_skills = sorted(
        {
            _job_generation_normalize_text(skill)
            for skill in [*mandatory_skills, *preferred_skills]
            if _job_generation_normalize_text(skill)
        }
    )
    payload = f"{title} {description} {' '.join(normalized_skills)}"
    return _job_generation_normalize_text(payload)


def _job_generation_signature_hash(normalized_signature: str) -> str:
    return hashlib.sha256(normalized_signature.encode("utf-8")).hexdigest()


def _job_generation_signature_tokens(normalized_signature: str) -> set[str]:
    return {
        token
        for token in normalized_signature.split()
        if len(token) >= 2 or token.isdigit()
    }


def _job_generation_is_distinct(
    normalized_signature: str,
    job_tokens: set[str],
    seen_signatures: list[tuple[str, set[str]]],
    *,
    similarity_threshold: float,
) -> bool:
    if not normalized_signature:
        return False
    for seen_normalized, seen_tokens in seen_signatures:
        if normalized_signature == seen_normalized:
            return False
        union_count = len(job_tokens | seen_tokens)
        if union_count == 0:
            return False
        jaccard_similarity = len(job_tokens & seen_tokens) / float(union_count)
        if jaccard_similarity >= similarity_threshold:
            return False
    return True


def _job_generation_apply_title_prefix(draft: GeneratedJobDraft, title_prefix: str | None) -> GeneratedJobDraft:
    cleaned_prefix = str(title_prefix or "").strip()
    if not cleaned_prefix:
        return draft

    cleaned_title = str(draft.title).strip()
    if cleaned_title.lower().startswith(cleaned_prefix.lower()):
        return draft

    prefixed_title = f"{cleaned_prefix} {cleaned_title}".strip()[:120].strip()
    if not prefixed_title:
        return draft

    return GeneratedJobDraft(
        title=prefixed_title,
        description=draft.description,
        mandatory_skills=list(draft.mandatory_skills),
        preferred_skills=list(draft.preferred_skills),
    )


def run_job_generation_job(job_id: int) -> None:
    job = get_job_generation_job(int(job_id))
    if not job:
        return
    if _job_generation_job_is_terminal(str(job.get("status") or "")):
        return

    if not set_job_generation_job_running(int(job_id)):
        return

    running_job = get_job_generation_job(int(job_id))
    if not running_job:
        return

    requested_count = max(0, int(running_job.get("requested_count") or 0))
    if requested_count <= 0:
        set_job_generation_job_failed(int(job_id), "Requested count must be greater than zero.")
        return

    max_description_chars = min(_read_int_env("MAX_TEXT_CHARS", 50000, minimum=1000), 12000)
    max_distinct_retries = _read_int_env("JOB_GENERATION_MAX_DISTINCT_RETRIES", 4, minimum=0)
    distinct_similarity_threshold = _read_float_env(
        "JOB_GENERATION_DISTINCTNESS_SIMILARITY",
        0.9,
        minimum=0.5,
        maximum=1.0,
    )
    title_prefix = str(running_job.get("title_prefix") or "").strip() or None

    created_count = 0
    failed_count = 0
    duplicate_retry_count = 0
    created_job_ids: list[int] = []
    seen_signature_hashes: set[str] = set()
    seen_signatures: list[tuple[str, set[str]]] = []
    latest_error: str | None = None

    # Use existing jobs as a uniqueness baseline so bulk fictional generation
    # avoids flooding the workspace with near-duplicate job postings.
    existing_titles: list[str] = []
    for existing_job in list_jobs(include_archived=False):
        existing_title = str(existing_job.get("title") or "").strip()
        if existing_title:
            existing_titles.append(existing_title)
        existing_signature = _job_generation_signature(
            title=str(existing_job.get("title") or ""),
            description=str(existing_job.get("description") or ""),
            mandatory_skills=[str(skill) for skill in (existing_job.get("mandatory_skills") or [])],
            preferred_skills=[str(skill) for skill in (existing_job.get("preferred_skills") or [])],
        )
        if not existing_signature:
            continue
        seen_signature_hashes.add(_job_generation_signature_hash(existing_signature))
        seen_signatures.append(
            (
                existing_signature,
                _job_generation_signature_tokens(existing_signature),
            )
        )

    try:
        for _ in range(requested_count):
            if _job_generation_job_cancelled(int(job_id)):
                return

            generated_job: GeneratedJobDraft | None = None
            distinct_retries = 0

            while generated_job is None:
                if _job_generation_job_cancelled(int(job_id)):
                    return
                try:
                    generated_job = asyncio.run(
                        generate_job_draft(
                            max_description_chars=max_description_chars,
                            existing_titles=existing_titles,
                        )
                    )
                    generated_job = _job_generation_apply_title_prefix(generated_job, title_prefix)
                except GenerationError as exc:
                    failed_count += 1
                    latest_error = _job_generation_safe_error_message(exc)
                    break
                except Exception:
                    logger.exception(
                        "Job generation worker failed during model request",
                        extra={"job_generation_job_id": int(job_id)},
                    )
                    failed_count += 1
                    latest_error = "Job generation service is unavailable."
                    break

                normalized_signature = _job_generation_signature(
                    title=generated_job.title,
                    description=generated_job.description,
                    mandatory_skills=list(generated_job.mandatory_skills),
                    preferred_skills=list(generated_job.preferred_skills),
                )
                signature_hash = _job_generation_signature_hash(normalized_signature)
                signature_tokens = _job_generation_signature_tokens(normalized_signature)

                if signature_hash in seen_signature_hashes or not _job_generation_is_distinct(
                    normalized_signature,
                    signature_tokens,
                    seen_signatures,
                    similarity_threshold=distinct_similarity_threshold,
                ):
                    duplicate_retry_count += 1
                    distinct_retries += 1
                    if distinct_retries > max_distinct_retries:
                        failed_count += 1
                        latest_error = "Unable to generate a distinct fictional job within retry limits."
                        generated_job = None
                        break
                    generated_job = None
                    continue

                seen_signature_hashes.add(signature_hash)
                seen_signatures.append((normalized_signature, signature_tokens))

            if generated_job is not None:
                if _job_generation_job_cancelled(int(job_id)):
                    return

                structured_requirements: Dict[str, Any] = {}
                try:
                    requirements_payload = {
                        "title": generated_job.title,
                        "description": generated_job.description,
                        "mandatory_skills": list(generated_job.mandatory_skills),
                        "preferred_skills": list(generated_job.preferred_skills),
                    }
                    requirement_output = asyncio.run(
                        post_json(
                            JOB_REQUIREMENT_URL,
                            requirements_payload,
                        )
                    )
                    if isinstance(requirement_output, dict):
                        candidate_requirements = requirement_output.get("structured_job_requirements")
                        if isinstance(candidate_requirements, dict):
                            structured_requirements = candidate_requirements
                except Exception:
                    logger.warning(
                        "Job requirement enrichment failed for generated fictional job; using fallback requirements",
                        extra={"job_generation_job_id": int(job_id)},
                    )

                if not structured_requirements:
                    structured_requirements = {
                        "mandatory_skills": list(generated_job.mandatory_skills),
                        "preferred_skills": list(generated_job.preferred_skills),
                    }

                try:
                    persisted = create_job(
                        title=generated_job.title,
                        description=generated_job.description,
                        mandatory_skills=list(generated_job.mandatory_skills),
                        preferred_skills=list(generated_job.preferred_skills),
                        structured_requirements=structured_requirements,
                    )
                    created_count += 1
                    created_job_ids.append(int(persisted["id"]))
                    existing_titles.append(generated_job.title)
                except Exception:
                    logger.exception(
                        "Failed to persist generated fictional job",
                        extra={"job_generation_job_id": int(job_id)},
                    )
                    failed_count += 1
                    latest_error = "Failed to persist generated fictional job."

            update_job_generation_job_progress(
                int(job_id),
                created_count=created_count,
                failed_count=failed_count,
                duplicate_retry_count=duplicate_retry_count,
                created_job_ids=created_job_ids,
            )
            if _job_generation_job_cancelled(int(job_id)):
                return
    except Exception:
        logger.exception(
            "Job generation worker failed unexpectedly",
            extra={"job_generation_job_id": int(job_id)},
        )
        set_job_generation_job_failed(
            int(job_id),
            "Job generation job failed unexpectedly.",
        )
        return

    if _job_generation_job_cancelled(int(job_id)):
        return

    if failed_count > 0:
        summary = f"{failed_count} of {requested_count} fictional job(s) failed."
        if latest_error:
            summary = f"{summary} Last error: {latest_error}"
        set_job_generation_job_completed(
            int(job_id),
            completed_with_errors=True,
            error=summary,
        )
        return

    set_job_generation_job_completed(
        int(job_id),
        completed_with_errors=False,
        error=None,
    )
