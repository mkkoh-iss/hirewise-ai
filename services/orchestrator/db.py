"""SQLite audit logging and storage for orchestrator."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import hashlib
import secrets
import uuid
from pathlib import Path
from typing import Dict, Any, Optional
from datetime import datetime, timedelta, timezone

from shared.decision_policy import build_human_review_sla, derive_escalation_category
from services.orchestrator.workflow_state import (
    WORKFLOW_STATE_ESCALATED,
    WORKFLOW_STATE_FAILED,
    WORKFLOW_STATE_IN_PROGRESS,
    WORKFLOW_STATE_PENDING,
    map_screening_workflow_state,
    assert_workflow_transition,
)


DB_PATH = Path(os.getenv("ORCHESTRATOR_DB_PATH", "orchestrator.db"))
TRUTHY_ENV_VALUES = {"1", "true", "yes", "on"}
FALSY_ENV_VALUES = {"0", "false", "no", "off"}
SCREENING_BASE_COLUMNS = (
    "id, public_id, workflow_id, public_workflow_id, job_id, candidate_id, status, workflow_state, "
    "stage, error, trace_id, idempotency_key, created_at, started_at, finished_at, archived_at"
)
SCREENING_META_COLUMNS = (
    f"{SCREENING_BASE_COLUMNS}, CASE WHEN result_json IS NULL THEN 0 ELSE 1 END AS has_result"
)
SCREENING_FULL_COLUMNS = f"{SCREENING_BASE_COLUMNS}, result_json"
MATCH_BASE_COLUMNS = "id, job_id, candidate_id, created_at"
MATCH_META_COLUMNS = (
    f"{MATCH_BASE_COLUMNS}, CASE WHEN screening_result_json IS NULL THEN 0 ELSE 1 END AS has_result"
)
MATCH_FULL_COLUMNS = f"{MATCH_BASE_COLUMNS}, screening_result_json"
SQLITE_SYNC_MODES = {"OFF", "NORMAL", "FULL", "EXTRA"}
SQLITE_TEMP_STORE_MODES = {"DEFAULT", "FILE", "MEMORY"}
SQLITE_TUNING_ENV_KEYS = (
    "ORCHESTRATOR_SQLITE_WAL_ENABLED",
    "ORCHESTRATOR_SQLITE_SYNCHRONOUS_MODE",
    "ORCHESTRATOR_SQLITE_CACHE_SIZE_KB",
    "ORCHESTRATOR_SQLITE_MMAP_SIZE_BYTES",
    "ORCHESTRATOR_SQLITE_TEMP_STORE",
)
_ALLOWED_TABLE_NAMES = frozenset({
    "audit_logs",
    "jobs",
    "candidates",
    "matches",
    "screening_jobs",
    "screening_reviews",
    "review_assignments",
    "review_assignment_events",
    "final_decisions",
    "ranking_snapshots",
    "users",
    "sessions",
    "applications",
    "recommendation_packages",
    "review_approvals",
    "review_overrides",
    "bias_incidents",
    "false_negative_feedback",
    "review_requirement_labels",
    "appeals",
    "audit_events_chain",
    "audit_anchors",
    "retention_runs",
    "policy_guardrail_state",
    "policy_guardrail_incidents",
    "job_closure_events",
    "resume_pool",
    "auto_match_runs",
    "auto_match_suggestions",
    "candidate_generation_jobs",
    "candidate_generation_items",
    "job_generation_jobs",
    "job_generation_items",
    "ui_events",
    "screening_timeline_events",
})
_SQL_IDENTIFIER_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_UI_EVENT_FILTER_FRAGMENTS = frozenset({
    "occurred_at >= ?",
    "occurred_at < ?",
    "route = ?",
    "flow_id = ?",
    "user_role = ?",
})


def _validate_table_name(name: str) -> str:
    if name not in _ALLOWED_TABLE_NAMES:
        raise ValueError(f"Disallowed table name: {name!r}")
    return name


def _validate_sql_identifier(name: str) -> str:
    if not _SQL_IDENTIFIER_PATTERN.fullmatch(name):
        raise ValueError(f"Disallowed SQL identifier: {name!r}")
    return name


def _validated_projection(columns: tuple[str, ...]) -> str:
    return ", ".join(_validate_sql_identifier(column) for column in columns)


def _validated_ui_event_where_clause(filters: list[str]) -> str:
    for clause in filters:
        if clause not in _UI_EVENT_FILTER_FRAGMENTS:
            raise ValueError(f"Disallowed UI event filter clause: {clause!r}")
    return " AND ".join(filters)
ROW_VALUE_FALLBACK_MARKERS = (
    "row value",
    "near \",\": syntax error",
)
_SQLITE_TUNING_CACHE: tuple[tuple[str | None, ...], Dict[str, Any]] | None = None
_ROW_VALUE_KEYSET_SUPPORTED: bool | None = None
USER_ROLES = {"ADMIN", "CANDIDATE"}
CANDIDATE_GENERATION_JOB_STATUSES = {
    "QUEUED",
    "RUNNING",
    "CANCELLED",
    "SUCCEEDED",
    "COMPLETED_WITH_ERRORS",
    "FAILED",
}
JOB_GENERATION_JOB_STATUSES = set(CANDIDATE_GENERATION_JOB_STATUSES)
PUBLIC_ID_TOKEN_BYTES = 12
TIMELINE_EVENT_MODEL_VERSION = "screening.timeline.v1"
TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL = "internal_full"
TIMELINE_VISIBILITY_SCOPE_HIRING_TEAM_LIMITED = "hiring_team_limited"
TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE = "candidate_safe"
TIMELINE_CANDIDATE_SAFE_EVENT_TYPES = {
    "stage_marker",
    "stage_retrying",
    "stage_retry_recovered",
    "stage_degraded",
    "stage_failed",
    "stage_blocked",
}
TIMELINE_STANDARD_EVENT_TYPES = {
    "stage_marker": "workflow.stage.started",
    "stage_retrying": "workflow.stage.retrying",
    "stage_retry_recovered": "workflow.stage.recovered",
    "stage_degraded": "workflow.stage.degraded",
    "stage_failed": "workflow.stage.failed",
    "stage_blocked": "workflow.stage.blocked",
    "analysis_runtime_summary": "workflow.runtime.summarized",
    "round_started": "deliberation.round.started",
    "agent_assessment": "deliberation.assessment.recorded",
    "challenge": "deliberation.challenge.raised",
    "rebuttal": "deliberation.rebuttal.recorded",
    "recommendation_revision": "deliberation.recommendation.revised",
    "conflict_recorded": "deliberation.conflict.recorded",
    "conflict_resolved": "deliberation.conflict.resolved",
    "consensus": "deliberation.consensus.reached",
    "verifier_persisted": "verifier.package.persisted",
    "package_ready": "verifier.package.ready",
    "agent_output_envelope": "workflow.agent.output",
    "verifier_summary": "verifier.summary",
}
TIMELINE_PIPELINE_STAGE_ORDER = (
    "job_requirement",
    "resume_analysis",
    "matching",
    "fairness",
    "explanation",
    "sse_deliberation",
    "verifier_escalation",
)
TIMELINE_PHASE_ORDER = (
    "initial_analysis",
    "challenge_rebuttal",
    "recommendation_revision",
    "conflict_resolution",
    "consensus",
)


def build_public_id(prefix: str) -> str:
    normalized_prefix = str(prefix or "").strip().lower()
    if not normalized_prefix:
        raise RuntimeError("public id prefix is required")
    return f"{normalized_prefix}_{secrets.token_hex(PUBLIC_ID_TOKEN_BYTES)}"


def build_workflow_id() -> str:
    return str(uuid.uuid4())


def _env_bool(name: str, default: bool = False) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    cleaned = raw_value.strip().lower()
    if cleaned in TRUTHY_ENV_VALUES:
        return True
    if cleaned in FALSY_ENV_VALUES:
        return False
    return default


def _screening_compact_result_mode_enabled() -> bool:
    return _env_bool("SCREENING_COMPACT_RESULT_MODE", default=True)


def _audit_log_retention_days() -> int:
    raw_value = os.getenv("AUDIT_LOG_RETENTION_DAYS", "30").strip()
    try:
        retention_days = int(raw_value)
    except ValueError as exc:
        raise RuntimeError("AUDIT_LOG_RETENTION_DAYS must be an integer.") from exc
    if retention_days <= 0:
        raise RuntimeError("AUDIT_LOG_RETENTION_DAYS must be >= 1.")
    return retention_days


def _compact_screening_job_result(result: Dict[str, Any], trace_id: str) -> Dict[str, Any]:
    return {
        "screening_result": result.get("screening_result"),
        "trace_id": trace_id,
        "trace_stored_in_audit": True,
    }


def _json_object(value: str | None) -> Dict[str, Any]:
    raw_value = str(value or "").strip()
    if not raw_value:
        return {}
    try:
        parsed = json.loads(raw_value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _screening_result_from_value(value: Any) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    screening_result = value.get("screening_result")
    if isinstance(screening_result, dict):
        return screening_result
    return value


def _json_array(value: str | None) -> list[Any]:
    raw_value = str(value or "").strip()
    if not raw_value:
        return []
    try:
        parsed = json.loads(raw_value)
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []


def _int_or_none(value: Any) -> int | None:
    try:
        resolved = int(value)
    except (TypeError, ValueError):
        return None
    return resolved


def _normalize_timeline_visibility_scope(value: str | None) -> str:
    cleaned = str(value or "").strip().lower()
    if cleaned in {
        TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL,
        TIMELINE_VISIBILITY_SCOPE_HIRING_TEAM_LIMITED,
        TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE,
    }:
        return cleaned
    return TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL


def _timeline_visibility_class(event_type: str, visibility: str) -> str:
    if str(visibility or "").strip().upper() == "RESTRICTED":
        return TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL
    if event_type in TIMELINE_CANDIDATE_SAFE_EVENT_TYPES:
        return TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE
    return TIMELINE_VISIBILITY_SCOPE_HIRING_TEAM_LIMITED


def _timeline_visible_to(visibility_class: str) -> list[str]:
    if visibility_class == TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL:
        return ["admin"]
    if visibility_class == TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE:
        return ["admin", "hiring_team", "candidate"]
    return ["admin", "hiring_team"]


def _timeline_standard_event_type(event_type: str) -> str:
    cleaned = str(event_type or "").strip().lower()
    if cleaned in TIMELINE_STANDARD_EVENT_TYPES:
        return TIMELINE_STANDARD_EVENT_TYPES[cleaned]
    if not cleaned:
        return "timeline.event"
    return f"timeline.{cleaned.replace(' ', '_')}"


def _timeline_progress_metadata(
    *,
    phase: str,
    event_type: str,
    agent_id: str | None,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    progress: Dict[str, Any] = {}
    workflow_state = str(payload.get("workflow_state") or "").strip()
    if workflow_state:
        progress["workflow_state"] = workflow_state

    status = str(
        payload.get("status")
        or payload.get("canonical_status")
        or payload.get("verification_status")
        or ""
    ).strip()
    if status:
        progress["status"] = status

    stage = str(payload.get("stage") or payload.get("stage_name") or agent_id or "").strip()
    if stage:
        progress["stage"] = stage
        if stage in TIMELINE_PIPELINE_STAGE_ORDER:
            stage_index = TIMELINE_PIPELINE_STAGE_ORDER.index(stage) + 1
            stage_total = len(TIMELINE_PIPELINE_STAGE_ORDER)
            progress["stage_index"] = stage_index
            progress["stage_total"] = stage_total
            progress["percent"] = round((stage_index / stage_total) * 100.0, 2)

    round_index = _int_or_none(payload.get("round_index"))
    if round_index is not None and round_index > 0:
        progress["round_index"] = round_index

    cleaned_phase = str(phase or "").strip()
    if cleaned_phase:
        progress["phase"] = cleaned_phase
        if cleaned_phase in TIMELINE_PHASE_ORDER:
            phase_index = TIMELINE_PHASE_ORDER.index(cleaned_phase) + 1
            progress["phase_index"] = phase_index
            progress["phase_total"] = len(TIMELINE_PHASE_ORDER)
            if "percent" not in progress:
                progress["percent"] = round((phase_index / len(TIMELINE_PHASE_ORDER)) * 100.0, 2)

    label_parts: list[str] = []
    if "stage_index" in progress and "stage_total" in progress:
        label_parts.append(f"stage {progress['stage_index']}/{progress['stage_total']}")
    if "round_index" in progress:
        label_parts.append(f"round {progress['round_index']}")
    elif "phase_index" in progress and "phase_total" in progress and cleaned_phase != "pipeline":
        label_parts.append(f"phase {progress['phase_index']}/{progress['phase_total']}")
    if label_parts:
        progress["label"] = " · ".join(label_parts)
    elif event_type == "package_ready":
        progress["label"] = "finalized"
    return progress
    try:
        parsed = json.loads(raw_value)
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []


def _mapping(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _string_list(
    value: Any,
    *,
    max_items: int = 24,
    max_length: int = 160,
) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    seen: set[str] = set()
    for raw_item in value:
        item = str(raw_item or "").strip()
        if not item:
            continue
        normalized = item[:max_length]
        if normalized in seen:
            continue
        seen.add(normalized)
        items.append(normalized)
        if len(items) >= max_items:
            break
    return items


def _normalize_confidence_unit_interval(value: Any) -> float | None:
    if not isinstance(value, (int, float)):
        return None
    normalized = float(value)
    if normalized > 1.0:
        normalized = normalized / 100.0
    return max(0.0, min(1.0, normalized))


def _screening_result_escalation_payload(screening_result: Dict[str, Any]) -> Dict[str, Any]:
    trace = _mapping(screening_result.get("reasoning_trace"))
    for trace_key in ("escalation_decision", "escalation_review"):
        escalation_trace = _mapping(trace.get(trace_key))
        nested = _mapping(escalation_trace.get("escalation_decision"))
        if nested:
            return nested
        if escalation_trace:
            return escalation_trace
    direct = _mapping(screening_result.get("escalation_decision"))
    nested = _mapping(direct.get("escalation_decision"))
    if nested:
        return nested
    return direct


def _review_operating_metadata(
    *,
    screening_result: Dict[str, Any],
    created_at: str,
    review_status: str = "OPEN",
    resolved_at: str | None = None,
) -> Dict[str, Any]:
    decision_payload = _screening_result_escalation_payload(screening_result)
    reason_code = str(decision_payload.get("reason_code") or "MANUAL_REVIEW_BAND").strip().upper() or "MANUAL_REVIEW_BAND"
    decision_path = _string_list(decision_payload.get("decision_path"), max_items=24, max_length=120)
    original_action = str(screening_result.get("action") or "ESCALATE").strip().upper() or "ESCALATE"
    fairness_routing_reason = str(decision_payload.get("fairness_routing_reason") or "").strip().upper()
    if not fairness_routing_reason:
        if reason_code.startswith("FAIRNESS"):
            fairness_routing_reason = reason_code
        elif bool(decision_payload.get("fairness_hard_gate_applied")):
            fairness_routing_reason = "FAIRNESS_HARD_GATE"
        else:
            fairness_routing_reason = "FAIRNESS_CLEAR"
    evidence_status = str(decision_payload.get("evidence_status") or "").strip().upper()
    if evidence_status not in {"SUFFICIENT", "INSUFFICIENT", "MISSING"}:
        if _string_list(decision_payload.get("insufficient_evidence_reasons")):
            evidence_status = "INSUFFICIENT"
        elif decision_payload.get("evidence_signal_available") is False:
            evidence_status = "MISSING"
        elif decision_payload.get("evidence_signal_available") is True:
            evidence_status = "SUFFICIENT"
        else:
            evidence_status = ""
    confidence_pct: float | None = None
    confidence_pct_raw = decision_payload.get("confidence_pct")
    if isinstance(confidence_pct_raw, (int, float)):
        confidence_pct = float(confidence_pct_raw)
    elif isinstance(decision_payload.get("confidence"), (int, float)):
        confidence_pct = float(decision_payload["confidence"])
        if confidence_pct <= 1.0:
            confidence_pct *= 100.0
    category = str(
        decision_payload.get("category")
        or derive_escalation_category(
            reason_code=reason_code,
            action=original_action,
            decision_path=decision_path,
        )
    ).strip().upper() or "BORDERLINE"
    original_reason = str(
        decision_payload.get("reason")
        or screening_result.get("explanation")
        or "Manual review required."
    ).strip()
    original_decision = {
        "action": original_action,
        "reason": original_reason,
        "reason_code": reason_code,
        "decision_path": decision_path,
        "confidence": _normalize_confidence_unit_interval(
            decision_payload.get("confidence", screening_result.get("confidence"))
        ),
        "confidence_pct": confidence_pct,
        "score": float(screening_result["score"]) if isinstance(screening_result.get("score"), (int, float)) else None,
        "should_escalate": bool(screening_result.get("should_escalate", False)),
        "category": category,
        "policy_version": str(decision_payload.get("policy_version") or "").strip(),
        "fairness_risk_score": decision_payload.get("fairness_risk_score"),
        "fairness_hard_gate_applied": bool(decision_payload.get("fairness_hard_gate_applied")),
        "fairness_findings": _string_list(decision_payload.get("fairness_findings")),
        "fairness_routing_reason": fairness_routing_reason,
        "evidence_status": evidence_status,
        "auto_approve_eligible": bool(decision_payload.get("auto_approve_eligible")),
        "auto_approve_blockers": _string_list(decision_payload.get("auto_approve_blockers")),
        "blocking_mandatory_gaps": _string_list(decision_payload.get("blocking_mandatory_gaps")),
        "insufficient_evidence_reasons": _string_list(decision_payload.get("insufficient_evidence_reasons")),
        "created_at": created_at,
    }
    sla_payload = build_human_review_sla(
        category,
        created_at=created_at,
        resolved_at=resolved_at,
        review_status=review_status,
        base=_mapping(decision_payload.get("sla")),
    )
    return {
        "category": category,
        "reason_code": reason_code,
        "decision_path": decision_path,
        "original_decision": original_decision,
        "sla": sla_payload,
    }


def _reviewer_obligations_for_finalization(
    *,
    review: Dict[str, Any],
    approvals: list[Dict[str, Any]],
    overrides: list[Dict[str, Any]],
    final_action: str,
    final_reason: str,
    final_summary: str,
) -> list[Dict[str, Any]]:
    original_decision = _mapping(review.get("original_decision"))
    original_action = str(original_decision.get("action") or review.get("ai_action") or "").strip().upper()
    fairness_flags = _string_list(review.get("fairness_flags"), max_items=20, max_length=200)
    obligations: list[Dict[str, Any]] = [
        {
            "code": "REVIEW_ORIGINAL_DECISION",
            "required": True,
            "status": "completed" if original_action else "missing",
        },
        {
            "code": "DOCUMENT_FINAL_RATIONALE",
            "required": True,
            "status": "completed" if final_reason.strip() else "missing",
        },
    ]
    if str(review.get("escalation_category") or "") == "FAIRNESS" or fairness_flags:
        obligations.append(
            {
                "code": "ASSESS_FAIRNESS_IMPACT",
                "required": True,
                "status": "completed",
                "evidence": fairness_flags,
            }
        )
    if original_action and final_action and original_action != final_action:
        obligations.append(
            {
                "code": "EXPLAIN_DECISION_DELTA",
                "required": True,
                "status": "completed" if final_reason.strip() or final_summary.strip() else "missing",
            }
        )
    if overrides:
        override_documented = any(
            item.get("evidence_refs")
            or "HUMAN_JUDGMENT:" in str(item.get("override_notes") or "").upper()
            for item in overrides
        )
        obligations.append(
            {
                "code": "RECORD_OVERRIDE_BASIS",
                "required": True,
                "status": "completed" if override_documented else "missing",
            }
        )
    distinct_approvers = {int(item.get("admin_user_id") or 0) for item in approvals if int(item.get("admin_user_id") or 0) > 0}
    obligations.append(
        {
            "code": "DUAL_APPROVAL_CHECK",
            "required": bool(approvals),
            "status": (
                "completed"
                if len(distinct_approvers) >= 2
                else ("not_required" if not approvals else "pending")
            ),
        }
    )
    return obligations


def _reviewer_action_history(
    *,
    assignment_events: list[Dict[str, Any]],
    approvals: list[Dict[str, Any]],
    overrides: list[Dict[str, Any]],
    finalization: Dict[str, Any],
) -> list[Dict[str, Any]]:
    actions: list[Dict[str, Any]] = []
    for event in assignment_events:
        actions.append(
            {
                "action_type": str(event.get("action") or "ASSIGNED").upper(),
                "source": "assignment_event",
                "actor_user_id": event.get("actor_user_id"),
                "actor_email": event.get("actor_email"),
                "created_at": event.get("created_at"),
                "note": str(event.get("note") or ""),
            }
        )
    for approval in approvals:
        actions.append(
            {
                "action_type": f"APPROVAL_LEVEL_{int(approval.get('level') or 0)}",
                "source": "review_approval",
                "actor_user_id": approval.get("admin_user_id"),
                "actor_email": approval.get("admin_email"),
                "created_at": approval.get("created_at"),
                "note": str(approval.get("notes") or ""),
            }
        )
    for override in overrides:
        actions.append(
            {
                "action_type": str(override.get("override_type") or "OVERRIDE"),
                "source": "review_override",
                "actor_user_id": override.get("actor_user_id"),
                "actor_email": override.get("actor_email"),
                "created_at": override.get("created_at"),
                "note": str(override.get("override_notes") or ""),
                "evidence_refs": list(override.get("evidence_refs") or []),
            }
        )
    actions.append(finalization)
    actions.sort(key=lambda item: (str(item.get("created_at") or ""), str(item.get("action_type") or "")))
    return actions


def _ordered_stage_names(*containers: Any) -> list[str]:
    preferred_order = (
        "job_requirement",
        "resume_analysis",
        "matching",
        "fairness",
        "explanation",
        "escalation",
        "sse_deliberation",
        "verifier",
    )
    seen: set[str] = set()
    ordered: list[str] = []
    for stage_name in preferred_order:
        for container in containers:
            if isinstance(container, dict) and stage_name in container and stage_name not in seen:
                ordered.append(stage_name)
                seen.add(stage_name)
                break
    for container in containers:
        if not isinstance(container, dict):
            continue
        for raw_name in container.keys():
            stage_name = str(raw_name or "").strip()
            if not stage_name or stage_name in seen:
                continue
            ordered.append(stage_name)
            seen.add(stage_name)
    return ordered


def _stage_provenance_entries(reasoning_trace: Dict[str, Any]) -> list[Dict[str, Any]]:
    agent_output_envelopes = _mapping(reasoning_trace.get("agent_output_envelopes"))
    analysis_runtime = _mapping(reasoning_trace.get("analysis_runtime"))
    entries: list[Dict[str, Any]] = []
    for stage_name in _ordered_stage_names(agent_output_envelopes, analysis_runtime):
        envelope = _mapping(agent_output_envelopes.get(stage_name))
        runtime = _mapping(analysis_runtime.get(stage_name))
        reason_codes = _string_list(envelope.get("reason_codes"))
        flags = _string_list(envelope.get("flags"))
        score_raw = envelope.get("score")
        confidence_raw = envelope.get("confidence")
        entry: Dict[str, Any] = {
            "stage_name": stage_name,
            "agent_name": str(envelope.get("agent_name") or stage_name).strip(),
            "canonical_status": str(
                envelope.get("canonical_status") or runtime.get("status") or "completed"
            ).strip(),
            "reason_codes": reason_codes,
            "flags": flags,
            "model_version": str(
                envelope.get("model_version") or runtime.get("model_version") or runtime.get("model") or ""
            ).strip(),
            "persona_version": str(envelope.get("persona_version") or "").strip(),
            "started_at": str(envelope.get("started_at") or runtime.get("started_at") or "").strip(),
            "completed_at": str(envelope.get("completed_at") or runtime.get("completed_at") or "").strip(),
        }
        if isinstance(score_raw, (int, float)):
            entry["score"] = float(score_raw)
        if isinstance(confidence_raw, (int, float)):
            entry["confidence"] = float(confidence_raw)
        entries.append(entry)
    return entries


def _screening_workflow_provenance(
    *,
    screening_row: sqlite3.Row | None,
    result: Dict[str, Any],
    trace_id: str | None = None,
    recorded_at: str | None = None,
) -> Dict[str, Any]:
    screening_result = _screening_result_from_value(result)
    reasoning_trace = _mapping(screening_result.get("reasoning_trace"))
    stage_provenance = _stage_provenance_entries(reasoning_trace)
    aggregated_reason_codes = _string_list(
        [code for item in stage_provenance for code in item.get("reason_codes", [])],
        max_items=64,
    )

    workflow_id = ""
    public_workflow_id = ""
    workflow_state = ""
    if screening_row is not None:
        workflow_id = str(screening_row["workflow_id"] or "").strip()
        public_workflow_id = str(
            screening_row["public_workflow_id"] or screening_row["public_id"] or ""
        ).strip()
        workflow_state = map_screening_workflow_state(
            screening_row["status"],
            screening_result=screening_result,
            stored_state=screening_row["workflow_state"] if "workflow_state" in screening_row.keys() else None,
        )
    verifier_audit = _mapping(reasoning_trace.get("verifier_audit"))
    recommendation_trust = _mapping(reasoning_trace.get("recommendation_trust"))
    deliberation_v2 = _mapping(reasoning_trace.get("deliberation_v2"))
    deliberation_v3 = _mapping(reasoning_trace.get("deliberation_v3"))

    runtime_versions = {
        item["stage_name"]: {
            "model_version": str(item.get("model_version") or ""),
            "persona_version": str(item.get("persona_version") or ""),
            "canonical_status": str(item.get("canonical_status") or ""),
            "started_at": str(item.get("started_at") or ""),
            "completed_at": str(item.get("completed_at") or ""),
            "reason_codes": list(item.get("reason_codes") or []),
        }
        for item in stage_provenance
    }

    provenance: Dict[str, Any] = {
        "workflow_id": workflow_id,
        "public_workflow_id": public_workflow_id,
        "workflow_state": workflow_state,
        "trace_id": str(trace_id or (screening_row["trace_id"] if screening_row is not None else "") or "").strip(),
        "recorded_at": str(
            recorded_at
            or (
                screening_row["finished_at"]
                if screening_row is not None and "finished_at" in screening_row.keys()
                else ""
            )
            or _utc_now_iso()
        ).strip(),
        "analysis_engine": str(reasoning_trace.get("analysis_engine") or "").strip(),
        "analysis_runtime_version": str(reasoning_trace.get("analysis_runtime_version") or "").strip(),
        "result_action": str(screening_result.get("action") or "").strip().upper(),
        "should_escalate": bool(screening_result.get("should_escalate", False)),
        "reason_codes": aggregated_reason_codes,
        "stage_provenance": stage_provenance,
        "runtime_versions": runtime_versions,
    }

    verifier_payload = {
        "status": str(
            recommendation_trust.get("status") or verifier_audit.get("status") or ""
        ).strip(),
        "package_id": str(
            recommendation_trust.get("package_id") or verifier_audit.get("package_id") or ""
        ).strip(),
        "sse_version": str(
            recommendation_trust.get("sse_version") or verifier_audit.get("sse_version") or ""
        ).strip(),
        "trusted": bool(
            recommendation_trust.get("trusted")
            if "trusted" in recommendation_trust
            else verifier_audit.get("trusted", False)
        ),
        "errors": _string_list(
            recommendation_trust.get("errors") or verifier_audit.get("errors") or [],
            max_items=24,
            max_length=200,
        ),
    }
    if any(
        verifier_payload.get(key)
        for key in ("status", "package_id", "sse_version", "trusted", "errors")
    ):
        provenance["verifier"] = verifier_payload

    deliberation_payload: Dict[str, Any] = {}
    if deliberation_v2:
        deliberation_payload["v2"] = {
            "timeline_cursor": deliberation_v2.get("timeline_cursor"),
            "model_version": str(deliberation_v2.get("model_version") or "").strip(),
            "reasoning_effort": str(deliberation_v2.get("reasoning_effort") or "").strip(),
            "round_count": int(deliberation_v2.get("round_count") or 0) if deliberation_v2.get("round_count") else 0,
        }
    if deliberation_v3:
        deliberation_payload["v3"] = {
            "timeline_cursor": deliberation_v3.get("timeline_cursor"),
            "model_version": str(deliberation_v3.get("model_version") or "").strip(),
            "reasoning_effort": str(deliberation_v3.get("reasoning_effort") or "").strip(),
            "round_count": int(deliberation_v3.get("round_count") or 0) if deliberation_v3.get("round_count") else 0,
            "conflict_count": int(deliberation_v3.get("conflict_count") or 0)
            if deliberation_v3.get("conflict_count")
            else 0,
        }
    if deliberation_payload:
        provenance["deliberation"] = deliberation_payload

    return provenance


def _timeline_event_provenance(payload: Dict[str, Any]) -> Dict[str, Any]:
    agent_output_envelope = _mapping(payload.get("agent_output_envelope"))
    provenance: Dict[str, Any] = {
        "workflow_id": str(payload.get("workflow_id") or agent_output_envelope.get("workflow_id") or "").strip(),
        "public_workflow_id": str(payload.get("public_workflow_id") or "").strip(),
        "workflow_state": str(payload.get("workflow_state") or "").strip(),
        "trace_id": str(payload.get("trace_id") or "").strip(),
        "model_version": str(
            payload.get("model_version")
            or agent_output_envelope.get("model_version")
            or _mapping(payload.get("analysis_runtime")).get("model_version")
            or _mapping(payload.get("analysis_runtime")).get("model")
            or ""
        ).strip(),
        "persona_version": str(
            payload.get("persona_version") or agent_output_envelope.get("persona_version") or ""
        ).strip(),
        "started_at": str(
            payload.get("started_at")
            or agent_output_envelope.get("started_at")
            or _mapping(payload.get("analysis_runtime")).get("started_at")
            or ""
        ).strip(),
        "completed_at": str(
            payload.get("completed_at")
            or agent_output_envelope.get("completed_at")
            or _mapping(payload.get("analysis_runtime")).get("completed_at")
            or ""
        ).strip(),
        "canonical_status": str(
            payload.get("canonical_status") or agent_output_envelope.get("canonical_status") or ""
        ).strip(),
        "stage_name": str(payload.get("stage_name") or agent_output_envelope.get("stage_name") or "").strip(),
        "agent_name": str(payload.get("agent_name") or agent_output_envelope.get("agent_name") or "").strip(),
    }
    reason_codes = _string_list(payload.get("reason_codes") or agent_output_envelope.get("reason_codes"))
    if reason_codes:
        provenance["reason_codes"] = reason_codes
    return {key: value for key, value in provenance.items() if value not in ("", [], None)}


def _recommendation_package_timeline_events(
    *,
    package: Dict[str, Any],
    workflow_provenance: Dict[str, Any],
) -> list[Dict[str, Any]]:
    existing_events = [dict(item) for item in package.get("timeline_events", []) if isinstance(item, dict)]
    existing_keys = {
        (
            str(item.get("event_type") or ""),
            str(item.get("stage_name") or item.get("agent_id") or ""),
            str(item.get("created_at") or ""),
        )
        for item in existing_events
    }
    workflow_id = str(workflow_provenance.get("workflow_id") or "").strip()
    public_workflow_id = str(workflow_provenance.get("public_workflow_id") or "").strip()
    workflow_state = str(workflow_provenance.get("workflow_state") or "").strip()
    recorded_at = str(workflow_provenance.get("recorded_at") or _utc_now_iso()).strip()

    for stage in workflow_provenance.get("stage_provenance", []):
        if not isinstance(stage, dict):
            continue
        created_at = str(stage.get("completed_at") or stage.get("started_at") or recorded_at).strip()
        stage_name = str(stage.get("stage_name") or "").strip()
        event = {
            "event_type": "agent_output_envelope",
            "phase": "stage_provenance",
            "agent_id": stage_name or str(stage.get("agent_name") or "").strip(),
            "stage_name": stage_name,
            "agent_name": str(stage.get("agent_name") or stage_name).strip(),
            "workflow_id": workflow_id,
            "public_workflow_id": public_workflow_id,
            "workflow_state": workflow_state,
            "canonical_status": str(stage.get("canonical_status") or "").strip(),
            "model_version": str(stage.get("model_version") or "").strip(),
            "persona_version": str(stage.get("persona_version") or "").strip(),
            "reason_codes": list(stage.get("reason_codes") or []),
            "started_at": str(stage.get("started_at") or "").strip(),
            "completed_at": str(stage.get("completed_at") or "").strip(),
            "created_at": created_at,
        }
        key = (event["event_type"], event["stage_name"], event["created_at"])
        if key in existing_keys:
            continue
        existing_events.append(event)
        existing_keys.add(key)

    verifier = _mapping(workflow_provenance.get("verifier"))
    if verifier:
        created_at = recorded_at
        event = {
            "event_type": "verifier_summary",
            "phase": "consensus",
            "agent_id": "verifier",
            "workflow_id": workflow_id,
            "public_workflow_id": public_workflow_id,
            "workflow_state": workflow_state,
            "verification_status": str(verifier.get("status") or "").strip(),
            "trusted": bool(verifier.get("trusted", False)),
            "package_id": str(verifier.get("package_id") or package.get("package_id") or "").strip(),
            "sse_version": str(verifier.get("sse_version") or package.get("sse_version") or "").strip(),
            "errors": list(verifier.get("errors") or []),
            "created_at": created_at,
        }
        key = (event["event_type"], "verifier", event["created_at"])
        if key not in existing_keys:
            existing_events.append(event)
    return existing_events

def _parse_sqlite_tuning_env() -> Dict[str, Any]:
    wal_enabled = os.getenv("ORCHESTRATOR_SQLITE_WAL_ENABLED", "false").strip().lower()
    if wal_enabled not in {"0", "1", "false", "true", "no", "yes"}:
        raise RuntimeError(
            "ORCHESTRATOR_SQLITE_WAL_ENABLED must be true/false."
        )

    raw_sync = os.getenv("ORCHESTRATOR_SQLITE_SYNCHRONOUS_MODE", "").strip().upper()
    if raw_sync and raw_sync not in SQLITE_SYNC_MODES:
        allowed = ", ".join(sorted(SQLITE_SYNC_MODES))
        raise RuntimeError(
            f"ORCHESTRATOR_SQLITE_SYNCHRONOUS_MODE must be one of: {allowed}."
        )

    raw_cache_kb = os.getenv("ORCHESTRATOR_SQLITE_CACHE_SIZE_KB", "").strip()
    cache_kb: int | None = None
    if raw_cache_kb:
        try:
            cache_kb = int(raw_cache_kb)
        except ValueError as exc:
            raise RuntimeError(
                "ORCHESTRATOR_SQLITE_CACHE_SIZE_KB must be a positive integer."
            ) from exc
        if cache_kb <= 0:
            raise RuntimeError(
                "ORCHESTRATOR_SQLITE_CACHE_SIZE_KB must be a positive integer."
            )

    raw_mmap_size = os.getenv("ORCHESTRATOR_SQLITE_MMAP_SIZE_BYTES", "").strip()
    mmap_size: int | None = None
    if raw_mmap_size:
        try:
            mmap_size = int(raw_mmap_size)
        except ValueError as exc:
            raise RuntimeError(
                "ORCHESTRATOR_SQLITE_MMAP_SIZE_BYTES must be a non-negative integer."
            ) from exc
        if mmap_size < 0:
            raise RuntimeError(
                "ORCHESTRATOR_SQLITE_MMAP_SIZE_BYTES must be a non-negative integer."
            )

    raw_temp_store = os.getenv("ORCHESTRATOR_SQLITE_TEMP_STORE", "").strip().upper()
    if raw_temp_store and raw_temp_store not in SQLITE_TEMP_STORE_MODES:
        allowed = ", ".join(sorted(SQLITE_TEMP_STORE_MODES))
        raise RuntimeError(
            f"ORCHESTRATOR_SQLITE_TEMP_STORE must be one of: {allowed}."
        )

    return {
        "wal_enabled": wal_enabled in {"1", "true", "yes"},
        "synchronous_mode": raw_sync or None,
        "cache_kb": cache_kb,
        "mmap_size": mmap_size,
        "temp_store": raw_temp_store or None,
    }


def _sqlite_tuning_signature() -> tuple[str | None, ...]:
    return tuple(os.getenv(key) for key in SQLITE_TUNING_ENV_KEYS)


def _get_sqlite_tuning_config(*, force_reload: bool = False) -> Dict[str, Any]:
    global _SQLITE_TUNING_CACHE

    signature = _sqlite_tuning_signature()
    if not force_reload and _SQLITE_TUNING_CACHE and _SQLITE_TUNING_CACHE[0] == signature:
        return _SQLITE_TUNING_CACHE[1]

    cfg = _parse_sqlite_tuning_env()
    _SQLITE_TUNING_CACHE = (signature, cfg)
    return cfg


def validate_sqlite_tuning_config() -> None:
    _get_sqlite_tuning_config(force_reload=True)


def _apply_persistent_sqlite_pragmas(conn: sqlite3.Connection, cfg: Dict[str, Any]) -> None:
    # journal_mode is persisted in SQLite and does not need to run for every connection.
    if cfg["wal_enabled"]:
        conn.execute("PRAGMA journal_mode = WAL")


def _apply_connection_sqlite_pragmas(conn: sqlite3.Connection, cfg: Dict[str, Any]) -> None:
    # These pragmas are connection scoped and must be set for each new connection.
    if cfg["synchronous_mode"]:
        conn.execute(f"PRAGMA synchronous = {cfg['synchronous_mode']}")
    if cfg["cache_kb"] is not None:
        # Negative values for cache_size are interpreted as KiB.
        conn.execute(f"PRAGMA cache_size = {-int(cfg['cache_kb'])}")
    if cfg["mmap_size"] is not None:
        conn.execute(f"PRAGMA mmap_size = {int(cfg['mmap_size'])}")
    if cfg["temp_store"]:
        conn.execute(f"PRAGMA temp_store = {cfg['temp_store']}")


def _connect(cfg: Dict[str, Any] | None = None) -> sqlite3.Connection:
    resolved_cfg = cfg or _get_sqlite_tuning_config()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    _apply_connection_sqlite_pragmas(conn, resolved_cfg)
    return conn


def _row_value_keyset_enabled() -> bool:
    return _ROW_VALUE_KEYSET_SUPPORTED is not False


def _mark_row_value_keyset_supported(supported: bool) -> None:
    global _ROW_VALUE_KEYSET_SUPPORTED
    if supported:
        if _ROW_VALUE_KEYSET_SUPPORTED is None:
            _ROW_VALUE_KEYSET_SUPPORTED = True
        return
    _ROW_VALUE_KEYSET_SUPPORTED = False


def _should_fallback_to_non_row_value(exc: sqlite3.OperationalError) -> bool:
    message = str(exc).strip().lower()
    return any(marker in message for marker in ROW_VALUE_FALLBACK_MARKERS)


def init_db() -> None:
    cfg = _get_sqlite_tuning_config()
    with _connect(cfg) as conn:
        _apply_persistent_sqlite_pragmas(conn, cfg)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trace_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                candidate_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                mandatory_skills_json TEXT NOT NULL,
                preferred_skills_json TEXT NOT NULL,
                structured_requirements_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                archived_at TEXT,
                closed_at TEXT,
                closed_by_user_id INTEGER,
                closure_review_id INTEGER,
                created_by_user_id INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id TEXT NOT NULL UNIQUE,
                source_type TEXT NOT NULL,
                extracted_text TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                deleted_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS matches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                screening_result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS screening_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                error TEXT,
                trace_id TEXT,
                result_json TEXT,
                idempotency_key TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                archived_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS screening_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                public_id TEXT,
                screening_id INTEGER NOT NULL UNIQUE,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                ai_action TEXT NOT NULL,
                ai_score REAL,
                fairness_flags_json TEXT NOT NULL,
                escalation_category TEXT NOT NULL DEFAULT 'BORDERLINE',
                escalation_reason_code TEXT NOT NULL DEFAULT 'MANUAL_REVIEW_BAND',
                escalation_decision_path_json TEXT NOT NULL DEFAULT '[]',
                original_decision_json TEXT NOT NULL DEFAULT '{}',
                escalation_sla_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL,
                reviewer_action TEXT,
                reviewer_notes TEXT,
                reviewer_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                resolved_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_assignments (
                review_id INTEGER PRIMARY KEY,
                assignee_user_id INTEGER NOT NULL,
                assigned_by_user_id INTEGER NOT NULL,
                assignment_note TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_assignment_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                actor_user_id INTEGER NOT NULL,
                previous_assignee_user_id INTEGER,
                assignee_user_id INTEGER,
                note TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS final_decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL UNIQUE,
                screening_id INTEGER NOT NULL,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                final_action TEXT NOT NULL,
                final_reason TEXT NOT NULL,
                final_summary TEXT NOT NULL,
                provenance_json TEXT NOT NULL,
                decided_by_user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ranking_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                limit_value INTEGER NOT NULL,
                algorithm_version TEXT NOT NULL,
                config_fingerprint TEXT NOT NULL,
                watermark TEXT NOT NULL,
                input_hash TEXT NOT NULL,
                candidate_count INTEGER NOT NULL,
                result_json TEXT NOT NULL,
                created_by_user_id INTEGER,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                failed_login_attempts INTEGER NOT NULL DEFAULT 0,
                last_failed_login_at TEXT,
                locked_until TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                password_updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                access_token_hash TEXT NOT NULL UNIQUE,
                refresh_token_hash TEXT NOT NULL UNIQUE,
                access_expires_at TEXT NOT NULL,
                refresh_expires_at TEXT NOT NULL,
                ip_address TEXT,
                user_agent TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                revoked_at TEXT,
                replaced_by_session_id TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id TEXT NOT NULL,
                job_id INTEGER NOT NULL,
                mode TEXT NOT NULL,
                status TEXT NOT NULL,
                source_run_id INTEGER,
                decision_package_id TEXT,
                decision_reason TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS recommendation_packages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                package_id TEXT NOT NULL UNIQUE,
                review_id INTEGER NOT NULL,
                screening_id INTEGER NOT NULL,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                sse_version TEXT NOT NULL,
                package_json TEXT NOT NULL,
                verification_status TEXT NOT NULL,
                verification_errors_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_approvals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL,
                level INTEGER NOT NULL,
                admin_user_id INTEGER NOT NULL,
                notes TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(review_id, level),
                UNIQUE(review_id, admin_user_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_overrides (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL,
                override_type TEXT NOT NULL,
                override_notes TEXT NOT NULL,
                evidence_refs_json TEXT NOT NULL,
                actor_user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bias_incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL,
                decision_package_id TEXT NOT NULL,
                alleged_category TEXT NOT NULL,
                reporter_user_id INTEGER NOT NULL,
                notes TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS false_negative_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL,
                screening_id INTEGER NOT NULL,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                ai_action TEXT NOT NULL,
                outcome_action TEXT NOT NULL,
                requirement_skill TEXT NOT NULL,
                candidate_skill TEXT NOT NULL,
                transfer_group TEXT NOT NULL,
                target_scope TEXT NOT NULL,
                recommended_credit REAL NOT NULL,
                evidence_note TEXT NOT NULL,
                actor_user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_requirement_labels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL,
                requirement_skill TEXT NOT NULL,
                label TEXT NOT NULL,
                note TEXT NOT NULL,
                actor_user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(review_id, requirement_skill)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS appeals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                application_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                job_id INTEGER NOT NULL,
                addendum_type TEXT NOT NULL,
                addendum TEXT NOT NULL,
                window_expires_at TEXT NOT NULL,
                status TEXT NOT NULL,
                rerun_package_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_events_chain (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                payload_digest TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                hash TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_anchors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                anchor_date TEXT NOT NULL UNIQUE,
                merkle_root TEXT NOT NULL,
                anchor_reference TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS retention_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                policy_key TEXT NOT NULL,
                artifact_class TEXT NOT NULL,
                action TEXT NOT NULL,
                trigger TEXT NOT NULL,
                status TEXT NOT NULL,
                affected_count INTEGER NOT NULL,
                cutoff_at TEXT,
                details_json TEXT NOT NULL,
                audit_event_id TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS policy_guardrail_state (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope_key TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                policy_hash TEXT NOT NULL,
                policy_source TEXT NOT NULL,
                window_started_at TEXT NOT NULL,
                window_ended_at TEXT NOT NULL,
                sample_size INTEGER NOT NULL,
                acceptance_rate REAL NOT NULL,
                rejection_rate REAL NOT NULL,
                escalation_rate REAL NOT NULL,
                median_score REAL NOT NULL,
                fairness_flag_rate REAL NOT NULL,
                triggered_rules_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS policy_guardrail_incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope_key TEXT NOT NULL,
                status TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                policy_hash TEXT NOT NULL,
                triggered_rules_json TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                resolution_note TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                resolved_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS job_closure_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                closure_review_id INTEGER NOT NULL,
                closed_by_user_id INTEGER NOT NULL,
                trigger_type TEXT NOT NULL,
                notification_result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS resume_pool (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id TEXT NOT NULL UNIQUE,
                resume_text TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                returned_at TEXT,
                consumed_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS auto_match_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id TEXT NOT NULL,
                resume_pool_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                suggestion_count INTEGER NOT NULL DEFAULT 0,
                accepted_count INTEGER NOT NULL DEFAULT 0,
                rejected_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                decided_at TEXT,
                decision_by_user_id INTEGER,
                error TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS auto_match_suggestions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                job_id INTEGER NOT NULL,
                score REAL NOT NULL,
                reason TEXT NOT NULL,
                suggested_action TEXT NOT NULL,
                decision_reason_codes_json TEXT NOT NULL DEFAULT '[]',
                uplift_reason_codes_json TEXT NOT NULL DEFAULT '[]',
                decision_path_json TEXT NOT NULL DEFAULT '[]',
                role_family TEXT NOT NULL DEFAULT '',
                candidate_decision TEXT,
                candidate_decided_at TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candidate_generation_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                status TEXT NOT NULL,
                role_target TEXT NOT NULL,
                seniority TEXT NOT NULL,
                experience_years REAL,
                skills_json TEXT NOT NULL,
                location TEXT NOT NULL,
                requested_count INTEGER NOT NULL,
                created_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                duplicate_retry_count INTEGER NOT NULL DEFAULT 0,
                candidate_id_prefix TEXT,
                created_candidate_ids_json TEXT NOT NULL DEFAULT '[]',
                error TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS job_generation_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                status TEXT NOT NULL,
                title_prefix TEXT,
                requested_count INTEGER NOT NULL,
                created_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                duplicate_retry_count INTEGER NOT NULL DEFAULT 0,
                created_job_ids_json TEXT NOT NULL DEFAULT '[]',
                error TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ui_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at TEXT NOT NULL,
                session_id_hash TEXT NOT NULL,
                user_role TEXT NOT NULL,
                user_id_hash TEXT NOT NULL,
                route TEXT NOT NULL,
                surface TEXT NOT NULL,
                event_name TEXT NOT NULL,
                entity_type TEXT,
                entity_id_hash TEXT NOT NULL,
                flow_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                device_class TEXT NOT NULL,
                viewport_w INTEGER,
                viewport_h INTEGER,
                metadata_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS screening_timeline_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                screening_id INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                phase TEXT NOT NULL,
                event_type TEXT NOT NULL,
                agent_id TEXT,
                target_agent TEXT,
                visibility TEXT NOT NULL DEFAULT 'STRUCTURED',
                payload_json TEXT NOT NULL,
                raw_ciphertext TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(screening_id, seq)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ux_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                route TEXT NOT NULL,
                rating TEXT NOT NULL,
                comment TEXT NOT NULL DEFAULT '',
                user_role TEXT NOT NULL DEFAULT 'ANONYMOUS',
                user_id INTEGER,
                ui_variant TEXT NOT NULL DEFAULT 'control',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ui_backlog_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                problem_statement TEXT NOT NULL DEFAULT '',
                root_cause TEXT NOT NULL DEFAULT '',
                proposed_change TEXT NOT NULL DEFAULT '',
                success_metric TEXT NOT NULL DEFAULT '',
                test_selector TEXT NOT NULL DEFAULT '',
                evidence TEXT NOT NULL DEFAULT '',
                impact TEXT NOT NULL DEFAULT 'med',
                frequency TEXT NOT NULL DEFAULT 'med',
                effort TEXT NOT NULL DEFAULT 'med',
                risk TEXT NOT NULL DEFAULT 'low',
                confidence TEXT NOT NULL DEFAULT 'med',
                priority_score INTEGER NOT NULL DEFAULT 0,
                manual_priority_override INTEGER,
                status TEXT NOT NULL DEFAULT 'open',
                created_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        _ensure_column(
            conn,
            "screening_timeline_events",
            "reason_codes_json",
            "TEXT NOT NULL DEFAULT '[]'",
        )
        _ensure_column(
            conn,
            "screening_timeline_events",
            "provenance_json",
            "TEXT NOT NULL DEFAULT '{}'",
        )
        _ensure_column(conn, "screening_jobs", "idempotency_key", "TEXT")
        _ensure_column(conn, "screening_jobs", "stage", "TEXT")
        _ensure_column(conn, "screening_jobs", "archived_at", "TEXT")
        _ensure_column(conn, "screening_jobs", "workflow_id", "TEXT")
        _ensure_column(conn, "screening_jobs", "public_workflow_id", "TEXT")
        _ensure_column(conn, "screening_jobs", "workflow_state", "TEXT")
        _ensure_column(conn, "jobs", "public_id", "TEXT")
        _ensure_column(conn, "ranking_snapshots", "config_fingerprint", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "ranking_snapshots", "watermark", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "jobs", "archived_at", "TEXT")
        _ensure_column(conn, "jobs", "closed_at", "TEXT")
        _ensure_column(conn, "jobs", "closed_by_user_id", "INTEGER")
        _ensure_column(conn, "jobs", "closure_review_id", "INTEGER")
        _ensure_column(conn, "jobs", "created_by_user_id", "INTEGER")
        _ensure_column(conn, "candidates", "owner_user_id", "INTEGER")
        _ensure_column(conn, "candidates", "updated_at", "TEXT")
        _ensure_column(conn, "candidates", "deleted_at", "TEXT")
        _ensure_column(conn, "screening_jobs", "public_id", "TEXT")
        _ensure_column(conn, "screening_reviews", "public_id", "TEXT")
        _ensure_column(
            conn,
            "screening_reviews",
            "escalation_category",
            "TEXT NOT NULL DEFAULT 'BORDERLINE'",
        )
        _ensure_column(
            conn,
            "screening_reviews",
            "escalation_reason_code",
            "TEXT NOT NULL DEFAULT 'MANUAL_REVIEW_BAND'",
        )
        _ensure_column(
            conn,
            "screening_reviews",
            "escalation_decision_path_json",
            "TEXT NOT NULL DEFAULT '[]'",
        )
        _ensure_column(
            conn,
            "screening_reviews",
            "original_decision_json",
            "TEXT NOT NULL DEFAULT '{}'",
        )
        _ensure_column(
            conn,
            "screening_reviews",
            "escalation_sla_json",
            "TEXT NOT NULL DEFAULT '{}'",
        )
        _ensure_column(conn, "candidate_generation_jobs", "public_id", "TEXT")
        _ensure_column(conn, "job_generation_jobs", "public_id", "TEXT")
        _ensure_column(conn, "auto_match_suggestions", "candidate_decision", "TEXT")
        _ensure_column(conn, "auto_match_suggestions", "candidate_decided_at", "TEXT")
        _ensure_column(
            conn,
            "auto_match_suggestions",
            "decision_reason_codes_json",
            "TEXT NOT NULL DEFAULT '[]'",
        )
        _ensure_column(
            conn,
            "auto_match_suggestions",
            "uplift_reason_codes_json",
            "TEXT NOT NULL DEFAULT '[]'",
        )
        _ensure_column(
            conn,
            "auto_match_suggestions",
            "decision_path_json",
            "TEXT NOT NULL DEFAULT '[]'",
        )
        _ensure_column(conn, "auto_match_suggestions", "role_family", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "applications", "decision_package_id", "TEXT")
        _migrate_legacy_review_metadata_columns(conn)
        _backfill_public_ids(conn, table="jobs", prefix="job")
        _backfill_public_ids(conn, table="screening_jobs", prefix="scr")
        _backfill_screening_workflow_fields(conn)
        _backfill_public_ids(conn, table="screening_reviews", prefix="rev")
        _backfill_review_operating_metadata(conn)
        _backfill_public_ids(conn, table="candidate_generation_jobs", prefix="cgen")
        _backfill_public_ids(conn, table="job_generation_jobs", prefix="jgen")
        _backfill_candidate_owner_links(conn)
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_screening_jobs_idempotency_key
            ON screening_jobs(candidate_id, job_id, idempotency_key)
            WHERE idempotency_key IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_public_id
            ON jobs(public_id)
            WHERE public_id IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_candidates_owner_user_id
            ON candidates(owner_user_id)
            WHERE owner_user_id IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_screening_jobs_public_id
            ON screening_jobs(public_id)
            WHERE public_id IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_screening_jobs_workflow_id
            ON screening_jobs(workflow_id)
            WHERE workflow_id IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_screening_jobs_public_workflow_id
            ON screening_jobs(public_workflow_id)
            WHERE public_workflow_id IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_screening_reviews_public_id
            ON screening_reviews(public_id)
            WHERE public_id IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_candidate_generation_jobs_public_id
            ON candidate_generation_jobs(public_id)
            WHERE public_id IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_job_generation_jobs_public_id
            ON job_generation_jobs(public_id)
            WHERE public_id IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_status_created_at
            ON screening_reviews(status, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_job_status_created_at
            ON screening_reviews(job_id, status, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_candidate_status_created_at
            ON screening_reviews(candidate_id, status, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_created_at_id
            ON screening_reviews(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_status_created_at_id
            ON screening_reviews(status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_job_status_created_at_id
            ON screening_reviews(job_id, status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_candidate_status_created_at_id
            ON screening_reviews(candidate_id, status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_job_created_at_id
            ON screening_reviews(job_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_candidate_created_at_id
            ON screening_reviews(candidate_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_review_assignments_assignee_updated_at
            ON review_assignments(assignee_user_id, updated_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_review_assignment_events_review_created_at_id
            ON review_assignment_events(review_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_review_requirement_labels_review_id
            ON review_requirement_labels(review_id, updated_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_final_decisions_job_created_at_id
            ON final_decisions(job_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_final_decisions_candidate_created_at_id
            ON final_decisions(candidate_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_jobs_created_at
            ON jobs(created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_jobs_archived_created_at_id
            ON jobs(archived_at, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_candidates_created_at
            ON candidates(created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_candidates_deleted_created_at
            ON candidates(deleted_at, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_matches_created_at
            ON matches(created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_matches_created_at_id
            ON matches(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_jobs_created_at
            ON screening_jobs(created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_jobs_created_at_id
            ON screening_jobs(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_jobs_job_status_created_at_id
            ON screening_jobs(job_id, status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_jobs_archived_created_at_id
            ON screening_jobs(archived_at, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ranking_snapshots_job_created_at_id
            ON ranking_snapshots(job_id, created_at DESC, id DESC)
            """
        )
        # Recreate to ensure the index definition includes config_fingerprint.
        conn.execute("DROP INDEX IF EXISTS idx_ranking_snapshots_job_limit_hash_version")
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_ranking_snapshots_job_limit_hash_version
            ON ranking_snapshots(job_id, limit_value, input_hash, algorithm_version, config_fingerprint)
            """
        )
        # Recreate to ensure the index definition includes config_fingerprint.
        conn.execute("DROP INDEX IF EXISTS idx_ranking_snapshots_job_limit_watermark_version")
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ranking_snapshots_job_limit_watermark_version
            ON ranking_snapshots(
                job_id,
                limit_value,
                algorithm_version,
                config_fingerprint,
                watermark,
                created_at DESC,
                id DESC
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_users_role_active
            ON users(role, is_active)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_sessions_user_revoked
            ON sessions(user_id, revoked_at)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_sessions_access_exp
            ON sessions(access_expires_at)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_sessions_refresh_exp
            ON sessions(refresh_expires_at)
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_applications_candidate_job
            ON applications(candidate_id, job_id)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_applications_candidate_created_at_id
            ON applications(candidate_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_applications_candidate_status_created_at_id
            ON applications(candidate_id, status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_applications_candidate_mode_created_at_id
            ON applications(candidate_id, mode, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_applications_candidate_job_created_at_id
            ON applications(candidate_id, job_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_applications_job_status_created_at_id
            ON applications(job_id, status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_applications_source_run
            ON applications(source_run_id)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_recommendation_packages_review_created_at
            ON recommendation_packages(review_id, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_review_approvals_review_level
            ON review_approvals(review_id, level)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_review_overrides_review_created_at
            ON review_overrides(review_id, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_bias_incidents_review_status
            ON bias_incidents(review_id, status, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_false_negative_feedback_created_at
            ON false_negative_feedback(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_false_negative_feedback_scope_group_created
            ON false_negative_feedback(target_scope, transfer_group, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_false_negative_feedback_review_created
            ON false_negative_feedback(review_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_appeals_application_created_at
            ON appeals(application_id, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_audit_events_chain_created_at
            ON audit_events_chain(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_retention_runs_created_at
            ON retention_runs(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_retention_runs_policy_created_at
            ON retention_runs(policy_key, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_policy_guardrail_state_scope_updated
            ON policy_guardrail_state(scope_key, updated_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_policy_guardrail_incidents_scope_status_created
            ON policy_guardrail_incidents(scope_key, status, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_job_closure_events_job_created_at
            ON job_closure_events(job_id, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_auto_match_runs_candidate_created_at_id
            ON auto_match_runs(candidate_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_auto_match_suggestions_run_score_id
            ON auto_match_suggestions(run_id, score DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_auto_match_suggestions_run_job
            ON auto_match_suggestions(run_id, job_id)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_candidate_generation_jobs_status_created_at_id
            ON candidate_generation_jobs(status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_candidate_generation_jobs_created_at_id
            ON candidate_generation_jobs(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_job_generation_jobs_status_created_at_id
            ON job_generation_jobs(status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_job_generation_jobs_created_at_id
            ON job_generation_jobs(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ui_events_occurred_at_id
            ON ui_events(occurred_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ui_events_route_event_occurred
            ON ui_events(route, event_name, occurred_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ui_events_flow_event_occurred
            ON ui_events(flow_id, event_name, occurred_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ui_events_role_occurred
            ON ui_events(user_role, occurred_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_timeline_events_screening_seq
            ON screening_timeline_events(screening_id, seq ASC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_timeline_events_screening_created_id
            ON screening_timeline_events(screening_id, created_at DESC, id DESC)
            """
        )
        conn.commit()
    from services.orchestrator import retention as retention_helpers

    retention_helpers.apply_configured_retention_policies()


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    safe_table = _validate_table_name(table)
    cursor = conn.execute(f"PRAGMA table_info({safe_table})")
    return any(row[1] == column for row in cursor.fetchall())


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, col_def: str) -> None:
    if _column_exists(conn, table, column):
        return
    safe_table = _validate_table_name(table)
    safe_column = _validate_sql_identifier(column)
    # Table and column names are validated before interpolation.
    conn.execute(f"ALTER TABLE {safe_table} ADD COLUMN {safe_column} {col_def}")  # nosec B608


def _backfill_public_ids(conn: sqlite3.Connection, *, table: str, prefix: str) -> None:
    safe_table = _validate_table_name(table)
    # Table name is constrained by the local allowlist before interpolation.
    rows = conn.execute(
        f"SELECT id FROM {safe_table} WHERE public_id IS NULL OR TRIM(public_id) = ''"  # nosec B608
    ).fetchall()
    for row in rows:
        while True:
            candidate_public_id = build_public_id(prefix)
            # Table name is constrained by the local allowlist before interpolation.
            existing = conn.execute(
                f"SELECT 1 FROM {safe_table} WHERE public_id = ?",  # nosec B608
                (candidate_public_id,),
            ).fetchone()
            if existing:
                continue
            # Table name is constrained by the local allowlist before interpolation.
            conn.execute(
                f"UPDATE {safe_table} SET public_id = ? WHERE id = ?",  # nosec B608
                (candidate_public_id, int(row["id"])),
            )
            break


def _backfill_screening_workflow_fields(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        """
        SELECT
            s.id,
            s.public_id,
            s.workflow_id,
            s.public_workflow_id,
            s.workflow_state,
            s.status,
            s.result_json,
            r.status AS review_status
        FROM screening_jobs AS s
        LEFT JOIN screening_reviews AS r
            ON r.screening_id = s.id
        WHERE s.workflow_id IS NULL
           OR TRIM(COALESCE(s.workflow_id, '')) = ''
           OR s.public_workflow_id IS NULL
           OR TRIM(COALESCE(s.public_workflow_id, '')) = ''
           OR s.workflow_state IS NULL
           OR TRIM(COALESCE(s.workflow_state, '')) = ''
        """
    ).fetchall()
    for row in rows:
        screening_result = _screening_result_from_value(_json_object(row["result_json"]))
        workflow_state = map_screening_workflow_state(
            row["status"],
            screening_result=screening_result,
            review_status=row["review_status"],
            stored_state=row["workflow_state"],
        )
        conn.execute(
            """
            UPDATE screening_jobs
            SET workflow_id = COALESCE(NULLIF(TRIM(workflow_id), ''), ?),
                public_workflow_id = COALESCE(NULLIF(TRIM(public_workflow_id), ''), public_id, ?),
                workflow_state = ?
            WHERE id = ?
            """,
            (
                build_workflow_id(),
                str(row["public_id"] or "").strip() or build_public_id("scr"),
                workflow_state,
                int(row["id"]),
            ),
        )


def _backfill_review_operating_metadata(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        """
        SELECT
            r.id,
            r.created_at,
            r.resolved_at,
            r.status,
            r.escalation_category,
            r.escalation_reason_code,
            r.escalation_decision_path_json,
            r.original_decision_json,
            r.escalation_sla_json,
            s.result_json
        FROM screening_reviews AS r
        LEFT JOIN screening_jobs AS s
            ON s.id = r.screening_id
        """
    ).fetchall()
    for row in rows:
        screening_payload = _screening_result_from_value(_json_object(row["result_json"]))
        derived_metadata = _review_operating_metadata(
            screening_result=screening_payload,
            created_at=str(row["created_at"] or ""),
            review_status=str(row["status"] or "OPEN"),
            resolved_at=str(row["resolved_at"] or "") or None,
        )
        current_path = _json_array(row["escalation_decision_path_json"])
        current_original = _json_object(row["original_decision_json"])
        current_sla = _json_object(row["escalation_sla_json"])
        needs_update = (
            not str(row["escalation_category"] or "").strip()
            or not str(row["escalation_reason_code"] or "").strip()
            or not current_path
            or not current_original
            or not current_sla
        )
        effective_category = (
            derived_metadata["category"]
            if needs_update
            else (str(row["escalation_category"] or "").strip().upper() or derived_metadata["category"])
        )
        effective_reason_code = (
            derived_metadata["reason_code"]
            if needs_update
            else (str(row["escalation_reason_code"] or "").strip().upper() or derived_metadata["reason_code"])
        )
        if not needs_update:
            refreshed_sla = build_human_review_sla(
                effective_category,
                created_at=str(row["created_at"] or ""),
                resolved_at=str(row["resolved_at"] or "") or None,
                review_status=str(row["status"] or "OPEN"),
                base=current_sla,
            )
        else:
            refreshed_sla = derived_metadata["sla"]
        conn.execute(
            """
            UPDATE screening_reviews
            SET escalation_category = ?,
                escalation_reason_code = ?,
                escalation_decision_path_json = ?,
                original_decision_json = ?,
                escalation_sla_json = ?
            WHERE id = ?
            """,
            (
                effective_category,
                effective_reason_code,
                json.dumps(current_path or derived_metadata["decision_path"], ensure_ascii=True),
                json.dumps(current_original or derived_metadata["original_decision"], ensure_ascii=True),
                json.dumps(refreshed_sla, ensure_ascii=True),
                int(row["id"]),
            ),
        )


def _backfill_candidate_owner_links(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        """
        SELECT id, candidate_id
        FROM candidates
        WHERE owner_user_id IS NULL
          AND source_type = 'account'
        """
    ).fetchall()
    for row in rows:
        candidate_id = str(row["candidate_id"] or "").strip()
        if not candidate_id.startswith("cand_user_"):
            continue
        raw_user_id = candidate_id[len("cand_user_") :].strip()
        try:
            user_id = int(raw_user_id)
        except ValueError:
            continue
        if user_id < 1:
            continue
        user_exists = conn.execute(
            "SELECT 1 FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not user_exists:
            continue
        conflict = conn.execute(
            "SELECT candidate_id FROM candidates WHERE owner_user_id = ? AND id != ?",
            (user_id, int(row["id"])),
        ).fetchone()
        if conflict:
            continue
        conn.execute(
            "UPDATE candidates SET owner_user_id = ? WHERE id = ?",
            (user_id, int(row["id"])),
        )


def _rebuild_table_without_columns(
    conn: sqlite3.Connection,
    *,
    table: str,
    create_sql: str,
    copy_columns: tuple[str, ...],
    drop_columns: tuple[str, ...],
) -> None:
    safe_table = _validate_table_name(table)
    if not any(_column_exists(conn, safe_table, column) for column in drop_columns):
        return

    temp_table = f"{safe_table}__legacy_cleanup"
    safe_temp_table = _validate_sql_identifier(temp_table)
    temp_create_sql = create_sql.replace(
        f"CREATE TABLE IF NOT EXISTS {safe_table}",
        f"CREATE TABLE {safe_temp_table}",
        1,
    )
    if temp_create_sql == create_sql:
        raise RuntimeError(f"Unable to derive cleanup SQL for {safe_table}")

    # H5: Wrap DROP + RENAME in explicit transaction for atomicity
    try:
        conn.execute("BEGIN IMMEDIATE")
        # Temporary table name is derived from a validated base identifier.
        conn.execute(f"DROP TABLE IF EXISTS {safe_temp_table}")  # nosec B608
        conn.execute(temp_create_sql)
        projection = _validated_projection(copy_columns)
        # Both table names and projection columns are identifier-validated.
        conn.execute(
            f"INSERT INTO {safe_temp_table} ({projection}) SELECT {projection} FROM {safe_table}"  # nosec B608
        )
        # Table names are identifier-validated before interpolation.
        conn.execute(f"DROP TABLE {safe_table}")  # nosec B608
        conn.execute(f"ALTER TABLE {safe_temp_table} RENAME TO {safe_table}")  # nosec B608
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _migrate_legacy_review_metadata_columns(conn: sqlite3.Connection) -> None:
    # These columns no longer participate in the active verifier-backed flow.
    # Rebuilding the tables once at startup keeps the on-disk schema aligned with
    # the live API contract instead of dragging dead metadata forward forever.
    _rebuild_table_without_columns(
        conn,
        table="screening_reviews",
        create_sql="""
            CREATE TABLE IF NOT EXISTS screening_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                public_id TEXT,
                screening_id INTEGER NOT NULL UNIQUE,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                ai_action TEXT NOT NULL,
                ai_score REAL,
                fairness_flags_json TEXT NOT NULL,
                escalation_category TEXT NOT NULL DEFAULT 'BORDERLINE',
                escalation_reason_code TEXT NOT NULL DEFAULT 'MANUAL_REVIEW_BAND',
                escalation_decision_path_json TEXT NOT NULL DEFAULT '[]',
                original_decision_json TEXT NOT NULL DEFAULT '{}',
                escalation_sla_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL,
                reviewer_action TEXT,
                reviewer_notes TEXT,
                reviewer_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                resolved_at TEXT
            )
        """,
        copy_columns=(
            "id",
            "public_id",
            "screening_id",
            "job_id",
            "candidate_id",
            "ai_action",
            "ai_score",
            "fairness_flags_json",
            "escalation_category",
            "escalation_reason_code",
            "escalation_decision_path_json",
            "original_decision_json",
            "escalation_sla_json",
            "status",
            "reviewer_action",
            "reviewer_notes",
            "reviewer_id",
            "created_at",
            "updated_at",
            "resolved_at",
        ),
        drop_columns=("constitution_version", "constitution_hash"),
    )
    _rebuild_table_without_columns(
        conn,
        table="recommendation_packages",
        create_sql="""
            CREATE TABLE IF NOT EXISTS recommendation_packages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                package_id TEXT NOT NULL UNIQUE,
                review_id INTEGER NOT NULL,
                screening_id INTEGER NOT NULL,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                sse_version TEXT NOT NULL,
                package_json TEXT NOT NULL,
                verification_status TEXT NOT NULL,
                verification_errors_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """,
        copy_columns=(
            "id",
            "package_id",
            "review_id",
            "screening_id",
            "job_id",
            "candidate_id",
            "sse_version",
            "package_json",
            "verification_status",
            "verification_errors_json",
            "created_at",
        ),
        drop_columns=(
            "constitution_version",
            "constitution_hash",
            "key_id",
            "digest",
            "signature",
            "envelope_json",
        ),
    )
    _rebuild_table_without_columns(
        conn,
        table="review_approvals",
        create_sql="""
            CREATE TABLE IF NOT EXISTS review_approvals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL,
                level INTEGER NOT NULL,
                admin_user_id INTEGER NOT NULL,
                notes TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(review_id, level),
                UNIQUE(review_id, admin_user_id)
            )
        """,
        copy_columns=("id", "review_id", "level", "admin_user_id", "notes", "created_at"),
        drop_columns=("constitution_version", "constitution_hash"),
    )
    _rebuild_table_without_columns(
        conn,
        table="job_closure_events",
        create_sql="""
            CREATE TABLE IF NOT EXISTS job_closure_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                closure_review_id INTEGER NOT NULL,
                closed_by_user_id INTEGER NOT NULL,
                trigger_type TEXT NOT NULL,
                notification_result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """,
        copy_columns=(
            "id",
            "job_id",
            "closure_review_id",
            "closed_by_user_id",
            "trigger_type",
            "notification_result_json",
            "created_at",
        ),
        drop_columns=("constitution_version", "constitution_hash"),
    )


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_supported_role(role: str) -> bool:
    return role in USER_ROLES


def create_user(
    email: str,
    role: str,
    password_hash: str,
    password_salt: str,
) -> Dict[str, Any]:
    if not _is_supported_role(role):
        raise ValueError(f"Unsupported user role: {role}")
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO users (
                email,
                role,
                password_hash,
                password_salt,
                created_at,
                updated_at,
                password_updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (email, role, password_hash, password_salt, now, now, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM users WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create user record.")
    return _row_to_user(row)


def get_user_by_email(email: str, include_sensitive: bool = False) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email = ?",
            (email,),
        ).fetchone()
    return _row_to_user(row, include_sensitive=include_sensitive) if row else None


def get_user_by_id(user_id: int, include_sensitive: bool = False) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return _row_to_user(row, include_sensitive=include_sensitive) if row else None


def list_users_by_role(role: str, *, active_only: bool = True) -> list[Dict[str, Any]]:
    query = "SELECT * FROM users WHERE role = ?"
    params: list[Any] = [role]
    if active_only:
        query += " AND is_active = 1"
    query += " ORDER BY email ASC, id ASC"
    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_user(row) for row in rows]


def update_user_login_failure_state(
    user_id: int,
    failed_login_attempts: int,
    *,
    locked_until: str | None,
) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE users
            SET failed_login_attempts = ?,
                last_failed_login_at = ?,
                locked_until = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (failed_login_attempts, now, locked_until, now, user_id),
        )
        conn.commit()
        return cursor.rowcount > 0


def reset_user_login_failures(user_id: int) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE users
            SET failed_login_attempts = 0,
                last_failed_login_at = NULL,
                locked_until = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (now, user_id),
        )
        conn.commit()
        return cursor.rowcount > 0


def create_session(
    session_id: str,
    user_id: int,
    access_token_hash: str,
    refresh_token_hash: str,
    access_expires_at: str,
    refresh_expires_at: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO sessions (
                id,
                user_id,
                access_token_hash,
                refresh_token_hash,
                access_expires_at,
                refresh_expires_at,
                ip_address,
                user_agent,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                user_id,
                access_token_hash,
                refresh_token_hash,
                access_expires_at,
                refresh_expires_at,
                ip_address,
                user_agent,
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create session record.")
    return _row_to_session(row)


def get_session_by_access_token_hash(access_token_hash: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE access_token_hash = ?",
            (access_token_hash,),
        ).fetchone()
    return _row_to_session(row) if row else None


def get_session_by_refresh_token_hash(refresh_token_hash: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE refresh_token_hash = ?",
            (refresh_token_hash,),
        ).fetchone()
    return _row_to_session(row) if row else None


def get_session_by_id(session_id: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return _row_to_session(row) if row else None


def list_sessions_by_user(user_id: int, include_revoked: bool = False) -> list[Dict[str, Any]]:
    query = "SELECT * FROM sessions WHERE user_id = ?"
    params: list[Any] = [user_id]
    if not include_revoked:
        query += " AND revoked_at IS NULL"
    query += " ORDER BY created_at DESC"
    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_session(row) for row in rows]


def touch_session(session_id: str) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE id = ?",
            (now, session_id),
        )
        conn.commit()
        return cursor.rowcount > 0


def revoke_session(session_id: str, replaced_by_session_id: str | None = None) -> bool:
    revoked_at = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE sessions
            SET revoked_at = COALESCE(revoked_at, ?),
                replaced_by_session_id = COALESCE(?, replaced_by_session_id),
                updated_at = ?
            WHERE id = ?
            """,
            (revoked_at, replaced_by_session_id, revoked_at, session_id),
        )
        conn.commit()
        return cursor.rowcount > 0


def revoke_sessions_for_user(user_id: int) -> int:
    revoked_at = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE sessions
            SET revoked_at = COALESCE(revoked_at, ?),
                updated_at = ?
            WHERE user_id = ? AND revoked_at IS NULL
            """,
            (revoked_at, revoked_at, user_id),
        )
        conn.commit()
        return int(cursor.rowcount)


def revoke_other_sessions_for_user(user_id: int, exclude_session_id: str) -> int:
    revoked_at = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE sessions
            SET revoked_at = COALESCE(revoked_at, ?),
                updated_at = ?
            WHERE user_id = ?
              AND revoked_at IS NULL
              AND id <> ?
            """,
            (revoked_at, revoked_at, user_id, exclude_session_id),
        )
        conn.commit()
        return int(cursor.rowcount)


def update_user_password(user_id: int, password_hash: str, password_salt: str) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE users
            SET password_hash = ?,
                password_salt = ?,
                password_updated_at = ?,
                updated_at = ?,
                failed_login_attempts = 0,
                last_failed_login_at = NULL,
                locked_until = NULL
            WHERE id = ?
            """,
            (password_hash, password_salt, now, now, user_id),
        )
        conn.commit()
        return cursor.rowcount > 0


def delete_expired_sessions(now: str | None = None) -> int:
    reference_time = now or _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            DELETE FROM sessions
            WHERE refresh_expires_at <= ?
               OR (revoked_at IS NOT NULL AND updated_at <= ?)
            """,
            (reference_time, reference_time),
        )
        conn.commit()
        return int(cursor.rowcount)


def log_audit(trace_id: str, job_id: str, candidate_id: str, payload: Dict[str, Any]) -> None:
    created_at = _utc_now_iso()
    payload_json = json.dumps(payload, ensure_ascii=True)
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (trace_id, job_id, candidate_id, payload, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (trace_id, job_id, candidate_id, payload_json, created_at),
        )
        conn.commit()


def purge_expired_audit_logs(
    retention_days: int | None = None,
    *,
    reference_time: str | None = None,
    trigger: str = "retention_policy",
    policy_key: str = "audit_logs.default",
) -> int:
    resolved_retention_days = retention_days if retention_days is not None else _audit_log_retention_days()
    reference_dt = (
        datetime.fromisoformat(reference_time)
        if reference_time
        else datetime.now(timezone.utc)
    )
    cutoff = (reference_dt - timedelta(days=resolved_retention_days)).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            "DELETE FROM audit_logs WHERE created_at < ?",
            (cutoff,),
        )
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_POLICY_APPLIED",
                policy_key=policy_key,
                artifact_class="audit_logs",
                action="purge",
                trigger=trigger,
                affected_count=int(cursor.rowcount),
                cutoff_at=cutoff,
                details={
                    "retention_days": int(resolved_retention_days),
                },
            )
        conn.commit()
        return int(cursor.rowcount)


def scrub_expired_restricted_timeline_events(
    retention_days: int,
    *,
    reference_time: str | None = None,
    trigger: str = "retention_policy",
    policy_key: str = "screening_timeline_restricted.default",
) -> int:
    resolved_retention_days = int(retention_days)
    if resolved_retention_days <= 0:
        raise RuntimeError("restricted timeline retention_days must be >= 1")
    reference_dt = (
        datetime.fromisoformat(reference_time)
        if reference_time
        else datetime.now(timezone.utc)
    )
    cutoff = (reference_dt - timedelta(days=resolved_retention_days)).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE screening_timeline_events
            SET raw_ciphertext = NULL
            WHERE visibility = 'RESTRICTED'
              AND raw_ciphertext IS NOT NULL
              AND created_at < ?
            """,
            (cutoff,),
        )
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_POLICY_APPLIED",
                policy_key=policy_key,
                artifact_class="screening_timeline_restricted",
                action="scrub",
                trigger=trigger,
                affected_count=int(cursor.rowcount),
                cutoff_at=cutoff,
                details={
                    "retention_days": resolved_retention_days,
                    "field": "raw_ciphertext",
                },
            )
        conn.commit()
        return int(cursor.rowcount)


def purge_archived_screening_jobs(
    retention_days: int,
    *,
    reference_time: str | None = None,
    trigger: str = "retention_policy",
    policy_key: str = "screenings.archived_ttl",
) -> int:
    resolved_retention_days = int(retention_days)
    if resolved_retention_days <= 0:
        raise RuntimeError("archived screening retention_days must be >= 1")
    reference_dt = (
        datetime.fromisoformat(reference_time)
        if reference_time
        else datetime.now(timezone.utc)
    )
    cutoff = (reference_dt - timedelta(days=resolved_retention_days)).isoformat()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id
            FROM screening_jobs
            WHERE archived_at IS NOT NULL
              AND archived_at < ?
              AND status NOT IN ('QUEUED', 'RUNNING')
            ORDER BY archived_at ASC, id ASC
            """,
            (cutoff,),
        ).fetchall()
    screening_ids = [int(row["id"]) for row in rows]
    return purge_screening_jobs_by_ids(
        screening_ids,
        trigger=trigger,
        policy_key=policy_key,
        details={
            "cutoff_at": cutoff,
            "retention_days": resolved_retention_days,
        },
    )


def purge_archived_jobs(
    retention_days: int,
    *,
    reference_time: str | None = None,
    trigger: str = "retention_policy",
    policy_key: str = "jobs.archived_ttl",
) -> int:
    resolved_retention_days = int(retention_days)
    if resolved_retention_days <= 0:
        raise RuntimeError("archived job retention_days must be >= 1")
    reference_dt = (
        datetime.fromisoformat(reference_time)
        if reference_time
        else datetime.now(timezone.utc)
    )
    cutoff = (reference_dt - timedelta(days=resolved_retention_days)).isoformat()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT j.id
            FROM jobs j
            WHERE j.archived_at IS NOT NULL
              AND j.archived_at < ?
              AND NOT EXISTS (
                  SELECT 1
                  FROM screening_jobs s
                  WHERE s.job_id = j.id
              )
            ORDER BY j.archived_at ASC, j.id ASC
            """,
            (cutoff,),
        ).fetchall()
        job_ids = [int(row["id"]) for row in rows]
        if not job_ids:
            return 0
        placeholders = ",".join("?" for _ in job_ids)
        cursor = conn.execute(
            f"DELETE FROM jobs WHERE id IN ({placeholders})",  # nosec
            tuple(job_ids),
        )
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_POLICY_APPLIED",
                policy_key=policy_key,
                artifact_class="jobs",
                action="purge",
                trigger=trigger,
                affected_count=int(cursor.rowcount),
                cutoff_at=cutoff,
                details={
                    "entity_type": "job",
                    "job_ids": job_ids,
                    "retention_days": resolved_retention_days,
                },
            )
        conn.commit()
        return int(cursor.rowcount)


def purge_deleted_candidates(
    retention_days: int,
    *,
    reference_time: str | None = None,
    trigger: str = "retention_policy",
    policy_key: str = "candidates.deleted_ttl",
) -> int:
    resolved_retention_days = int(retention_days)
    if resolved_retention_days <= 0:
        raise RuntimeError("deleted candidate retention_days must be >= 1")
    reference_dt = (
        datetime.fromisoformat(reference_time)
        if reference_time
        else datetime.now(timezone.utc)
    )
    cutoff = (reference_dt - timedelta(days=resolved_retention_days)).isoformat()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT c.candidate_id
            FROM candidates c
            WHERE c.deleted_at IS NOT NULL
              AND c.deleted_at < ?
              AND NOT EXISTS (
                  SELECT 1
                  FROM screening_jobs s
                  WHERE s.candidate_id = c.candidate_id
              )
            ORDER BY c.deleted_at ASC, c.id ASC
            """,
            (cutoff,),
        ).fetchall()
        candidate_ids = [str(row["candidate_id"]) for row in rows]
        if not candidate_ids:
            return 0
        placeholders = ",".join("?" for _ in candidate_ids)
        cursor = conn.execute(
            f"DELETE FROM candidates WHERE candidate_id IN ({placeholders})",  # nosec
            tuple(candidate_ids),
        )
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_POLICY_APPLIED",
                policy_key=policy_key,
                artifact_class="candidates",
                action="purge",
                trigger=trigger,
                affected_count=int(cursor.rowcount),
                cutoff_at=cutoff,
                details={
                    "entity_type": "candidate",
                    "candidate_ids": candidate_ids,
                    "retention_days": resolved_retention_days,
                },
            )
        conn.commit()
        return int(cursor.rowcount)


def create_ui_events(events: list[Dict[str, Any]]) -> int:
    if not events:
        return 0
    created_at = _utc_now_iso()
    rows: list[tuple[Any, ...]] = []
    for event in events:
        metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
        rows.append(
            (
                str(event.get("occurred_at") or created_at),
                str(event.get("session_id_hash") or ""),
                str(event.get("user_role") or "ANONYMOUS"),
                str(event.get("user_id_hash") or ""),
                str(event.get("route") or ""),
                str(event.get("surface") or ""),
                str(event.get("event_name") or ""),
                str(event.get("entity_type") or "") or None,
                str(event.get("entity_id_hash") or ""),
                str(event.get("flow_id") or ""),
                str(event.get("step_id") or ""),
                str(event.get("device_class") or ""),
                int(event["viewport_w"]) if event.get("viewport_w") is not None else None,
                int(event["viewport_h"]) if event.get("viewport_h") is not None else None,
                json.dumps(metadata, ensure_ascii=True, separators=(",", ":"), sort_keys=True),
                created_at,
            )
        )

    with _connect() as conn:
        conn.executemany(
            """
            INSERT INTO ui_events (
                occurred_at,
                session_id_hash,
                user_role,
                user_id_hash,
                route,
                surface,
                event_name,
                entity_type,
                entity_id_hash,
                flow_id,
                step_id,
                device_class,
                viewport_w,
                viewport_h,
                metadata_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()
    return len(rows)


def list_ui_events_window(
    *,
    start_at: str,
    end_at: str,
    route: str | None = None,
    flow_id: str | None = None,
    user_role: str | None = None,
    limit: int = 10000,
) -> list[Dict[str, Any]]:
    filters = ["occurred_at >= ?", "occurred_at < ?"]
    params: list[Any] = [start_at, end_at]

    if route:
        filters.append("route = ?")
        params.append(route)
    if flow_id:
        filters.append("flow_id = ?")
        params.append(flow_id)
    if user_role:
        filters.append("user_role = ?")
        params.append(user_role)

    safe_limit = max(1, min(int(limit), 50000))
    where_clause = _validated_ui_event_where_clause(filters)
    query = (
        "SELECT * FROM ui_events "
        f"WHERE {where_clause} "  # nosec B608
        "ORDER BY occurred_at ASC, id ASC "
        "LIMIT ?"
    )
    params.append(safe_limit)

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_ui_event(row) for row in rows]


def list_ui_event_totals_by_name(
    *,
    start_at: str,
    end_at: str,
    route: str | None = None,
    flow_id: str | None = None,
    user_role: str | None = None,
    limit: int = 200,
) -> list[Dict[str, Any]]:
    filters = ["occurred_at >= ?", "occurred_at < ?"]
    params: list[Any] = [start_at, end_at]

    if route:
        filters.append("route = ?")
        params.append(route)
    if flow_id:
        filters.append("flow_id = ?")
        params.append(flow_id)
    if user_role:
        filters.append("user_role = ?")
        params.append(user_role)

    safe_limit = max(1, min(int(limit), 1000))
    where_clause = _validated_ui_event_where_clause(filters)
    query = (
        "SELECT event_name, COUNT(*) AS total, COUNT(DISTINCT session_id_hash) AS sessions "
        "FROM ui_events "
        f"WHERE {where_clause} "  # nosec B608
        "GROUP BY event_name "
        "ORDER BY total DESC, event_name ASC "
        "LIMIT ?"
    )
    params.append(safe_limit)

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [
        {
            "event_name": str(row["event_name"] or ""),
            "total": int(row["total"] or 0),
            "sessions": int(row["sessions"] or 0),
        }
        for row in rows
    ]


def list_ui_event_totals_by_route(
    *,
    start_at: str,
    end_at: str,
    flow_id: str | None = None,
    user_role: str | None = None,
    limit: int = 100,
) -> list[Dict[str, Any]]:
    filters = ["occurred_at >= ?", "occurred_at < ?"]
    params: list[Any] = [start_at, end_at]

    if flow_id:
        filters.append("flow_id = ?")
        params.append(flow_id)
    if user_role:
        filters.append("user_role = ?")
        params.append(user_role)

    safe_limit = max(1, min(int(limit), 500))
    where_clause = _validated_ui_event_where_clause(filters)
    query = (
        "SELECT route, COUNT(*) AS total, COUNT(DISTINCT session_id_hash) AS sessions "
        "FROM ui_events "
        f"WHERE {where_clause} "  # nosec B608
        "GROUP BY route "
        "ORDER BY total DESC, route ASC "
        "LIMIT ?"
    )
    params.append(safe_limit)

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [
        {
            "route": str(row["route"] or ""),
            "total": int(row["total"] or 0),
            "sessions": int(row["sessions"] or 0),
        }
        for row in rows
    ]


def create_ux_feedback(
    *,
    route: str,
    rating: str,
    comment: str = "",
    user_role: str = "ANONYMOUS",
    user_id: int | None = None,
    ui_variant: str = "control",
) -> Dict[str, Any]:
    created_at = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO ux_feedback (route, rating, comment, user_role, user_id, ui_variant, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (route, rating, comment[:2000], user_role, user_id, ui_variant, created_at),
        )
        conn.commit()
        return {
            "id": cursor.lastrowid,
            "route": route,
            "rating": rating,
            "comment": comment[:2000],
            "user_role": user_role,
            "user_id": user_id,
            "ui_variant": ui_variant,
            "created_at": created_at,
        }


def list_ux_feedback(*, limit: int = 50) -> list[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, route, rating, comment, user_role, user_id, ui_variant, created_at "
            "FROM ux_feedback ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "route": str(row["route"] or ""),
            "rating": str(row["rating"] or ""),
            "comment": str(row["comment"] or ""),
            "user_role": str(row["user_role"] or ""),
            "user_id": int(row["user_id"]) if row["user_id"] is not None else None,
            "ui_variant": str(row["ui_variant"] or "control"),
            "created_at": str(row["created_at"] or ""),
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# UI backlog items CRUD
# ---------------------------------------------------------------------------


def _row_to_ui_backlog_item(row: Any) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "item_id": str(row["item_id"] or ""),
        "title": str(row["title"] or ""),
        "problem_statement": str(row["problem_statement"] or ""),
        "root_cause": str(row["root_cause"] or ""),
        "proposed_change": str(row["proposed_change"] or ""),
        "success_metric": str(row["success_metric"] or ""),
        "test_selector": str(row["test_selector"] or ""),
        "evidence": str(row["evidence"] or ""),
        "impact": str(row["impact"] or "med"),
        "frequency": str(row["frequency"] or "med"),
        "effort": str(row["effort"] or "med"),
        "risk": str(row["risk"] or "low"),
        "confidence": str(row["confidence"] or "med"),
        "priority_score": int(row["priority_score"] or 0),
        "manual_priority_override": int(row["manual_priority_override"]) if row["manual_priority_override"] is not None else None,
        "status": str(row["status"] or "open"),
        "created_by": str(row["created_by"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def create_ui_backlog_item(
    *,
    item_id: str,
    title: str,
    problem_statement: str = "",
    root_cause: str = "",
    proposed_change: str = "",
    success_metric: str = "",
    test_selector: str = "",
    evidence: str = "",
    impact: str = "med",
    frequency: str = "med",
    effort: str = "med",
    risk: str = "low",
    confidence: str = "med",
    priority_score: int = 0,
    created_by: str = "",
) -> Dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO ui_backlog_items (
                item_id, title, problem_statement, root_cause, proposed_change,
                success_metric, test_selector, evidence,
                impact, frequency, effort, risk, confidence,
                priority_score, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                title = excluded.title,
                problem_statement = excluded.problem_statement,
                root_cause = excluded.root_cause,
                proposed_change = excluded.proposed_change,
                success_metric = excluded.success_metric,
                test_selector = excluded.test_selector,
                evidence = excluded.evidence,
                impact = excluded.impact,
                frequency = excluded.frequency,
                effort = excluded.effort,
                risk = excluded.risk,
                confidence = excluded.confidence,
                priority_score = excluded.priority_score,
                updated_at = excluded.updated_at
            """,
            (
                item_id, title, problem_statement, root_cause, proposed_change,
                success_metric, test_selector, evidence,
                impact, frequency, effort, risk, confidence,
                priority_score, created_by, now, now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM ui_backlog_items WHERE item_id = ?", (item_id,)
        ).fetchone()
    return _row_to_ui_backlog_item(row)


def list_ui_backlog_items(*, status: str = "open", limit: int = 50) -> list[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM ui_backlog_items WHERE status = ? "
            "ORDER BY COALESCE(manual_priority_override, priority_score) DESC LIMIT ?",
            (status, safe_limit),
        ).fetchall()
    return [_row_to_ui_backlog_item(row) for row in rows]


def get_ui_backlog_item(item_id: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM ui_backlog_items WHERE item_id = ?", (item_id,)
        ).fetchone()
    return _row_to_ui_backlog_item(row) if row else None


def update_ui_backlog_item(item_id: str, **fields: Any) -> Dict[str, Any] | None:
    allowed = {
        "title", "problem_statement", "root_cause", "proposed_change",
        "success_metric", "test_selector", "evidence",
        "impact", "frequency", "effort", "risk", "confidence",
        "priority_score", "manual_priority_override", "status",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_ui_backlog_item(item_id)
    updates["updated_at"] = datetime.now(timezone.utc).isoformat()
    set_clause = ", ".join(f"{_validate_sql_identifier(k)} = ?" for k in updates)
    values = list(updates.values()) + [item_id]
    with _connect() as conn:
        # Column names are constrained by the local allowlist and identifier validation.
        cursor = conn.execute(
            f"UPDATE ui_backlog_items SET {set_clause} WHERE item_id = ?",  # nosec B608
            values,
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM ui_backlog_items WHERE item_id = ?", (item_id,)
        ).fetchone()
    return _row_to_ui_backlog_item(row) if row else None


def delete_ui_backlog_item(item_id: str) -> bool:
    """Soft-delete by setting status to 'archived'."""
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE ui_backlog_items SET status = 'archived', updated_at = ? WHERE item_id = ?",
            (datetime.now(timezone.utc).isoformat(), item_id),
        )
        conn.commit()
    return cursor.rowcount > 0


def create_job(
    title: str,
    description: str,
    mandatory_skills: list[str],
    preferred_skills: list[str],
    structured_requirements: Dict[str, Any],
    created_by_user_id: int | None = None,
) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    public_id = build_public_id("job")
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO jobs (
                public_id,
                title,
                description,
                mandatory_skills_json,
                preferred_skills_json,
                structured_requirements_json,
                created_at,
                created_by_user_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                public_id,
                title,
                description,
                json.dumps(mandatory_skills, ensure_ascii=True),
                json.dumps(preferred_skills, ensure_ascii=True),
                json.dumps(structured_requirements, ensure_ascii=True),
                created_at,
                int(created_by_user_id) if created_by_user_id is not None else None,
            ),
        )
        conn.commit()
        job_id = cursor.lastrowid

    return {
        "id": job_id,
        "public_id": public_id,
        "job_public_id": public_id,
        "title": title,
        "description": description,
        "mandatory_skills": mandatory_skills,
        "preferred_skills": preferred_skills,
        "structured_requirements": structured_requirements,
        "created_at": created_at,
        "archived_at": None,
        "created_by_user_id": int(created_by_user_id) if created_by_user_id is not None else None,
    }


def update_job(
    job_id: int,
    title: str,
    description: str,
    mandatory_skills: list[str],
    preferred_skills: list[str],
    structured_requirements: Dict[str, Any],
) -> Dict[str, Any] | None:
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE jobs
            SET title = ?,
                description = ?,
                mandatory_skills_json = ?,
                preferred_skills_json = ?,
                structured_requirements_json = ?
            WHERE id = ? AND archived_at IS NULL
            """,
            (
                title,
                description,
                json.dumps(mandatory_skills, ensure_ascii=True),
                json.dumps(preferred_skills, ensure_ascii=True),
                json.dumps(structured_requirements, ensure_ascii=True),
                job_id,
            ),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_job(job_id)


def list_jobs(include_archived: bool = False) -> list[Dict[str, Any]]:
    with _connect() as conn:
        if include_archived:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC, id DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE archived_at IS NULL ORDER BY created_at DESC, id DESC"
            ).fetchall()
    return [_row_to_job(row) for row in rows]


def count_jobs(include_archived: bool = False) -> int:
    with _connect() as conn:
        if include_archived:
            row = conn.execute("SELECT COUNT(*) AS total FROM jobs").fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM jobs WHERE archived_at IS NULL"
            ).fetchone()
    return int(row["total"]) if row else 0


def count_open_jobs() -> int:
    return count_jobs(include_archived=False)


def list_jobs_paginated(
    page: int,
    page_size: int,
    include_archived: bool = False,
) -> list[Dict[str, Any]]:
    offset = (page - 1) * page_size
    with _connect() as conn:
        if include_archived:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE archived_at IS NULL
                ORDER BY created_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (page_size, offset),
            ).fetchall()
    return [_row_to_job(row) for row in rows]


def list_open_jobs_for_candidate_paginated(
    candidate_id: str,
    page: int,
    page_size: int,
) -> list[Dict[str, Any]]:
    offset = (page - 1) * page_size
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                j.*,
                CASE WHEN a.id IS NULL THEN 0 ELSE 1 END AS has_applied
            FROM jobs AS j
            LEFT JOIN applications AS a
                ON a.job_id = j.id
               AND a.candidate_id = ?
            WHERE j.archived_at IS NULL
            ORDER BY j.created_at DESC, j.id DESC
            LIMIT ? OFFSET ?
            """,
            (candidate_id, page_size, offset),
        ).fetchall()
    items: list[Dict[str, Any]] = []
    for row in rows:
        payload = _row_to_job(row)
        payload["has_applied"] = bool(row["has_applied"])
        items.append(payload)
    return items


def list_open_jobs_for_candidate_limit(
    candidate_id: str,
    limit: int,
) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                j.*,
                CASE WHEN a.id IS NULL THEN 0 ELSE 1 END AS has_applied
            FROM jobs AS j
            LEFT JOIN applications AS a
                ON a.job_id = j.id
               AND a.candidate_id = ?
            WHERE j.archived_at IS NULL
            ORDER BY j.created_at DESC, j.id DESC
            LIMIT ?
            """,
            (candidate_id, limit),
        ).fetchall()
    items: list[Dict[str, Any]] = []
    for row in rows:
        payload = _row_to_job(row)
        payload["has_applied"] = bool(row["has_applied"])
        items.append(payload)
    return items


def get_job(job_id: int, include_archived: bool = False) -> Dict[str, Any] | None:
    with _connect() as conn:
        if include_archived:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM jobs WHERE id = ? AND archived_at IS NULL",
                (job_id,),
            ).fetchone()
    return _row_to_job(row) if row else None


def get_job_by_public_id(public_id: str, include_archived: bool = False) -> Dict[str, Any] | None:
    with _connect() as conn:
        if include_archived:
            row = conn.execute("SELECT * FROM jobs WHERE public_id = ?", (public_id,)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM jobs WHERE public_id = ? AND archived_at IS NULL",
                (public_id,),
            ).fetchone()
    return _row_to_job(row) if row else None


def archive_job(
    job_id: int,
    *,
    trigger: str = "manual",
    policy_key: str = "manual.jobs.archive",
    details: Dict[str, Any] | None = None,
) -> bool:
    archived_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        row = conn.execute(
            "SELECT archived_at FROM jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if not row:
            return False
        if row["archived_at"]:
            return True
        cursor = conn.execute(
            "UPDATE jobs SET archived_at = ? WHERE id = ? AND archived_at IS NULL",
            (archived_at, job_id),
        )
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_ENTITY_ARCHIVED",
                policy_key=policy_key,
                artifact_class="jobs",
                action="archive",
                trigger=trigger,
                affected_count=1,
                details={
                    "entity_type": "job",
                    "entity_id": int(job_id),
                    "archived_at": archived_at,
                    **(details or {}),
                },
            )
        conn.commit()
        return cursor.rowcount > 0


def purge_job(
    job_id: int,
    *,
    trigger: str = "manual",
    policy_key: str = "manual.jobs.purge",
    details: Dict[str, Any] | None = None,
) -> bool:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_ENTITY_PURGED",
                policy_key=policy_key,
                artifact_class="jobs",
                action="purge",
                trigger=trigger,
                affected_count=1,
                details={
                    "entity_type": "job",
                    "entity_id": int(job_id),
                    **(details or {}),
                },
            )
        conn.commit()
        return cursor.rowcount > 0


def create_candidate(
    candidate_id: str,
    source_type: str,
    extracted_text: str,
    *,
    owner_user_id: int | None = None,
) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    updated_at = created_at
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO candidates (
                candidate_id,
                source_type,
                extracted_text,
                created_at,
                updated_at,
                owner_user_id
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                candidate_id,
                source_type,
                extracted_text,
                created_at,
                updated_at,
                int(owner_user_id) if owner_user_id is not None else None,
            ),
        )
        conn.commit()
        row_id = cursor.lastrowid

    return {
        "id": row_id,
        "candidate_id": candidate_id,
        "source_type": source_type,
        "extracted_text": extracted_text,
        "created_at": created_at,
        "updated_at": updated_at,
        "owner_user_id": int(owner_user_id) if owner_user_id is not None else None,
        "deleted_at": None,
    }


def list_candidates(
    include_archived: bool = False,
    include_deleted: bool | None = None,
) -> list[Dict[str, Any]]:
    if include_deleted is not None:
        include_archived = include_deleted
    with _connect() as conn:
        if include_archived:
            rows = conn.execute("SELECT * FROM candidates ORDER BY created_at DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM candidates WHERE deleted_at IS NULL ORDER BY created_at DESC"
            ).fetchall()
    return [_row_to_candidate(row) for row in rows]


def get_candidate(
    candidate_id: str,
    include_archived: bool = False,
    include_deleted: bool | None = None,
) -> Dict[str, Any] | None:
    if include_deleted is not None:
        include_archived = include_deleted
    with _connect() as conn:
        if include_archived:
            row = conn.execute(
                "SELECT * FROM candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM candidates WHERE candidate_id = ? AND deleted_at IS NULL",
                (candidate_id,),
            ).fetchone()
    return _row_to_candidate(row) if row else None


def get_candidate_by_owner_user_id(
    user_id: int,
    *,
    include_archived: bool = False,
    include_deleted: bool | None = None,
) -> Dict[str, Any] | None:
    if include_deleted is not None:
        include_archived = include_deleted
    with _connect() as conn:
        if include_archived:
            row = conn.execute(
                "SELECT * FROM candidates WHERE owner_user_id = ?",
                (int(user_id),),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM candidates WHERE owner_user_id = ? AND deleted_at IS NULL",
                (int(user_id),),
            ).fetchone()
    return _row_to_candidate(row) if row else None


def set_candidate_owner_user_id(candidate_id: str, user_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE candidates
            SET owner_user_id = ?
            WHERE candidate_id = ?
              AND (owner_user_id IS NULL OR owner_user_id = ?)
            """,
            (int(user_id), candidate_id, int(user_id)),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return get_candidate(candidate_id, include_archived=True)
        row = conn.execute(
            "SELECT * FROM candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
    return _row_to_candidate(row) if row else None


def list_candidates_by_ids(
    candidate_ids: list[str],
    *,
    include_archived: bool = False,
    include_deleted: bool | None = None,
) -> Dict[str, Dict[str, Any]]:
    if include_deleted is not None:
        include_archived = include_deleted
    cleaned_ids = sorted({str(candidate_id).strip() for candidate_id in candidate_ids if str(candidate_id).strip()})
    if not cleaned_ids:
        return {}
    placeholders = ",".join("?" for _ in cleaned_ids)
    if include_archived:
        query = (
            "SELECT * FROM candidates WHERE candidate_id IN ("  # nosec
            + placeholders
            + ")"
        )
        params = tuple(cleaned_ids)
    else:
        query = (
            "SELECT * FROM candidates WHERE deleted_at IS NULL AND candidate_id IN ("  # nosec
            + placeholders
            + ")"
        )
        params = tuple(cleaned_ids)

    with _connect() as conn:
        rows = conn.execute(query, params).fetchall()
    result: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        candidate = _row_to_candidate(row)
        result[str(candidate["candidate_id"])] = candidate
    return result


def count_candidates(
    include_archived: bool = False,
    include_deleted: bool | None = None,
) -> int:
    if include_deleted is not None:
        include_archived = include_deleted
    with _connect() as conn:
        if include_archived:
            row = conn.execute("SELECT COUNT(*) AS total FROM candidates").fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM candidates WHERE deleted_at IS NULL"
            ).fetchone()
    return int(row["total"]) if row else 0


def list_candidates_paginated(
    page: int,
    page_size: int,
    include_archived: bool = False,
    include_deleted: bool | None = None,
) -> list[Dict[str, Any]]:
    if include_deleted is not None:
        include_archived = include_deleted
    offset = (page - 1) * page_size
    with _connect() as conn:
        if include_archived:
            rows = conn.execute(
                "SELECT * FROM candidates ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM candidates
                WHERE deleted_at IS NULL
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (page_size, offset),
            ).fetchall()
    return [_row_to_candidate(row) for row in rows]


def update_candidate_resume(
    candidate_id: str,
    source_type: str,
    extracted_text: str,
) -> Dict[str, Any] | None:
    updated_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE candidates
            SET source_type = ?, extracted_text = ?, updated_at = ?
            WHERE candidate_id = ? AND deleted_at IS NULL
            """,
            (source_type, extracted_text, updated_at, candidate_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_candidate(candidate_id)


def archive_candidate(
    candidate_id: str,
    *,
    trigger: str = "manual",
    policy_key: str = "manual.candidates.archive",
    details: Dict[str, Any] | None = None,
) -> bool:
    deleted_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        row = conn.execute(
            "SELECT deleted_at FROM candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        if not row:
            return False
        if row["deleted_at"]:
            return True
        cursor = conn.execute(
            """
            UPDATE candidates
            SET deleted_at = ?, updated_at = ?
            WHERE candidate_id = ? AND deleted_at IS NULL
            """,
            (deleted_at, deleted_at, candidate_id),
        )
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_ENTITY_ARCHIVED",
                policy_key=policy_key,
                artifact_class="candidates",
                action="archive",
                trigger=trigger,
                affected_count=1,
                details={
                    "entity_type": "candidate",
                    "entity_id": str(candidate_id),
                    "archived_at": deleted_at,
                    **(details or {}),
                },
            )
        conn.commit()
        return cursor.rowcount > 0


def soft_delete_candidate(candidate_id: str) -> bool:
    # Backward-compatible alias retained for existing imports/tests.
    return archive_candidate(candidate_id)


def purge_candidate(
    candidate_id: str,
    *,
    trigger: str = "manual",
    policy_key: str = "manual.candidates.purge",
    details: Dict[str, Any] | None = None,
) -> bool:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM candidates WHERE candidate_id = ?", (candidate_id,))
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_ENTITY_PURGED",
                policy_key=policy_key,
                artifact_class="candidates",
                action="purge",
                trigger=trigger,
                affected_count=1,
                details={
                    "entity_type": "candidate",
                    "entity_id": str(candidate_id),
                    **(details or {}),
                },
            )
        conn.commit()
        return cursor.rowcount > 0


def create_application(
    candidate_id: str,
    job_id: int,
    mode: str,
    status: str,
    *,
    source_run_id: int | None = None,
    decision_reason: str | None = None,
) -> Dict[str, Any]:
    created_at = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO applications (
                candidate_id,
                job_id,
                mode,
                status,
                source_run_id,
                decision_reason,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                candidate_id,
                job_id,
                mode,
                status,
                source_run_id,
                decision_reason,
                created_at,
                created_at,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM applications WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create application record.")
    return _row_to_application(row)


def delete_applications_by_ids(application_ids: list[int]) -> int:
    normalized_ids: list[int] = []
    for raw_id in application_ids:
        value = int(raw_id)
        if value > 0:
            normalized_ids.append(value)
    if not normalized_ids:
        return 0

    placeholders = ",".join("?" for _ in normalized_ids)
    query = f"DELETE FROM applications WHERE id IN ({placeholders})"  # nosec B608
    with _connect() as conn:
        cursor = conn.execute(query, tuple(normalized_ids))
        conn.commit()
        return int(cursor.rowcount)


def get_application_by_candidate_job(candidate_id: str, job_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM applications WHERE candidate_id = ? AND job_id = ?",
            (candidate_id, job_id),
        ).fetchone()
    return _row_to_application(row) if row else None


def _build_application_filters(
    *,
    candidate_id: str,
    status: str | None = None,
    mode: str | None = None,
    job_id: int | None = None,
    created_at_from: str | None = None,
    created_at_to_exclusive: str | None = None,
) -> tuple[list[str], list[Any]]:
    filters = ["a.candidate_id = ?"]
    params: list[Any] = [candidate_id]
    if status:
        filters.append("a.status = ?")
        params.append(status)
    if mode:
        filters.append("a.mode = ?")
        params.append(mode)
    if job_id is not None:
        filters.append("a.job_id = ?")
        params.append(job_id)
    if created_at_from:
        filters.append("a.created_at >= ?")
        params.append(created_at_from)
    if created_at_to_exclusive:
        filters.append("a.created_at < ?")
        params.append(created_at_to_exclusive)
    return filters, params


def count_candidate_applications(
    candidate_id: str,
    *,
    status: str | None = None,
    mode: str | None = None,
    job_id: int | None = None,
    created_at_from: str | None = None,
    created_at_to_exclusive: str | None = None,
) -> int:
    filters, params = _build_application_filters(
        candidate_id=candidate_id,
        status=status,
        mode=mode,
        job_id=job_id,
        created_at_from=created_at_from,
        created_at_to_exclusive=created_at_to_exclusive,
    )
    query = "SELECT COUNT(*) AS total FROM applications AS a"
    if filters:
        query += " WHERE " + " AND ".join(filters)
    with _connect() as conn:
        row = conn.execute(query, tuple(params)).fetchone()
    return int(row["total"]) if row else 0


def list_candidate_applications_paginated(
    candidate_id: str,
    page: int,
    page_size: int,
    *,
    status: str | None = None,
    mode: str | None = None,
    job_id: int | None = None,
    created_at_from: str | None = None,
    created_at_to_exclusive: str | None = None,
    sort_order: str = "desc",
) -> list[Dict[str, Any]]:
    filters, params = _build_application_filters(
        candidate_id=candidate_id,
        status=status,
        mode=mode,
        job_id=job_id,
        created_at_from=created_at_from,
        created_at_to_exclusive=created_at_to_exclusive,
    )
    order_clause = "ASC" if sort_order.lower() == "asc" else "DESC"
    query = (
        """
        SELECT
            a.*,
            j.title AS job_title,
            j.archived_at AS job_archived_at
        FROM applications AS a
        JOIN jobs AS j ON j.id = a.job_id
        """
    )
    if filters:
        query += " WHERE " + " AND ".join(filters)
    query += f" ORDER BY a.created_at {order_clause}, a.id {order_clause} LIMIT ? OFFSET ?"
    offset = (page - 1) * page_size
    params.extend([page_size, offset])
    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    items: list[Dict[str, Any]] = []
    for row in rows:
        payload = _row_to_application(row)
        payload["job_title"] = row["job_title"]
        payload["job_archived_at"] = row["job_archived_at"]
        items.append(payload)
    return items


def get_application_by_id(application_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM applications WHERE id = ?", (application_id,)).fetchone()
    return _row_to_application(row) if row else None


def count_job_applications(
    job_id: int,
    *,
    status: str | None = None,
) -> int:
    query = "SELECT COUNT(*) AS total FROM applications WHERE job_id = ?"
    params: list[Any] = [int(job_id)]
    if status:
        query += " AND status = ?"
        params.append(status)
    with _connect() as conn:
        row = conn.execute(query, tuple(params)).fetchone()
    return int(row["total"]) if row else 0


def list_job_applications_paginated(
    job_id: int,
    page: int,
    page_size: int,
    *,
    status: str | None = None,
    sort_order: str = "desc",
) -> list[Dict[str, Any]]:
    order_clause = "ASC" if sort_order.lower() == "asc" else "DESC"
    query = (
        """
        SELECT
            a.*,
            c.source_type AS candidate_source_type,
            c.updated_at AS candidate_updated_at
        FROM applications AS a
        LEFT JOIN candidates AS c ON c.candidate_id = a.candidate_id
        WHERE a.job_id = ?
        """
    )
    params: list[Any] = [int(job_id)]
    if status:
        query += " AND a.status = ?"
        params.append(status)
    query += f" ORDER BY a.created_at {order_clause}, a.id {order_clause} LIMIT ? OFFSET ?"
    offset = (page - 1) * page_size
    params.extend([page_size, offset])
    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    items: list[Dict[str, Any]] = []
    for row in rows:
        payload = _row_to_application(row)
        payload["candidate_source_type"] = row["candidate_source_type"]
        payload["candidate_updated_at"] = row["candidate_updated_at"]
        items.append(payload)
    return items


def update_application_status(
    application_id: int,
    *,
    status: str,
    decision_reason: str | None = None,
    decision_package_id: str | None = None,
) -> Dict[str, Any] | None:
    updated_at = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE applications
            SET status = ?,
                decision_reason = COALESCE(?, decision_reason),
                decision_package_id = COALESCE(?, decision_package_id),
                updated_at = ?
            WHERE id = ?
            """,
            (status, decision_reason, decision_package_id, updated_at, int(application_id)),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_application_by_id(int(application_id))


def update_applications_for_job_status(
    job_id: int,
    *,
    selected_candidate_id: str | None,
    selected_status: str,
    other_status: str,
    decision_reason: str,
    decision_package_id: str,
) -> int:
    updated_at = _utc_now_iso()
    with _connect() as conn:
        if selected_candidate_id:
            conn.execute(
                """
                UPDATE applications
                SET status = ?,
                    decision_reason = ?,
                    decision_package_id = ?,
                    updated_at = ?
                WHERE job_id = ?
                  AND candidate_id = ?
                """,
                (
                    selected_status,
                    decision_reason,
                    decision_package_id,
                    updated_at,
                    int(job_id),
                    selected_candidate_id,
                ),
            )

        cursor = conn.execute(
            """
            UPDATE applications
            SET status = ?,
                decision_reason = ?,
                decision_package_id = ?,
                updated_at = ?
            WHERE job_id = ?
              AND (? IS NULL OR candidate_id <> ?)
            """,
            (
                other_status,
                decision_reason,
                decision_package_id,
                updated_at,
                int(job_id),
                selected_candidate_id,
                selected_candidate_id,
            ),
        )
        conn.commit()
        return int(cursor.rowcount)


def upsert_resume_pool_entry(
    candidate_id: str,
    resume_text: str,
    status: str,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        existing = conn.execute(
            "SELECT id FROM resume_pool WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE resume_pool
                SET resume_text = ?,
                    status = ?,
                    updated_at = ?,
                    returned_at = CASE WHEN ? = 'RETURNED_TO_POOL' THEN ? ELSE returned_at END,
                    consumed_at = CASE WHEN ? = 'CONSUMED' THEN ? ELSE consumed_at END
                WHERE candidate_id = ?
                """,
                (resume_text, status, now, status, now, status, now, candidate_id),
            )
            row = conn.execute(
                "SELECT * FROM resume_pool WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        else:
            cursor = conn.execute(
                """
                INSERT INTO resume_pool (
                    candidate_id,
                    resume_text,
                    status,
                    created_at,
                    updated_at,
                    returned_at,
                    consumed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate_id,
                    resume_text,
                    status,
                    now,
                    now,
                    now if status == "RETURNED_TO_POOL" else None,
                    now if status == "CONSUMED" else None,
                ),
            )
            row = conn.execute(
                "SELECT * FROM resume_pool WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        conn.commit()
    if not row:
        raise RuntimeError("Failed to upsert resume pool entry.")
    return _row_to_resume_pool_entry(row)


def get_resume_pool_entry(candidate_id: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM resume_pool WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
    return _row_to_resume_pool_entry(row) if row else None


def update_resume_pool_status(candidate_id: str, status: str) -> Dict[str, Any] | None:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE resume_pool
            SET status = ?,
                updated_at = ?,
                returned_at = CASE WHEN ? = 'RETURNED_TO_POOL' THEN ? ELSE returned_at END,
                consumed_at = CASE WHEN ? = 'CONSUMED' THEN ? ELSE consumed_at END
            WHERE candidate_id = ?
            """,
            (status, now, status, now, status, now, candidate_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_resume_pool_entry(candidate_id)


def create_auto_match_run(
    candidate_id: str,
    resume_pool_id: int,
    status: str,
    summary: Dict[str, Any],
    suggestion_count: int,
) -> Dict[str, Any]:
    created_at = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO auto_match_runs (
                candidate_id,
                resume_pool_id,
                status,
                summary_json,
                suggestion_count,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                candidate_id,
                resume_pool_id,
                status,
                json.dumps(summary, ensure_ascii=True),
                suggestion_count,
                created_at,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM auto_match_runs WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create auto-match run record.")
    return _row_to_auto_match_run(row)


def update_auto_match_run_decision(
    run_id: int,
    *,
    expected_status: str,
    status: str,
    summary: Dict[str, Any],
    accepted_count: int,
    rejected_count: int,
    decision_by_user_id: int,
) -> Dict[str, Any] | None:
    decided_at = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE auto_match_runs
            SET status = ?,
                summary_json = ?,
                accepted_count = ?,
                rejected_count = ?,
                decided_at = ?,
                decision_by_user_id = ?
            WHERE id = ? AND status = ?
            """,
            (
                status,
                json.dumps(summary, ensure_ascii=True),
                accepted_count,
                rejected_count,
                decided_at,
                decision_by_user_id,
                run_id,
                expected_status,
            ),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_auto_match_run(run_id)


def get_auto_match_run(run_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM auto_match_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
    return _row_to_auto_match_run(row) if row else None


def get_auto_match_run_for_candidate(run_id: int, candidate_id: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM auto_match_runs WHERE id = ? AND candidate_id = ?",
            (run_id, candidate_id),
        ).fetchone()
    return _row_to_auto_match_run(row) if row else None


def list_auto_match_runs_for_candidate(candidate_id: str, limit: int = 10) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM auto_match_runs
            WHERE candidate_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (candidate_id, limit),
        ).fetchall()
    return [_row_to_auto_match_run(row) for row in rows]


def count_auto_match_runs_for_candidate(candidate_id: str) -> int:
    with _connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM auto_match_runs WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
    return int(row["total"]) if row else 0


def _normalize_candidate_generation_statuses(statuses: list[str] | None) -> list[str]:
    if not statuses:
        return []
    normalized = sorted(
        {
            str(status).strip().upper()
            for status in statuses
            if str(status).strip().upper() in CANDIDATE_GENERATION_JOB_STATUSES
        }
    )
    return normalized


def create_candidate_generation_job(
    *,
    role_target: str,
    seniority: str,
    experience_years: float | None,
    skills: list[str],
    location: str,
    requested_count: int,
    candidate_id_prefix: str | None = None,
) -> Dict[str, Any]:
    created_at = _utc_now_iso()
    public_id = build_public_id("cgen")
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO candidate_generation_jobs (
                public_id,
                status,
                role_target,
                seniority,
                experience_years,
                skills_json,
                location,
                requested_count,
                created_count,
                failed_count,
                duplicate_retry_count,
                candidate_id_prefix,
                created_candidate_ids_json,
                error,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                public_id,
                "QUEUED",
                role_target,
                seniority,
                experience_years,
                json.dumps(list(skills), ensure_ascii=True),
                location,
                int(requested_count),
                0,
                0,
                0,
                candidate_id_prefix,
                json.dumps([], ensure_ascii=True),
                None,
                created_at,
                created_at,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM candidate_generation_jobs WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create candidate generation job.")
    return _row_to_candidate_generation_job(row)


def get_candidate_generation_job(job_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM candidate_generation_jobs WHERE id = ?",
            (int(job_id),),
        ).fetchone()
    return _row_to_candidate_generation_job(row) if row else None


def get_candidate_generation_job_by_public_id(public_id: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM candidate_generation_jobs WHERE public_id = ?",
            (public_id,),
        ).fetchone()
    return _row_to_candidate_generation_job(row) if row else None


def list_candidate_generation_jobs(
    *,
    limit: int = 20,
    statuses: list[str] | None = None,
) -> list[Dict[str, Any]]:
    resolved_limit = max(1, min(int(limit), 200))
    normalized_statuses = _normalize_candidate_generation_statuses(statuses)
    with _connect() as conn:
        if normalized_statuses:
            placeholders = ",".join("?" for _ in normalized_statuses)
            query = (
                "SELECT * FROM candidate_generation_jobs "  # nosec B608
                f"WHERE status IN ({placeholders}) "
                "ORDER BY created_at DESC, id DESC LIMIT ?"
            )
            rows = conn.execute(query, (*normalized_statuses, resolved_limit)).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM candidate_generation_jobs
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (resolved_limit,),
            ).fetchall()
    return [_row_to_candidate_generation_job(row) for row in rows]


def set_candidate_generation_job_running(job_id: int) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE candidate_generation_jobs
            SET status = 'RUNNING',
                started_at = COALESCE(started_at, ?),
                updated_at = ?,
                error = NULL
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (now, now, int(job_id)),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def update_candidate_generation_job_progress(
    job_id: int,
    *,
    created_count: int,
    failed_count: int,
    duplicate_retry_count: int,
    created_candidate_ids: list[str],
) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE candidate_generation_jobs
            SET created_count = ?,
                failed_count = ?,
                duplicate_retry_count = ?,
                created_candidate_ids_json = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (
                max(0, int(created_count)),
                max(0, int(failed_count)),
                max(0, int(duplicate_retry_count)),
                json.dumps(list(created_candidate_ids), ensure_ascii=True),
                now,
                int(job_id),
            ),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def set_candidate_generation_job_completed(
    job_id: int,
    *,
    completed_with_errors: bool,
    error: str | None = None,
) -> bool:
    now = _utc_now_iso()
    status = "COMPLETED_WITH_ERRORS" if completed_with_errors else "SUCCEEDED"
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE candidate_generation_jobs
            SET status = ?,
                error = ?,
                finished_at = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (
                status,
                (str(error).strip()[:400] if error else None),
                now,
                now,
                int(job_id),
            ),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def set_candidate_generation_job_failed(job_id: int, error: str) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE candidate_generation_jobs
            SET status = 'FAILED',
                error = ?,
                finished_at = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (
                str(error or "Candidate generation job failed").strip()[:400],
                now,
                now,
                int(job_id),
            ),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def cancel_candidate_generation_job(job_id: int, error: str | None = None) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE candidate_generation_jobs
            SET status = 'CANCELLED',
                error = ?,
                finished_at = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (
                str(error or "Candidate generation job cancelled").strip()[:400],
                now,
                now,
                int(job_id),
            ),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def _normalize_job_generation_statuses(statuses: list[str] | None) -> list[str]:
    if not statuses:
        return []
    normalized = sorted(
        {
            str(status).strip().upper()
            for status in statuses
            if str(status).strip().upper() in JOB_GENERATION_JOB_STATUSES
        }
    )
    return normalized


def create_job_generation_job(
    *,
    requested_count: int,
    title_prefix: str | None = None,
) -> Dict[str, Any]:
    created_at = _utc_now_iso()
    public_id = build_public_id("jgen")
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO job_generation_jobs (
                public_id,
                status,
                title_prefix,
                requested_count,
                created_count,
                failed_count,
                duplicate_retry_count,
                created_job_ids_json,
                error,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                public_id,
                "QUEUED",
                (str(title_prefix).strip()[:80] if title_prefix else None),
                int(requested_count),
                0,
                0,
                0,
                json.dumps([], ensure_ascii=True),
                None,
                created_at,
                created_at,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM job_generation_jobs WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create job generation job.")
    return _row_to_job_generation_job(row)


def get_job_generation_job(job_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM job_generation_jobs WHERE id = ?",
            (int(job_id),),
        ).fetchone()
    return _row_to_job_generation_job(row) if row else None


def get_job_generation_job_by_public_id(public_id: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM job_generation_jobs WHERE public_id = ?",
            (public_id,),
        ).fetchone()
    return _row_to_job_generation_job(row) if row else None


def list_job_generation_jobs(
    *,
    limit: int = 20,
    statuses: list[str] | None = None,
) -> list[Dict[str, Any]]:
    resolved_limit = max(1, min(int(limit), 200))
    normalized_statuses = _normalize_job_generation_statuses(statuses)
    with _connect() as conn:
        if normalized_statuses:
            placeholders = ",".join("?" for _ in normalized_statuses)
            query = (
                "SELECT * FROM job_generation_jobs "  # nosec B608
                f"WHERE status IN ({placeholders}) "
                "ORDER BY created_at DESC, id DESC LIMIT ?"
            )
            rows = conn.execute(query, (*normalized_statuses, resolved_limit)).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM job_generation_jobs
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (resolved_limit,),
            ).fetchall()
    return [_row_to_job_generation_job(row) for row in rows]


def set_job_generation_job_running(job_id: int) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE job_generation_jobs
            SET status = 'RUNNING',
                started_at = COALESCE(started_at, ?),
                updated_at = ?,
                error = NULL
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (now, now, int(job_id)),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def update_job_generation_job_progress(
    job_id: int,
    *,
    created_count: int,
    failed_count: int,
    duplicate_retry_count: int,
    created_job_ids: list[int],
) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE job_generation_jobs
            SET created_count = ?,
                failed_count = ?,
                duplicate_retry_count = ?,
                created_job_ids_json = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (
                max(0, int(created_count)),
                max(0, int(failed_count)),
                max(0, int(duplicate_retry_count)),
                json.dumps([int(job_id_value) for job_id_value in created_job_ids], ensure_ascii=True),
                now,
                int(job_id),
            ),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def set_job_generation_job_completed(
    job_id: int,
    *,
    completed_with_errors: bool,
    error: str | None = None,
) -> bool:
    now = _utc_now_iso()
    status = "COMPLETED_WITH_ERRORS" if completed_with_errors else "SUCCEEDED"
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE job_generation_jobs
            SET status = ?,
                error = ?,
                finished_at = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (
                status,
                (str(error).strip()[:400] if error else None),
                now,
                now,
                int(job_id),
            ),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def set_job_generation_job_failed(job_id: int, error: str) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE job_generation_jobs
            SET status = 'FAILED',
                error = ?,
                finished_at = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (
                str(error or "Job generation job failed").strip()[:400],
                now,
                now,
                int(job_id),
            ),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def cancel_job_generation_job(job_id: int, error: str | None = None) -> bool:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE job_generation_jobs
            SET status = 'CANCELLED',
                error = ?,
                finished_at = ?,
                updated_at = ?
            WHERE id = ? AND status IN ('QUEUED', 'RUNNING')
            """,
            (
                str(error or "Job generation job cancelled").strip()[:400],
                now,
                now,
                int(job_id),
            ),
        )
        conn.commit()
    return int(cursor.rowcount) > 0


def create_auto_match_suggestions(
    run_id: int,
    candidate_id: str,
    suggestions: list[Dict[str, Any]],
) -> int:
    if not suggestions:
        return 0

    def _string_list(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, tuple):
            return [str(item).strip() for item in value if str(item).strip()]
        return []

    created_at = _utc_now_iso()
    payload = [
        (
            run_id,
            candidate_id,
            int(item["job_id"]),
            float(item["score"]),
            str(item["reason"]),
            str(item["suggested_action"]),
            json.dumps(_string_list(item.get("decision_reason_codes")), ensure_ascii=True),
            json.dumps(_string_list(item.get("uplift_reason_codes")), ensure_ascii=True),
            json.dumps(_string_list(item.get("decision_path")), ensure_ascii=True),
            str(item.get("role_family") or "").strip(),
        )
        for item in suggestions
    ]
    with _connect() as conn:
        conn.executemany(
            """
            INSERT INTO auto_match_suggestions (
                run_id,
                candidate_id,
                job_id,
                score,
                reason,
                suggested_action,
                decision_reason_codes_json,
                uplift_reason_codes_json,
                decision_path_json,
                role_family,
                candidate_decision,
                candidate_decided_at,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(*row, None, None, created_at) for row in payload],
        )
        conn.commit()
    return len(payload)


def update_auto_match_suggestion_decisions(
    run_id: int,
    candidate_id: str,
    decisions: list[Dict[str, Any]],
) -> int:
    if not decisions:
        return 0

    decided_at = _utc_now_iso()
    updated_rows = 0
    with _connect() as conn:
        for item in decisions:
            cursor = conn.execute(
                """
                UPDATE auto_match_suggestions
                SET candidate_decision = ?, candidate_decided_at = ?
                WHERE run_id = ? AND candidate_id = ? AND job_id = ?
                """,
                (
                    str(item["decision"]),
                    decided_at,
                    int(run_id),
                    str(candidate_id),
                    int(item["job_id"]),
                ),
            )
            updated_rows += int(cursor.rowcount)
        conn.commit()
    return updated_rows


def list_auto_match_suggestions(run_id: int) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                s.*,
                j.title AS job_title,
                j.archived_at AS job_archived_at
            FROM auto_match_suggestions AS s
            JOIN jobs AS j ON j.id = s.job_id
            WHERE s.run_id = ?
            ORDER BY s.score DESC, s.id DESC
            """,
            (run_id,),
        ).fetchall()
    return [_row_to_auto_match_suggestion(row) for row in rows]


def create_match(
    job_id: int,
    candidate_id: str,
    screening_result: Dict[str, Any],
) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO matches (job_id, candidate_id, screening_result_json, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (job_id, candidate_id, json.dumps(screening_result, ensure_ascii=True), created_at),
        )
        conn.commit()
        match_id = cursor.lastrowid

    return {
        "id": match_id,
        "job_id": job_id,
        "candidate_id": candidate_id,
        "screening_result": screening_result,
        "created_at": created_at,
    }


def get_match(match_id: int, include_result: bool = True) -> Dict[str, Any] | None:
    query = (
        "SELECT id, job_id, candidate_id, created_at, screening_result_json "
        "FROM matches WHERE id = ?"
        if include_result
        else (
            "SELECT id, job_id, candidate_id, created_at, "
            "CASE WHEN screening_result_json IS NULL THEN 0 ELSE 1 END AS has_result "
            "FROM matches WHERE id = ?"
        )
    )
    with _connect() as conn:
        row = conn.execute(query, (match_id,)).fetchone()
    return _row_to_match(row, include_result=include_result) if row else None


def list_matches(include_result: bool = True) -> list[Dict[str, Any]]:
    query = (
        "SELECT id, job_id, candidate_id, created_at, screening_result_json "
        "FROM matches ORDER BY created_at DESC, id DESC"
        if include_result
        else (
            "SELECT id, job_id, candidate_id, created_at, "
            "CASE WHEN screening_result_json IS NULL THEN 0 ELSE 1 END AS has_result "
            "FROM matches ORDER BY created_at DESC, id DESC"
        )
    )
    with _connect() as conn:
        rows = conn.execute(query).fetchall()
    return [_row_to_match(row, include_result=include_result) for row in rows]


def count_matches() -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS total FROM matches").fetchone()
    return int(row["total"]) if row else 0


def list_matches_paginated(
    page: int,
    page_size: int,
    include_result: bool = True,
) -> list[Dict[str, Any]]:
    offset = (page - 1) * page_size
    query = (
        "SELECT id, job_id, candidate_id, created_at, screening_result_json "
        "FROM matches ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        if include_result
        else (
            "SELECT id, job_id, candidate_id, created_at, "
            "CASE WHEN screening_result_json IS NULL THEN 0 ELSE 1 END AS has_result "
            "FROM matches ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        )
    )
    with _connect() as conn:
        rows = conn.execute(query, (page_size, offset)).fetchall()
    return [_row_to_match(row, include_result=include_result) for row in rows]


def list_matches_keyset(
    page_size: int,
    cursor_created_at: str | None = None,
    cursor_id: int | None = None,
    include_result: bool = True,
) -> list[Dict[str, Any]]:
    query = (
        "SELECT id, job_id, candidate_id, created_at, screening_result_json FROM matches"
        if include_result
        else (
            "SELECT id, job_id, candidate_id, created_at, "
            "CASE WHEN screening_result_json IS NULL THEN 0 ELSE 1 END AS has_result "
            "FROM matches"
        )
    )
    params: list[Any] = []
    use_row_value_cursor = (
        cursor_created_at is not None and cursor_id is not None and _row_value_keyset_enabled()
    )
    if cursor_created_at is not None and cursor_id is not None:
        if use_row_value_cursor:
            query += " WHERE (created_at, id) < (?, ?)"
            params.extend([cursor_created_at, cursor_id])
        else:
            query += " WHERE (created_at < ? OR (created_at = ? AND id < ?))"
            params.extend([cursor_created_at, cursor_created_at, cursor_id])

    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(page_size + 1)

    with _connect() as conn:
        try:
            rows = conn.execute(query, tuple(params)).fetchall()
            if use_row_value_cursor:
                _mark_row_value_keyset_supported(True)
        except sqlite3.OperationalError as exc:
            if not (use_row_value_cursor and _should_fallback_to_non_row_value(exc)):
                raise
            _mark_row_value_keyset_supported(False)
            fallback_query = (
                "SELECT id, job_id, candidate_id, created_at, screening_result_json "
                "FROM matches WHERE (created_at < ? OR (created_at = ? AND id < ?)) "
                "ORDER BY created_at DESC, id DESC LIMIT ?"
                if include_result
                else (
                    "SELECT id, job_id, candidate_id, created_at, "
                    "CASE WHEN screening_result_json IS NULL THEN 0 ELSE 1 END AS has_result "
                    "FROM matches WHERE (created_at < ? OR (created_at = ? AND id < ?)) "
                    "ORDER BY created_at DESC, id DESC LIMIT ?"
                )
            )
            fallback_params = (cursor_created_at, cursor_created_at, cursor_id, page_size + 1)
            rows = conn.execute(fallback_query, fallback_params).fetchall()
    return [_row_to_match(row, include_result=include_result) for row in rows]


def _get_screening_workflow_row(
    conn: sqlite3.Connection,
    screening_id: int,
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT
            s.id,
            s.public_id,
            s.workflow_id,
            s.public_workflow_id,
            s.workflow_state,
            s.status,
            s.result_json,
            r.status AS review_status
        FROM screening_jobs AS s
        LEFT JOIN screening_reviews AS r
            ON r.screening_id = s.id
        WHERE s.id = ? AND s.archived_at IS NULL
        """,
        (int(screening_id),),
    ).fetchone()


def _current_screening_workflow_state(row: sqlite3.Row | None) -> str:
    if row is None:
        return WORKFLOW_STATE_PENDING
    screening_result = _screening_result_from_value(_json_object(row["result_json"]))
    return map_screening_workflow_state(
        row["status"],
        screening_result=screening_result,
        review_status=row["review_status"] if "review_status" in row.keys() else None,
        stored_state=row["workflow_state"],
    )


def _enrich_screening_timeline_payload(
    *,
    conn: sqlite3.Connection,
    screening_id: int,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    resolved_payload = dict(payload if isinstance(payload, dict) else {})
    screening_row = _get_screening_workflow_row(conn, screening_id)
    if screening_row is None:
        return resolved_payload
    legacy_status = str(resolved_payload.get("status") or screening_row["status"] or "").strip().upper()
    workflow_state = map_screening_workflow_state(
        legacy_status,
        screening_result=_screening_result_from_value(resolved_payload),
        stored_state=resolved_payload.get("workflow_state") or screening_row["workflow_state"],
    )
    resolved_payload.setdefault("workflow_id", screening_row["workflow_id"])
    resolved_payload.setdefault(
        "public_workflow_id",
        screening_row["public_workflow_id"] or screening_row["public_id"],
    )
    resolved_payload.setdefault("workflow_state", workflow_state)
    return resolved_payload


def create_screening_job(
    job_id: int,
    candidate_id: str,
    idempotency_key: Optional[str] = None,
) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    public_id = build_public_id("scr")
    workflow_id = build_workflow_id()
    public_workflow_id = public_id
    workflow_state = WORKFLOW_STATE_PENDING
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO screening_jobs (
                public_id,
                workflow_id,
                public_workflow_id,
                job_id,
                candidate_id,
                status,
                workflow_state,
                stage,
                error,
                trace_id,
                result_json,
                idempotency_key,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                public_id,
                workflow_id,
                public_workflow_id,
                job_id,
                candidate_id,
                "QUEUED",
                workflow_state,
                "queued",
                None,
                None,
                None,
                idempotency_key,
                created_at,
            ),
        )
        conn.commit()
        screening_id = cursor.lastrowid

    return {
        "id": screening_id,
        "public_id": public_id,
        "screening_public_id": public_id,
        "workflow_id": workflow_id,
        "public_workflow_id": public_workflow_id,
        "job_id": job_id,
        "candidate_id": candidate_id,
        "status": "QUEUED",
        "workflow_state": workflow_state,
        "stage": "queued",
        "error": None,
        "trace_id": None,
        "result": None,
        "created_at": created_at,
        "started_at": None,
        "finished_at": None,
        "idempotency_key": idempotency_key,
        "archived_at": None,
    }


def get_screening_job(
    screening_id: int,
    include_result: bool = True,
    include_archived: bool = False,
) -> Optional[Dict[str, Any]]:
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    query = f"SELECT {columns} FROM screening_jobs WHERE id = ?"  # nosec B608
    if not include_archived:
        query += " AND archived_at IS NULL"
    with _connect() as conn:
        row = conn.execute(query, (screening_id,)).fetchone()
    return _row_to_screening(row, include_result=include_result) if row else None


def get_screening_job_by_public_id(
    public_id: str,
    include_result: bool = True,
    include_archived: bool = False,
) -> Optional[Dict[str, Any]]:
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    query = f"SELECT {columns} FROM screening_jobs WHERE public_id = ?"  # nosec B608
    if not include_archived:
        query += " AND archived_at IS NULL"
    with _connect() as conn:
        row = conn.execute(query, (public_id,)).fetchone()
    return _row_to_screening(row, include_result=include_result) if row else None


def list_latest_screenings_for_candidate_job_pairs(
    pairs: list[tuple[str, int]],
    *,
    include_result: bool = True,
    include_archived: bool = False,
) -> Dict[tuple[str, int], Dict[str, Any]]:
    if not pairs:
        return {}

    unique_pairs = sorted({(str(candidate_id), int(job_id)) for candidate_id, job_id in pairs})
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    conditions: list[str] = []
    params: list[Any] = []
    for candidate_id, job_id in unique_pairs:
        conditions.append("(candidate_id = ? AND job_id = ?)")
        params.extend([candidate_id, job_id])

    where_clause = " OR ".join(conditions)
    query = f"SELECT {columns} FROM screening_jobs WHERE ({where_clause})"  # nosec B608
    if not include_archived:
        query += " AND archived_at IS NULL"
    query += " ORDER BY created_at DESC, id DESC"

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()

    latest_by_pair: Dict[tuple[str, int], Dict[str, Any]] = {}
    for row in rows:
        payload = _row_to_screening(row, include_result=include_result)
        pair_key = (str(payload["candidate_id"]), int(payload["job_id"]))
        if pair_key not in latest_by_pair:
            latest_by_pair[pair_key] = payload
    return latest_by_pair


def get_screening_execution_context(screening_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT
                s.id AS screening_id,
                s.job_id AS screening_job_id,
                s.candidate_id AS screening_candidate_id,
                s.workflow_id AS screening_workflow_id,
                s.public_workflow_id AS screening_public_workflow_id,
                s.workflow_state AS screening_workflow_state,
                s.archived_at AS screening_archived_at,
                j.id AS job_id,
                j.title AS job_title,
                j.description AS job_description,
                j.mandatory_skills_json AS job_mandatory_skills_json,
                j.preferred_skills_json AS job_preferred_skills_json,
                j.structured_requirements_json AS job_structured_requirements_json,
                j.archived_at AS job_archived_at,
                c.candidate_id AS candidate_id,
                c.source_type AS candidate_source_type,
                c.extracted_text AS candidate_extracted_text,
                c.created_at AS candidate_created_at,
                c.updated_at AS candidate_updated_at,
                c.deleted_at AS candidate_deleted_at
            FROM screening_jobs AS s
            LEFT JOIN jobs AS j
                ON j.id = s.job_id
                AND j.archived_at IS NULL
            LEFT JOIN candidates AS c
                ON c.candidate_id = s.candidate_id
                AND c.deleted_at IS NULL
            WHERE s.id = ?
                AND s.archived_at IS NULL
            """,
            (screening_id,),
        ).fetchone()

    if not row:
        return None

    screening = {
        "id": int(row["screening_id"]),
        "job_id": int(row["screening_job_id"]),
        "candidate_id": str(row["screening_candidate_id"]),
        "workflow_id": str(row["screening_workflow_id"] or ""),
        "public_workflow_id": str(row["screening_public_workflow_id"] or ""),
        "workflow_state": str(row["screening_workflow_state"] or ""),
        "archived_at": row["screening_archived_at"],
    }

    job = None
    if row["job_id"] is not None:
        job = {
            "id": int(row["job_id"]),
            "title": row["job_title"],
            "description": row["job_description"],
            "mandatory_skills": json.loads(row["job_mandatory_skills_json"]),
            "preferred_skills": json.loads(row["job_preferred_skills_json"]),
            "structured_requirements": json.loads(row["job_structured_requirements_json"]),
        }

    candidate = None
    if row["candidate_id"] is not None:
        candidate = {
            "candidate_id": row["candidate_id"],
            "source_type": row["candidate_source_type"],
            "extracted_text": row["candidate_extracted_text"],
            "created_at": row["candidate_created_at"],
            "updated_at": row["candidate_updated_at"],
            "deleted_at": row["candidate_deleted_at"],
        }

    return {
        "screening": screening,
        "job": job,
        "candidate": candidate,
    }


def list_screening_jobs(limit: int = 50, include_result: bool = True) -> list[Dict[str, Any]]:
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    query = (
        f"SELECT {columns} FROM screening_jobs "  # nosec B608
        "WHERE archived_at IS NULL ORDER BY created_at DESC, id DESC LIMIT ?"
    )
    with _connect() as conn:
        rows = conn.execute(query, (limit,)).fetchall()
    return [_row_to_screening(row, include_result=include_result) for row in rows]


def count_screening_jobs(include_archived: bool = False) -> int:
    with _connect() as conn:
        if include_archived:
            row = conn.execute("SELECT COUNT(*) AS total FROM screening_jobs").fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM screening_jobs WHERE archived_at IS NULL"
            ).fetchone()
    return int(row["total"]) if row else 0


def list_screening_jobs_paginated(
    page: int,
    page_size: int,
    include_result: bool = True,
    include_archived: bool = False,
) -> list[Dict[str, Any]]:
    offset = (page - 1) * page_size
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    query = f"SELECT {columns} FROM screening_jobs"  # nosec B608
    if not include_archived:
        query += " WHERE archived_at IS NULL"
    query += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
    with _connect() as conn:
        rows = conn.execute(query, (page_size, offset)).fetchall()
    return [_row_to_screening(row, include_result=include_result) for row in rows]


def list_screening_jobs_keyset(
    page_size: int,
    cursor_created_at: str | None = None,
    cursor_id: int | None = None,
    include_result: bool = True,
    include_archived: bool = False,
) -> list[Dict[str, Any]]:
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    query = f"SELECT {columns} FROM screening_jobs"  # nosec B608
    filters: list[str] = []
    params: list[Any] = []
    if not include_archived:
        filters.append("archived_at IS NULL")
    use_row_value_cursor = (
        cursor_created_at is not None and cursor_id is not None and _row_value_keyset_enabled()
    )
    if cursor_created_at is not None and cursor_id is not None:
        if use_row_value_cursor:
            filters.append("(created_at, id) < (?, ?)")
            params.extend([cursor_created_at, cursor_id])
        else:
            filters.append("(created_at < ? OR (created_at = ? AND id < ?))")
            params.extend([cursor_created_at, cursor_created_at, cursor_id])
    if filters:
        query += " WHERE " + " AND ".join(filters)

    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(page_size + 1)

    with _connect() as conn:
        try:
            rows = conn.execute(query, tuple(params)).fetchall()
            if use_row_value_cursor:
                _mark_row_value_keyset_supported(True)
        except sqlite3.OperationalError as exc:
            if not (use_row_value_cursor and _should_fallback_to_non_row_value(exc)):
                raise
            _mark_row_value_keyset_supported(False)
            fallback_filters: list[str] = []
            if not include_archived:
                fallback_filters.append("archived_at IS NULL")
            fallback_filters.append("(created_at < ? OR (created_at = ? AND id < ?))")
            fallback_query = f"SELECT {columns} FROM screening_jobs "  # nosec B608
            fallback_query += "WHERE " + " AND ".join(fallback_filters)
            fallback_query += " ORDER BY created_at DESC, id DESC LIMIT ?"
            fallback_params = (cursor_created_at, cursor_created_at, cursor_id, page_size + 1)
            rows = conn.execute(fallback_query, fallback_params).fetchall()
    return [_row_to_screening(row, include_result=include_result) for row in rows]


def find_screening_by_idempotency_key(
    key: str,
    include_result: bool = True,
    include_archived: bool = True,
) -> Optional[Dict[str, Any]]:
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    query = f"SELECT {columns} FROM screening_jobs WHERE idempotency_key = ?"  # nosec B608
    if not include_archived:
        query += " AND archived_at IS NULL"
    with _connect() as conn:
        row = conn.execute(query, (key,)).fetchone()
    return _row_to_screening(row, include_result=include_result) if row else None


def archive_screening_job(
    screening_id: int,
    *,
    trigger: str = "manual",
    policy_key: str = "manual.screenings.archive",
    details: Dict[str, Any] | None = None,
) -> bool:
    archived_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        row = conn.execute(
            "SELECT archived_at FROM screening_jobs WHERE id = ?",
            (screening_id,),
        ).fetchone()
        if not row:
            return False
        if row["archived_at"]:
            return True
        cursor = conn.execute(
            "UPDATE screening_jobs SET archived_at = ? WHERE id = ? AND archived_at IS NULL",
            (archived_at, screening_id),
        )
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_ENTITY_ARCHIVED",
                policy_key=policy_key,
                artifact_class="screenings",
                action="archive",
                trigger=trigger,
                affected_count=1,
                details={
                    "entity_type": "screening",
                    "entity_id": int(screening_id),
                    "archived_at": archived_at,
                    **(details or {}),
                },
            )
        conn.commit()
        return cursor.rowcount > 0


def purge_screening_job(
    screening_id: int,
    *,
    trigger: str = "manual",
    policy_key: str = "manual.screenings.purge",
    details: Dict[str, Any] | None = None,
) -> bool:
    return (
        purge_screening_jobs_by_ids(
            [int(screening_id)],
            trigger=trigger,
            policy_key=policy_key,
            details=details,
        )
        > 0
    )


def purge_screening_jobs_by_ids(
    screening_ids: list[int],
    *,
    trigger: str = "manual",
    policy_key: str = "manual.screenings.purge",
    details: Dict[str, Any] | None = None,
) -> int:
    if not screening_ids:
        return 0
    unique_ids = sorted({int(value) for value in screening_ids})
    unique_placeholders = ",".join("?" for _ in unique_ids)
    review_id_query = f"SELECT id FROM screening_reviews WHERE screening_id IN ({unique_placeholders})"  # nosec
    review_query = f"DELETE FROM screening_reviews WHERE screening_id IN ({unique_placeholders})"  # nosec
    screening_query = f"DELETE FROM screening_jobs WHERE id IN ({unique_placeholders})"  # nosec
    with _connect() as conn:
        review_rows = conn.execute(
            review_id_query,
            tuple(unique_ids),
        ).fetchall()
        review_ids = [int(row["id"]) for row in review_rows]
        if review_ids:
            review_placeholders = ",".join("?" for _ in review_ids)
            conn.execute(
                f"DELETE FROM review_assignment_events WHERE review_id IN ({review_placeholders})",  # nosec
                tuple(review_ids),
            )
            conn.execute(
                f"DELETE FROM review_assignments WHERE review_id IN ({review_placeholders})",  # nosec
                tuple(review_ids),
            )
            conn.execute(
                f"DELETE FROM final_decisions WHERE review_id IN ({review_placeholders})",  # nosec
                tuple(review_ids),
            )
            conn.execute(
                f"DELETE FROM false_negative_feedback WHERE review_id IN ({review_placeholders})",  # nosec
                tuple(review_ids),
            )
            conn.execute(
                f"DELETE FROM review_requirement_labels WHERE review_id IN ({review_placeholders})",  # nosec
                tuple(review_ids),
            )
            conn.execute(
                f"DELETE FROM review_approvals WHERE review_id IN ({review_placeholders})",  # nosec
                tuple(review_ids),
            )
            conn.execute(
                f"DELETE FROM review_overrides WHERE review_id IN ({review_placeholders})",  # nosec
                tuple(review_ids),
            )
            conn.execute(
                f"DELETE FROM bias_incidents WHERE review_id IN ({review_placeholders})",  # nosec
                tuple(review_ids),
            )
        conn.execute(
            f"DELETE FROM recommendation_packages WHERE screening_id IN ({unique_placeholders})",  # nosec
            tuple(unique_ids),
        )
        conn.execute(
            f"DELETE FROM screening_timeline_events WHERE screening_id IN ({unique_placeholders})",  # nosec
            tuple(unique_ids),
        )
        conn.execute(review_query, tuple(unique_ids))
        cursor = conn.execute(screening_query, tuple(unique_ids))
        if cursor.rowcount > 0:
            _log_retention_action_conn(
                conn,
                event_type="RETENTION_ENTITY_PURGED",
                policy_key=policy_key,
                artifact_class="screenings",
                action="purge",
                trigger=trigger,
                affected_count=int(cursor.rowcount),
                details={
                    "entity_type": "screening",
                    "screening_ids": unique_ids,
                    "review_ids": review_ids,
                    **(details or {}),
                },
            )
        conn.commit()
        return int(cursor.rowcount)


def has_active_screenings_for_job(job_id: int) -> bool:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total FROM screening_jobs
            WHERE job_id = ?
                AND archived_at IS NULL
                AND status IN ('QUEUED', 'RUNNING')
            """,
            (job_id,),
        ).fetchone()
    return bool(row and int(row["total"]) > 0)


def has_any_screenings_for_job(job_id: int) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM screening_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    return bool(row and int(row["total"]) > 0)


def has_active_screenings_for_candidate(candidate_id: str) -> bool:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total FROM screening_jobs
            WHERE candidate_id = ?
                AND archived_at IS NULL
                AND status IN ('QUEUED', 'RUNNING')
            """,
            (candidate_id,),
        ).fetchone()
    return bool(row and int(row["total"]) > 0)


def has_any_screenings_for_candidate(candidate_id: str) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM screening_jobs WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
    return bool(row and int(row["total"]) > 0)


def list_screening_results_by_ids(screening_ids: list[int]) -> Dict[int, Dict[str, Any] | None]:
    if not screening_ids:
        return {}

    unique_ids = sorted({int(value) for value in screening_ids})
    placeholders = ",".join("?" for _ in unique_ids)
    # Placeholder count is derived from sanitized integer IDs.
    query = (
        "SELECT id, result_json FROM screening_jobs "
        f"WHERE id IN ({placeholders})"  # nosec
    )
    with _connect() as conn:
        rows = conn.execute(query, tuple(unique_ids)).fetchall()
    result: Dict[int, Dict[str, Any] | None] = {}
    for row in rows:
        payload = json.loads(row["result_json"]) if row["result_json"] else None
        result[int(row["id"])] = payload
    return result


def list_rankable_screenings_for_job(job_id: int) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                s.id,
                s.job_id,
                s.candidate_id,
                s.result_json,
                s.created_at,
                s.finished_at
            FROM screening_jobs AS s
            JOIN candidates AS c
                ON c.candidate_id = s.candidate_id
            WHERE s.job_id = ?
                AND s.archived_at IS NULL
                AND s.status = 'SUCCEEDED'
                AND s.result_json IS NOT NULL
                AND c.deleted_at IS NULL
            ORDER BY s.created_at DESC, s.id DESC
            """,
            (job_id,),
        ).fetchall()
    return [_row_to_rankable_screening(row) for row in rows]


def list_screening_results_since(*, since_created_at: str) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                id,
                job_id,
                candidate_id,
                result_json,
                created_at
            FROM screening_jobs
            WHERE archived_at IS NULL
                AND status = 'SUCCEEDED'
                AND result_json IS NOT NULL
                AND created_at >= ?
            ORDER BY created_at DESC, id DESC
            """,
            (since_created_at,),
        ).fetchall()
    output: list[Dict[str, Any]] = []
    for row in rows:
        payload = json.loads(row["result_json"]) if row["result_json"] else {}
        output.append(
            {
                "id": int(row["id"]),
                "job_id": int(row["job_id"]),
                "candidate_id": str(row["candidate_id"]),
                "result": payload,
                "created_at": str(row["created_at"]),
            }
        )
    return output


def get_rankable_screenings_watermark(job_id: int) -> Dict[str, Any]:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS screening_count,
                COUNT(DISTINCT s.candidate_id) AS candidate_count,
                COALESCE(MAX(s.id), 0) AS max_screening_id,
                COALESCE(MAX(s.created_at), '') AS max_created_at,
                COALESCE(MAX(COALESCE(s.finished_at, '')), '') AS max_finished_at
            FROM screening_jobs AS s
            JOIN candidates AS c
                ON c.candidate_id = s.candidate_id
            WHERE s.job_id = ?
                AND s.archived_at IS NULL
                AND s.status = 'SUCCEEDED'
                AND s.result_json IS NOT NULL
                AND c.deleted_at IS NULL
            """,
            (job_id,),
        ).fetchone()

    if not row:
        payload = {
            "screening_count": 0,
            "candidate_count": 0,
            "max_screening_id": 0,
            "max_created_at": "",
            "max_finished_at": "",
        }
    else:
        payload = {
            "screening_count": int(row["screening_count"]),
            "candidate_count": int(row["candidate_count"]),
            "max_screening_id": int(row["max_screening_id"]),
            "max_created_at": row["max_created_at"] or "",
            "max_finished_at": row["max_finished_at"] or "",
        }
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    payload["watermark"] = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return payload


def set_screening_job_running(screening_id: int, trace_id: str) -> None:
    started_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            current_row = _get_screening_workflow_row(conn, screening_id)
            next_workflow_state = assert_workflow_transition(
                _current_screening_workflow_state(current_row),
                WORKFLOW_STATE_IN_PROGRESS,
            )
            conn.execute(
                """
                UPDATE screening_jobs
                SET status = ?, workflow_state = ?, stage = ?, trace_id = ?, started_at = ?
                WHERE id = ? AND archived_at IS NULL
                """,
                ("RUNNING", next_workflow_state, "running", trace_id, started_at, screening_id),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


def update_screening_job_stage(screening_id: int, stage: str) -> None:
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE screening_jobs SET stage = ? WHERE id = ? AND archived_at IS NULL AND stage <> ?",
            (stage, screening_id, stage),
        )
        if cursor.rowcount > 0:
            conn.commit()


def set_screening_job_workflow_state(screening_id: int, workflow_state: str) -> None:
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            current_row = _get_screening_workflow_row(conn, screening_id)
            next_workflow_state = assert_workflow_transition(
                _current_screening_workflow_state(current_row),
                workflow_state,
            )
            conn.execute(
                """
                UPDATE screening_jobs
                SET workflow_state = ?
                WHERE id = ? AND archived_at IS NULL
                """,
                (next_workflow_state, screening_id),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


def set_screening_job_result(screening_id: int, result: Dict[str, Any], trace_id: str) -> None:
    finished_at = datetime.now(timezone.utc).isoformat()
    screening_result = _screening_result_from_value(result)
    next_workflow_state = map_screening_workflow_state("SUCCEEDED", screening_result=screening_result)
    stored_result = (
        _compact_screening_job_result(result, trace_id)
        if _screening_compact_result_mode_enabled()
        else result
    )
    with _connect() as conn:
        current_row = _get_screening_workflow_row(conn, screening_id)
        current_state = _current_screening_workflow_state(current_row)
        # S8: Ensure we go through IN_PROGRESS before completing
        if current_state == WORKFLOW_STATE_PENDING:
            assert_workflow_transition(current_state, WORKFLOW_STATE_IN_PROGRESS)
            conn.execute(
                "UPDATE screening_jobs SET workflow_state = ? WHERE id = ? AND archived_at IS NULL",
                (WORKFLOW_STATE_IN_PROGRESS, screening_id),
            )
            current_state = WORKFLOW_STATE_IN_PROGRESS
        next_workflow_state = assert_workflow_transition(
            current_state,
            next_workflow_state,
        )
        conn.execute(
            """
            UPDATE screening_jobs
            SET status = ?, workflow_state = ?, stage = ?, result_json = ?, trace_id = ?, finished_at = ?, error = NULL
            WHERE id = ? AND archived_at IS NULL
            """,
            (
                "SUCCEEDED",
                next_workflow_state,
                "completed",
                json.dumps(stored_result, ensure_ascii=True),
                trace_id,
                finished_at,
                screening_id,
            ),
        )
        conn.commit()


def set_screening_job_failed(screening_id: int, error: str) -> None:
    finished_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        current_row = _get_screening_workflow_row(conn, screening_id)
        next_workflow_state = assert_workflow_transition(
            _current_screening_workflow_state(current_row),
            WORKFLOW_STATE_FAILED,
        )
        conn.execute(
            """
            UPDATE screening_jobs
            SET status = ?, workflow_state = ?, stage = ?, error = ?, finished_at = ?
            WHERE id = ? AND archived_at IS NULL
            """,
            ("FAILED", next_workflow_state, "failed", error, finished_at, screening_id),
        )
        conn.commit()


def latest_screening_timeline_seq(screening_id: int) -> int:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT COALESCE(MAX(seq), 0) AS latest_seq
            FROM screening_timeline_events
            WHERE screening_id = ?
            """,
            (int(screening_id),),
        ).fetchone()
    return int(row["latest_seq"]) if row else 0


def append_screening_timeline_event(
    *,
    screening_id: int,
    phase: str,
    event_type: str,
    payload: Dict[str, Any],
    agent_id: str | None = None,
    target_agent: str | None = None,
    visibility: str = "STRUCTURED",
    raw_ciphertext: str | None = None,
    created_at: str | None = None,
) -> Dict[str, Any]:
    now = created_at or _utc_now_iso()
    resolved_visibility = str(visibility or "STRUCTURED").strip().upper()
    if resolved_visibility not in {"STRUCTURED", "RESTRICTED"}:
        resolved_visibility = "STRUCTURED"

    with _connect() as conn:
        resolved_payload = _enrich_screening_timeline_payload(
            conn=conn,
            screening_id=int(screening_id),
            payload=payload,
        )
        event_provenance = _timeline_event_provenance(resolved_payload)
        reason_codes = _string_list(
            event_provenance.get("reason_codes") or resolved_payload.get("reason_codes")
        )
        row: sqlite3.Row | None = None
        last_error: Exception | None = None
        write_retries = 0
        for _attempt in range(6):
            try:
                conn.execute("BEGIN IMMEDIATE")
                current_row = conn.execute(
                    """
                    SELECT COALESCE(MAX(seq), 0) AS latest_seq
                    FROM screening_timeline_events
                    WHERE screening_id = ?
                    """,
                    (int(screening_id),),
                ).fetchone()
                next_seq = int(current_row["latest_seq"]) + 1 if current_row else 1
                cursor = conn.execute(
                    """
                    INSERT INTO screening_timeline_events (
                        screening_id,
                        seq,
                        phase,
                        event_type,
                        agent_id,
                        target_agent,
                        visibility,
                        payload_json,
                        reason_codes_json,
                        provenance_json,
                        raw_ciphertext,
                        created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(screening_id),
                        int(next_seq),
                        str(phase or "").strip()[:80] or "unknown",
                        str(event_type or "").strip()[:120] or "event",
                        (str(agent_id).strip()[:80] if agent_id else None),
                        (str(target_agent).strip()[:80] if target_agent else None),
                        resolved_visibility,
                        json.dumps(resolved_payload, ensure_ascii=True),
                        json.dumps(reason_codes, ensure_ascii=True),
                        json.dumps(event_provenance, ensure_ascii=True),
                        (str(raw_ciphertext) if raw_ciphertext else None),
                        str(now),
                    ),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM screening_timeline_events WHERE id = ?",
                    (int(cursor.lastrowid),),
                ).fetchone()
                write_retries = int(_attempt)
                break
            except sqlite3.IntegrityError as exc:
                conn.rollback()
                last_error = exc
                continue
            except Exception:
                conn.rollback()
                raise
        if row is None and last_error is not None:
            raise last_error
    if not row:
        raise RuntimeError("Failed to persist screening timeline event")
    payload = _row_to_screening_timeline_event(row)
    payload["write_retries"] = int(write_retries)
    return payload


def list_screening_timeline_events(
    *,
    screening_id: int,
    after_seq: int = 0,
    limit: int = 200,
    visibility_scope: str = TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL,
) -> list[Dict[str, Any]]:
    resolved_limit = max(1, min(int(limit), 1000))
    resolved_scope = _normalize_timeline_visibility_scope(visibility_scope)
    params: list[Any] = [int(screening_id), int(after_seq)]
    query = """
        SELECT *
        FROM screening_timeline_events
        WHERE screening_id = ? AND seq > ?
    """
    if resolved_scope == TIMELINE_VISIBILITY_SCOPE_HIRING_TEAM_LIMITED:
        query += " AND visibility = 'STRUCTURED'"
    elif resolved_scope == TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE:
        candidate_safe_types = sorted(TIMELINE_CANDIDATE_SAFE_EVENT_TYPES)
        placeholders = ", ".join("?" for _ in candidate_safe_types)
        query += f" AND visibility = 'STRUCTURED' AND event_type IN ({placeholders})"
        params.extend(candidate_safe_types)
    query += """
        ORDER BY seq ASC
        LIMIT ?
    """
    params.append(resolved_limit)
    with _connect() as conn:
        rows = conn.execute(
            query,
            tuple(params),
        ).fetchall()
    return [_row_to_screening_timeline_event(row) for row in rows]


def create_review_case_if_needed(screening_id: int, screening_result: Dict[str, Any]) -> Dict[str, Any] | None:
    # Keep this check centralized to avoid duplicate review-case creation logic.
    ai_action = str(screening_result.get("action", "")).upper()
    should_escalate = bool(screening_result.get("should_escalate", False))
    if ai_action != "ESCALATE" and not should_escalate:
        return None

    fairness_flags = (
        screening_result.get("reasoning_trace", {})
        .get("fairness_review", {})
        .get("fairness_audit", {})
        .get("flags", [])
    )
    if not isinstance(fairness_flags, list):
        fairness_flags = []

    ai_score_raw = screening_result.get("score")
    ai_score = None
    if isinstance(ai_score_raw, (int, float)):
        ai_score = float(ai_score_raw)

    screening_job = get_screening_job(screening_id)
    if not screening_job:
        return None

    candidate_id = str(screening_job.get("candidate_id") or screening_result.get("candidate_id") or "")
    if not candidate_id:
        return None

    created_at = datetime.now(timezone.utc).isoformat()
    review_metadata = _review_operating_metadata(
        screening_result=screening_result,
        created_at=created_at,
        review_status="OPEN",
    )
    public_id = build_public_id("rev")
    with _connect() as conn:
        try:
            current_row = _get_screening_workflow_row(conn, screening_id)
            next_workflow_state = assert_workflow_transition(
                _current_screening_workflow_state(current_row),
                WORKFLOW_STATE_ESCALATED,
            )
            conn.execute(
                """
                INSERT INTO screening_reviews (
                    public_id,
                    screening_id,
                    job_id,
                    candidate_id,
                    ai_action,
                    ai_score,
                    fairness_flags_json,
                    escalation_category,
                    escalation_reason_code,
                    escalation_decision_path_json,
                    original_decision_json,
                    escalation_sla_json,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    public_id,
                    screening_id,
                    int(screening_job["job_id"]),
                    candidate_id,
                    ai_action or "ESCALATE",
                    ai_score,
                    json.dumps(fairness_flags, ensure_ascii=True),
                    review_metadata["category"],
                    review_metadata["reason_code"],
                    json.dumps(review_metadata["decision_path"], ensure_ascii=True),
                    json.dumps(review_metadata["original_decision"], ensure_ascii=True),
                    json.dumps(review_metadata["sla"], ensure_ascii=True),
                    "OPEN",
                    created_at,
                    created_at,
                ),
            )
            conn.execute(
                """
                UPDATE screening_jobs
                SET workflow_state = ?
                WHERE id = ? AND archived_at IS NULL
                """,
                (next_workflow_state, screening_id),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            current_row = _get_screening_workflow_row(conn, screening_id)
            next_workflow_state = assert_workflow_transition(
                _current_screening_workflow_state(current_row),
                WORKFLOW_STATE_ESCALATED,
            )
            conn.execute(
                """
                UPDATE screening_jobs
                SET workflow_state = ?
                WHERE id = ? AND archived_at IS NULL
                """,
                (next_workflow_state, screening_id),
            )
            conn.execute(
                """
                UPDATE screening_reviews
                SET ai_action = ?,
                    ai_score = ?,
                    fairness_flags_json = ?,
                    escalation_category = ?,
                    escalation_reason_code = ?,
                    escalation_decision_path_json = ?,
                    original_decision_json = ?,
                    escalation_sla_json = ?,
                    updated_at = ?
                WHERE screening_id = ?
                """,
                (
                    ai_action or "ESCALATE",
                    ai_score,
                    json.dumps(fairness_flags, ensure_ascii=True),
                    review_metadata["category"],
                    review_metadata["reason_code"],
                    json.dumps(review_metadata["decision_path"], ensure_ascii=True),
                    json.dumps(review_metadata["original_decision"], ensure_ascii=True),
                    json.dumps(review_metadata["sla"], ensure_ascii=True),
                    created_at,
                    screening_id,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM screening_reviews WHERE screening_id = ?",
                (screening_id,),
            ).fetchone()
            return _row_to_review(row) if row else None

        row = conn.execute(
            "SELECT * FROM screening_reviews WHERE screening_id = ?",
            (screening_id,),
        ).fetchone()
    return _row_to_review(row) if row else None


def get_review(review_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM screening_reviews WHERE id = ?",
            (review_id,),
        ).fetchone()
    return _row_to_review(row) if row else None


def get_review_by_public_id(review_public_id: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM screening_reviews WHERE public_id = ?",
            (review_public_id,),
        ).fetchone()
    return _row_to_review(row) if row else None


def get_review_by_screening_id(screening_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM screening_reviews WHERE screening_id = ?",
            (screening_id,),
        ).fetchone()
    return _row_to_review(row) if row else None


def list_reviews_by_screening_ids(screening_ids: list[int]) -> Dict[int, Dict[str, Any]]:
    if not screening_ids:
        return {}

    unique_ids = sorted({int(value) for value in screening_ids})
    placeholders = ",".join("?" for _ in unique_ids)
    # Placeholder count is derived from sanitized integer IDs.
    query = f"SELECT * FROM screening_reviews WHERE screening_id IN ({placeholders})"  # nosec
    with _connect() as conn:
        rows = conn.execute(query, tuple(unique_ids)).fetchall()
    result: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        review = _row_to_review(row)
        result[int(review["screening_id"])] = review
    return result


def upsert_review_requirement_label(
    *,
    review_id: int,
    requirement_skill: str,
    label: str,
    note: str,
    actor_user_id: int,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO review_requirement_labels (
                review_id,
                requirement_skill,
                label,
                note,
                actor_user_id,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(review_id, requirement_skill) DO UPDATE SET
                label = excluded.label,
                note = excluded.note,
                actor_user_id = excluded.actor_user_id,
                updated_at = excluded.updated_at
            """,
            (
                int(review_id),
                str(requirement_skill),
                str(label),
                str(note),
                int(actor_user_id),
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM review_requirement_labels WHERE review_id = ? AND requirement_skill = ?",
            (int(review_id), str(requirement_skill)),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to upsert review requirement label")
    return _row_to_review_requirement_label(row)


def list_review_requirement_labels(review_id: int) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM review_requirement_labels
            WHERE review_id = ?
            ORDER BY updated_at DESC, id DESC
            """,
            (int(review_id),),
        ).fetchall()
    return [_row_to_review_requirement_label(row) for row in rows]


def list_review_requirement_labels_by_review_ids(review_ids: list[int]) -> Dict[int, list[Dict[str, Any]]]:
    if not review_ids:
        return {}
    unique_ids = sorted({int(value) for value in review_ids})
    placeholders = ",".join("?" for _ in unique_ids)
    query = (
        "SELECT * FROM review_requirement_labels "
        f"WHERE review_id IN ({placeholders}) ORDER BY updated_at DESC, id DESC"  # nosec
    )
    with _connect() as conn:
        rows = conn.execute(query, tuple(unique_ids)).fetchall()
    grouped: Dict[int, list[Dict[str, Any]]] = {review_id: [] for review_id in unique_ids}
    for row in rows:
        payload = _row_to_review_requirement_label(row)
        grouped[int(payload["review_id"])].append(payload)
    return grouped


def get_review_assignment(review_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT
                ra.*,
                assignee.email AS assignee_email,
                assigner.email AS assigned_by_email
            FROM review_assignments AS ra
            JOIN users AS assignee ON assignee.id = ra.assignee_user_id
            JOIN users AS assigner ON assigner.id = ra.assigned_by_user_id
            WHERE ra.review_id = ?
            """,
            (review_id,),
        ).fetchone()
    return _row_to_review_assignment(row) if row else None


def list_review_assignments_by_review_ids(review_ids: list[int]) -> Dict[int, Dict[str, Any]]:
    if not review_ids:
        return {}
    unique_ids = sorted({int(value) for value in review_ids if int(value) > 0})
    if not unique_ids:
        return {}

    placeholders = ",".join("?" for _ in unique_ids)
    query = (
        "SELECT ra.*, assignee.email AS assignee_email, assigner.email AS assigned_by_email "  # nosec B608
        "FROM review_assignments AS ra "
        "JOIN users AS assignee ON assignee.id = ra.assignee_user_id "
        "JOIN users AS assigner ON assigner.id = ra.assigned_by_user_id "
        f"WHERE ra.review_id IN ({placeholders})"
    )  # nosec
    with _connect() as conn:
        rows = conn.execute(query, tuple(unique_ids)).fetchall()

    result: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        assignment = _row_to_review_assignment(row)
        result[int(assignment["review_id"])] = assignment
    return result


def list_review_assignment_events(review_id: int, limit: int = 20) -> list[Dict[str, Any]]:
    resolved_limit = max(1, min(limit, 100))
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                e.*,
                actor.email AS actor_email,
                prev.email AS previous_assignee_email,
                next.email AS assignee_email
            FROM review_assignment_events AS e
            JOIN users AS actor ON actor.id = e.actor_user_id
            LEFT JOIN users AS prev ON prev.id = e.previous_assignee_user_id
            LEFT JOIN users AS next ON next.id = e.assignee_user_id
            WHERE e.review_id = ?
            ORDER BY e.created_at DESC, e.id DESC
            LIMIT ?
            """,
            (review_id, resolved_limit),
        ).fetchall()
    return [_row_to_review_assignment_event(row) for row in rows]


def assign_review(
    review_id: int,
    assignee_user_id: int,
    actor_user_id: int,
    note: str,
    *,
    expected_updated_at: str | None = None,
) -> Dict[str, Any] | None:
    now = _utc_now_iso()
    with _connect() as conn:
        review = conn.execute(
            "SELECT id, status FROM screening_reviews WHERE id = ?",
            (review_id,),
        ).fetchone()
        if not review:
            return None

        existing = conn.execute(
            "SELECT * FROM review_assignments WHERE review_id = ?",
            (review_id,),
        ).fetchone()
        previous_assignee = int(existing["assignee_user_id"]) if existing else None

        if existing:
            if expected_updated_at is None:
                raise ValueError("ASSIGNMENT_VERSION_REQUIRED")
            cursor = conn.execute(
                """
                UPDATE review_assignments
                SET assignee_user_id = ?,
                    assigned_by_user_id = ?,
                    assignment_note = ?,
                    updated_at = ?
                WHERE review_id = ?
                  AND updated_at = ?
                """,
                (assignee_user_id, actor_user_id, note, now, review_id, expected_updated_at),
            )
            if cursor.rowcount == 0:
                raise ValueError("ASSIGNMENT_CONFLICT")
            action = "REASSIGNED"
        else:
            if expected_updated_at is not None:
                raise ValueError("ASSIGNMENT_CONFLICT")
            try:
                conn.execute(
                    """
                    INSERT INTO review_assignments (
                        review_id,
                        assignee_user_id,
                        assigned_by_user_id,
                        assignment_note,
                        created_at,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (review_id, assignee_user_id, actor_user_id, note, now, now),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("ASSIGNMENT_CONFLICT") from exc
            action = "ASSIGNED"

        conn.execute(
            """
            INSERT INTO review_assignment_events (
                review_id,
                action,
                actor_user_id,
                previous_assignee_user_id,
                assignee_user_id,
                note,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                review_id,
                action,
                actor_user_id,
                previous_assignee,
                assignee_user_id,
                note,
                now,
            ),
        )
        conn.commit()

        row = conn.execute(
            """
            SELECT
                ra.*,
                assignee.email AS assignee_email,
                assigner.email AS assigned_by_email
            FROM review_assignments AS ra
            JOIN users AS assignee ON assignee.id = ra.assignee_user_id
            JOIN users AS assigner ON assigner.id = ra.assigned_by_user_id
            WHERE ra.review_id = ?
            """,
            (review_id,),
        ).fetchone()
    return _row_to_review_assignment(row) if row else None


def _build_final_decision_filters(
    *,
    job_id: int | None = None,
    candidate_id: str | None = None,
    final_action: str | None = None,
    decided_by_user_id: int | None = None,
    created_at_from: str | None = None,
    created_at_to_exclusive: str | None = None,
) -> tuple[list[str], list[Any]]:
    filters: list[str] = []
    params: list[Any] = []
    if job_id is not None:
        filters.append("fd.job_id = ?")
        params.append(job_id)
    if candidate_id:
        filters.append("fd.candidate_id = ?")
        params.append(candidate_id)
    if final_action:
        filters.append("fd.final_action = ?")
        params.append(final_action)
    if decided_by_user_id is not None:
        filters.append("fd.decided_by_user_id = ?")
        params.append(decided_by_user_id)
    if created_at_from:
        filters.append("fd.created_at >= ?")
        params.append(created_at_from)
    if created_at_to_exclusive:
        filters.append("fd.created_at < ?")
        params.append(created_at_to_exclusive)
    return filters, params


def count_final_decisions(
    *,
    job_id: int | None = None,
    candidate_id: str | None = None,
    final_action: str | None = None,
    decided_by_user_id: int | None = None,
    created_at_from: str | None = None,
    created_at_to_exclusive: str | None = None,
) -> int:
    filters, params = _build_final_decision_filters(
        job_id=job_id,
        candidate_id=candidate_id,
        final_action=final_action,
        decided_by_user_id=decided_by_user_id,
        created_at_from=created_at_from,
        created_at_to_exclusive=created_at_to_exclusive,
    )
    query = "SELECT COUNT(*) AS total FROM final_decisions AS fd"
    if filters:
        query += " WHERE " + " AND ".join(filters)
    with _connect() as conn:
        row = conn.execute(query, tuple(params)).fetchone()
    return int(row["total"]) if row else 0


def list_final_decisions_paginated(
    page: int,
    page_size: int,
    *,
    job_id: int | None = None,
    candidate_id: str | None = None,
    final_action: str | None = None,
    decided_by_user_id: int | None = None,
    created_at_from: str | None = None,
    created_at_to_exclusive: str | None = None,
    sort_order: str = "desc",
) -> list[Dict[str, Any]]:
    filters, params = _build_final_decision_filters(
        job_id=job_id,
        candidate_id=candidate_id,
        final_action=final_action,
        decided_by_user_id=decided_by_user_id,
        created_at_from=created_at_from,
        created_at_to_exclusive=created_at_to_exclusive,
    )
    order_clause = "ASC" if sort_order.lower() == "asc" else "DESC"
    query = (
        """
        SELECT
            fd.*,
            actor.email AS decided_by_email
        FROM final_decisions AS fd
        JOIN users AS actor ON actor.id = fd.decided_by_user_id
        """
    )
    if filters:
        query += " WHERE " + " AND ".join(filters)
    query += f" ORDER BY fd.created_at {order_clause}, fd.id {order_clause} LIMIT ? OFFSET ?"
    offset = (page - 1) * page_size
    params.extend([page_size, offset])
    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_final_decision(row) for row in rows]


def get_final_decision_by_review_id(review_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT
                fd.*,
                actor.email AS decided_by_email
            FROM final_decisions AS fd
            JOIN users AS actor ON actor.id = fd.decided_by_user_id
            WHERE fd.review_id = ?
            """,
            (review_id,),
        ).fetchone()
    return _row_to_final_decision(row) if row else None


def list_final_decisions_by_review_ids(review_ids: list[int]) -> Dict[int, Dict[str, Any]]:
    if not review_ids:
        return {}
    unique_ids = sorted({int(value) for value in review_ids if int(value) > 0})
    if not unique_ids:
        return {}
    placeholders = ",".join("?" for _ in unique_ids)
    query = (
        "SELECT fd.*, actor.email AS decided_by_email "  # nosec B608
        "FROM final_decisions AS fd "
        "JOIN users AS actor ON actor.id = fd.decided_by_user_id "
        f"WHERE fd.review_id IN ({placeholders})"
    )  # nosec
    with _connect() as conn:
        rows = conn.execute(query, tuple(unique_ids)).fetchall()

    result: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        decision = _row_to_final_decision(row)
        result[int(decision["review_id"])] = decision
    return result


def get_ranking_snapshot(
    *,
    job_id: int,
    limit_value: int,
    algorithm_version: str,
    config_fingerprint: str,
    input_hash: str,
) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM ranking_snapshots
            WHERE job_id = ?
                AND limit_value = ?
                AND algorithm_version = ?
                AND config_fingerprint = ?
                AND input_hash = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (job_id, limit_value, algorithm_version, config_fingerprint, input_hash),
        ).fetchone()
    return _row_to_ranking_snapshot(row) if row else None


def get_ranking_snapshot_by_watermark(
    *,
    job_id: int,
    limit_value: int,
    algorithm_version: str,
    config_fingerprint: str,
    watermark: str,
) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM ranking_snapshots
            WHERE job_id = ?
                AND limit_value = ?
                AND algorithm_version = ?
                AND config_fingerprint = ?
                AND watermark = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (job_id, limit_value, algorithm_version, config_fingerprint, watermark),
        ).fetchone()
    return _row_to_ranking_snapshot(row) if row else None


def create_ranking_snapshot(
    *,
    job_id: int,
    limit_value: int,
    algorithm_version: str,
    config_fingerprint: str,
    watermark: str,
    input_hash: str,
    candidate_count: int,
    result: Dict[str, Any],
    created_by_user_id: int | None,
) -> Dict[str, Any]:
    created_at = _utc_now_iso()
    with _connect() as conn:
        try:
            cursor = conn.execute(
                """
                INSERT INTO ranking_snapshots (
                    job_id,
                    limit_value,
                    algorithm_version,
                    config_fingerprint,
                    watermark,
                    input_hash,
                    candidate_count,
                    result_json,
                    created_by_user_id,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    limit_value,
                    algorithm_version,
                    config_fingerprint,
                    watermark,
                    input_hash,
                    candidate_count,
                    json.dumps(result, ensure_ascii=True),
                    created_by_user_id,
                    created_at,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM ranking_snapshots WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
            if row:
                return _row_to_ranking_snapshot(row)
        except sqlite3.IntegrityError:
            row = conn.execute(
                """
                SELECT *
                FROM ranking_snapshots
                WHERE job_id = ?
                    AND limit_value = ?
                    AND algorithm_version = ?
                    AND config_fingerprint = ?
                    AND input_hash = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (job_id, limit_value, algorithm_version, config_fingerprint, input_hash),
            ).fetchone()
            if row:
                return _row_to_ranking_snapshot(row)

    raise RuntimeError("Failed to create ranking snapshot record.")


def create_final_decision(
    *,
    review_id: int,
    screening_id: int,
    job_id: int,
    candidate_id: str,
    final_action: str,
    final_reason: str,
    final_summary: str,
    provenance: Dict[str, Any],
    decided_by_user_id: int,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        screening_row = conn.execute(
            """
            SELECT id, public_id, workflow_id, public_workflow_id, workflow_state, status, stage, trace_id,
                   started_at, finished_at, result_json
            FROM screening_jobs
            WHERE id = ?
            """,
            (int(screening_id),),
        ).fetchone()
        screening_payload = _json_object(screening_row["result_json"]) if screening_row else {}
        workflow_provenance = _screening_workflow_provenance(
            screening_row=screening_row,
            result=screening_payload,
            trace_id=str(screening_row["trace_id"] if screening_row else "") or None,
            recorded_at=now,
        )
        review_row = conn.execute(
            "SELECT * FROM screening_reviews WHERE id = ?",
            (int(review_id),),
        ).fetchone()
        review_record = _row_to_review(review_row) if review_row else {}
        package_row = conn.execute(
            """
            SELECT *
            FROM recommendation_packages
            WHERE review_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (int(review_id),),
        ).fetchone()
        approval_rows = conn.execute(
            """
            SELECT
                ra.*,
                u.email AS admin_email
            FROM review_approvals AS ra
            JOIN users AS u ON u.id = ra.admin_user_id
            WHERE ra.review_id = ?
            ORDER BY ra.level ASC, ra.created_at ASC, ra.id ASC
            """,
            (int(review_id),),
        ).fetchall()
        assignment_event_rows = conn.execute(
            """
            SELECT
                e.*,
                actor.email AS actor_email,
                prev.email AS previous_assignee_email,
                next.email AS assignee_email
            FROM review_assignment_events AS e
            JOIN users AS actor ON actor.id = e.actor_user_id
            LEFT JOIN users AS prev ON prev.id = e.previous_assignee_user_id
            LEFT JOIN users AS next ON next.id = e.assignee_user_id
            WHERE e.review_id = ?
            ORDER BY e.created_at ASC, e.id ASC
            """,
            (int(review_id),),
        ).fetchall()
        assignment_row = conn.execute(
            """
            SELECT review_id, assignee_user_id, assigned_by_user_id, assignment_note, created_at, updated_at
            FROM review_assignments
            WHERE review_id = ?
            """,
            (int(review_id),),
        ).fetchone()
        override_rows = conn.execute(
            """
            SELECT
                ro.*,
                u.email AS actor_email
            FROM review_overrides AS ro
            JOIN users AS u ON u.id = ro.actor_user_id
            WHERE ro.review_id = ?
            ORDER BY ro.created_at DESC, ro.id DESC
            """,
            (int(review_id),),
        ).fetchall()
        resolved_provenance = dict(provenance if isinstance(provenance, dict) else {})
        resolved_provenance.setdefault("workflow", workflow_provenance)
        if package_row:
            package_record = _row_to_recommendation_package(package_row)
            package_payload = _mapping(package_record.get("package"))
            package_timeline_events = package_payload.get("timeline_events")
            resolved_provenance.setdefault(
                "recommendation_package",
                {
                    "package_id": str(package_record.get("package_id") or ""),
                    "sse_version": str(package_record.get("sse_version") or ""),
                    "verification_status": str(package_record.get("verification_status") or ""),
                    "verification_errors": list(package_record.get("verification_errors") or []),
                    "verifier_refs": _string_list(
                        package_payload.get("verifier_refs"),
                        max_items=24,
                        max_length=120,
                    ),
                    "timeline_events": [
                        dict(item)
                        for item in package_timeline_events
                        if isinstance(item, dict)
                    ]
                    if isinstance(package_timeline_events, list)
                    else [],
                },
            )
        if assignment_row:
            resolved_provenance.setdefault(
                "review_assignment",
                {
                    "review_id": int(assignment_row["review_id"]),
                    "assignee_user_id": int(assignment_row["assignee_user_id"]),
                    "assigned_by_user_id": int(assignment_row["assigned_by_user_id"]),
                    "assignment_note": str(assignment_row["assignment_note"] or ""),
                    "created_at": str(assignment_row["created_at"] or ""),
                    "updated_at": str(assignment_row["updated_at"] or ""),
                },
            )
        approvals = [_row_to_review_approval(row) for row in approval_rows]
        assignment_events = [_row_to_review_assignment_event(row) for row in assignment_event_rows]
        if approvals:
            resolved_provenance["review_approvals"] = approvals
        if assignment_events:
            resolved_provenance["assignment_events"] = assignment_events
        overrides = [_row_to_review_override(row) for row in override_rows]
        if override_rows:
            resolved_provenance["review_overrides"] = overrides
        original_decision = _mapping(review_record.get("original_decision"))
        original_action = str(original_decision.get("action") or review_record.get("ai_action") or "").strip().upper()
        resolved_provenance.setdefault("original_decision", original_decision)
        resolved_provenance.setdefault(
            "escalation",
            {
                "category": str(review_record.get("escalation_category") or ""),
                "reason_code": str(review_record.get("escalation_reason_code") or ""),
                "decision_path": list(review_record.get("escalation_decision_path") or []),
                "sla": _mapping(review_record.get("escalation_sla")),
            },
        )
        resolved_provenance["decision_delta"] = {
            "original_action": original_action or None,
            "final_action": str(final_action or "").strip().upper(),
            "changed": bool(original_action and str(final_action or "").strip().upper() != original_action),
            "finalized_at": now,
        }
        finalization_action = {
            "action_type": "FINALIZE",
            "source": "final_decision",
            "actor_user_id": int(decided_by_user_id),
            "created_at": now,
            "note": str(final_reason or ""),
            "final_action": str(final_action or "").strip().upper(),
            "final_summary": str(final_summary or ""),
        }
        resolved_provenance["reviewer_actions"] = _reviewer_action_history(
            assignment_events=assignment_events,
            approvals=approvals,
            overrides=overrides,
            finalization=finalization_action,
        )
        resolved_provenance["reviewer_obligations"] = _reviewer_obligations_for_finalization(
            review=review_record,
            approvals=approvals,
            overrides=overrides,
            final_action=str(final_action or "").strip().upper(),
            final_reason=str(final_reason or ""),
            final_summary=str(final_summary or ""),
        )
        cursor = conn.execute(
            """
            INSERT INTO final_decisions (
                review_id,
                screening_id,
                job_id,
                candidate_id,
                final_action,
                final_reason,
                final_summary,
                provenance_json,
                decided_by_user_id,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                review_id,
                screening_id,
                job_id,
                candidate_id,
                final_action,
                final_reason,
                final_summary,
                json.dumps(resolved_provenance, ensure_ascii=True),
                decided_by_user_id,
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT
                fd.*,
                actor.email AS decided_by_email
            FROM final_decisions AS fd
            JOIN users AS actor ON actor.id = fd.decided_by_user_id
            WHERE fd.id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create final decision record.")
    return _row_to_final_decision(row)


def create_recommendation_package(
    *,
    package_id: str,
    review_id: int,
    screening_id: int,
    job_id: int,
    candidate_id: str,
    sse_version: str,
    package: Dict[str, Any],
    verification_status: str,
    verification_errors: list[str],
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        screening_row = conn.execute(
            """
            SELECT id, public_id, workflow_id, public_workflow_id, workflow_state, status, stage, trace_id,
                   started_at, finished_at, result_json
            FROM screening_jobs
            WHERE id = ?
            """,
            (int(screening_id),),
        ).fetchone()
        screening_payload = _json_object(screening_row["result_json"]) if screening_row else {}
        workflow_provenance = _screening_workflow_provenance(
            screening_row=screening_row,
            result=screening_payload,
            trace_id=str(screening_row["trace_id"] if screening_row else "") or None,
            recorded_at=now,
        )
        package_payload = dict(package if isinstance(package, dict) else {})
        package_payload["package_id"] = str(package_payload.get("package_id") or package_id)
        package_payload["timeline_events"] = _recommendation_package_timeline_events(
            package=package_payload,
            workflow_provenance=workflow_provenance,
        )
        cursor = conn.execute(
            """
            INSERT OR REPLACE INTO recommendation_packages (
                package_id,
                review_id,
                screening_id,
                job_id,
                candidate_id,
                sse_version,
                package_json,
                verification_status,
                verification_errors_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                package_id,
                review_id,
                screening_id,
                job_id,
                candidate_id,
                sse_version,
                json.dumps(package_payload, ensure_ascii=True),
                verification_status,
                json.dumps(verification_errors, ensure_ascii=True),
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM recommendation_packages WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM recommendation_packages WHERE package_id = ?",
                (package_id,),
            ).fetchone()
    if not row:
        raise RuntimeError("Failed to persist recommendation package")
    return _row_to_recommendation_package(row)


def get_recommendation_package_by_review_id(review_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT * FROM recommendation_packages
            WHERE review_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (review_id,),
        ).fetchone()
    return _row_to_recommendation_package(row) if row else None


def get_recommendation_package(package_id: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM recommendation_packages WHERE package_id = ?",
            (package_id,),
        ).fetchone()
    return _row_to_recommendation_package(row) if row else None


def list_recommendation_packages_by_review_ids(review_ids: list[int]) -> Dict[int, Dict[str, Any]]:
    if not review_ids:
        return {}

    unique_ids = sorted({int(value) for value in review_ids})
    placeholders = ",".join("?" for _ in unique_ids)
    query = (
        "SELECT * FROM recommendation_packages "
        f"WHERE review_id IN ({placeholders}) "  # nosec B608
        "ORDER BY created_at DESC, id DESC"
    )
    with _connect() as conn:
        rows = conn.execute(query, tuple(unique_ids)).fetchall()

    packages: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        review_id = int(row["review_id"])
        if review_id not in packages:
            packages[review_id] = _row_to_recommendation_package(row)
    return packages


def create_review_approval(
    *,
    review_id: int,
    level: int,
    admin_user_id: int,
    notes: str,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO review_approvals (
                review_id,
                level,
                admin_user_id,
                notes,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                int(review_id),
                int(level),
                int(admin_user_id),
                notes,
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT
                ra.*,
                u.email AS admin_email
            FROM review_approvals AS ra
            JOIN users AS u ON u.id = ra.admin_user_id
            WHERE ra.id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create review approval")
    return _row_to_review_approval(row)


def list_review_approvals(review_id: int) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                ra.*,
                u.email AS admin_email
            FROM review_approvals AS ra
            JOIN users AS u ON u.id = ra.admin_user_id
            WHERE ra.review_id = ?
            ORDER BY ra.level ASC, ra.created_at ASC, ra.id ASC
            """,
            (review_id,),
        ).fetchall()
    return [_row_to_review_approval(row) for row in rows]


def create_review_override(
    *,
    review_id: int,
    override_type: str,
    override_notes: str,
    evidence_refs: list[str],
    actor_user_id: int,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO review_overrides (
                review_id,
                override_type,
                override_notes,
                evidence_refs_json,
                actor_user_id,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                int(review_id),
                override_type,
                override_notes,
                json.dumps(evidence_refs, ensure_ascii=True),
                int(actor_user_id),
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT
                ro.*,
                u.email AS actor_email
            FROM review_overrides AS ro
            JOIN users AS u ON u.id = ro.actor_user_id
            WHERE ro.id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create review override")
    return _row_to_review_override(row)


def list_review_overrides(review_id: int) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                ro.*,
                u.email AS actor_email
            FROM review_overrides AS ro
            JOIN users AS u ON u.id = ro.actor_user_id
            WHERE ro.review_id = ?
            ORDER BY ro.created_at DESC, ro.id DESC
            """,
            (int(review_id),),
        ).fetchall()
    return [_row_to_review_override(row) for row in rows]


def create_bias_incident(
    *,
    review_id: int,
    decision_package_id: str,
    alleged_category: str,
    reporter_user_id: int,
    notes: str,
    status: str = "REPORTED",
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO bias_incidents (
                review_id,
                decision_package_id,
                alleged_category,
                reporter_user_id,
                notes,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(review_id),
                decision_package_id,
                alleged_category,
                int(reporter_user_id),
                notes,
                status,
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT
                bi.*,
                u.email AS reporter_email
            FROM bias_incidents AS bi
            JOIN users AS u ON u.id = bi.reporter_user_id
            WHERE bi.id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create bias incident")
    return _row_to_bias_incident(row)


def list_bias_incidents(review_id: int) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                bi.*,
                u.email AS reporter_email
            FROM bias_incidents AS bi
            JOIN users AS u ON u.id = bi.reporter_user_id
            WHERE bi.review_id = ?
            ORDER BY bi.created_at DESC, bi.id DESC
            """,
            (int(review_id),),
        ).fetchall()
    return [_row_to_bias_incident(row) for row in rows]


def create_false_negative_feedback(
    *,
    review_id: int,
    screening_id: int,
    job_id: int,
    candidate_id: str,
    ai_action: str,
    outcome_action: str,
    requirement_skill: str,
    candidate_skill: str,
    transfer_group: str,
    target_scope: str,
    recommended_credit: float,
    evidence_note: str,
    actor_user_id: int,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO false_negative_feedback (
                review_id,
                screening_id,
                job_id,
                candidate_id,
                ai_action,
                outcome_action,
                requirement_skill,
                candidate_skill,
                transfer_group,
                target_scope,
                recommended_credit,
                evidence_note,
                actor_user_id,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(review_id),
                int(screening_id),
                int(job_id),
                candidate_id,
                ai_action,
                outcome_action,
                requirement_skill,
                candidate_skill,
                transfer_group,
                target_scope,
                float(recommended_credit),
                evidence_note,
                int(actor_user_id),
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT
                f.*,
                u.email AS actor_email
            FROM false_negative_feedback AS f
            JOIN users AS u ON u.id = f.actor_user_id
            WHERE f.id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create false-negative feedback")
    return _row_to_false_negative_feedback(row)


def list_false_negative_feedback(
    *,
    limit: int = 50,
    transfer_group: str | None = None,
    target_scope: str | None = None,
) -> list[Dict[str, Any]]:
    filters: list[str] = []
    params: list[Any] = []
    if transfer_group:
        filters.append("f.transfer_group = ?")
        params.append(str(transfer_group))
    if target_scope:
        filters.append("f.target_scope = ?")
        params.append(str(target_scope))

    query = (
        "SELECT f.*, u.email AS actor_email "
        "FROM false_negative_feedback AS f "
        "JOIN users AS u ON u.id = f.actor_user_id"
    )
    if filters:
        query += " WHERE " + " AND ".join(filters)
    query += " ORDER BY f.created_at DESC, f.id DESC LIMIT ?"
    params.append(int(limit))
    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_false_negative_feedback(row) for row in rows]


def create_appeal(
    *,
    application_id: int,
    candidate_id: str,
    job_id: int,
    addendum_type: str,
    addendum: str,
    window_expires_at: str,
    status: str = "SUBMITTED",
    rerun_package_id: str | None = None,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO appeals (
                application_id,
                candidate_id,
                job_id,
                addendum_type,
                addendum,
                window_expires_at,
                status,
                rerun_package_id,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(application_id),
                candidate_id,
                int(job_id),
                addendum_type,
                addendum,
                window_expires_at,
                status,
                rerun_package_id,
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM appeals WHERE id = ?", (cursor.lastrowid,)).fetchone()
    if not row:
        raise RuntimeError("Failed to create appeal record")
    return _row_to_appeal(row)


def close_job(
    *,
    job_id: int,
    closure_review_id: int,
    closed_by_user_id: int,
) -> Dict[str, Any] | None:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE jobs
            SET closed_at = ?,
                closed_by_user_id = ?,
                closure_review_id = ?,
                archived_at = COALESCE(archived_at, ?)
            WHERE id = ?
            """,
            (now, int(closed_by_user_id), int(closure_review_id), now, int(job_id)),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_job(int(job_id), include_archived=True)


def create_job_closure_event(
    *,
    job_id: int,
    closure_review_id: int,
    closed_by_user_id: int,
    trigger_type: str,
    notification_result: Dict[str, Any],
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO job_closure_events (
                job_id,
                closure_review_id,
                closed_by_user_id,
                trigger_type,
                notification_result_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                int(job_id),
                int(closure_review_id),
                int(closed_by_user_id),
                trigger_type,
                json.dumps(notification_result, ensure_ascii=True),
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM job_closure_events WHERE id = ?", (cursor.lastrowid,)).fetchone()
    if not row:
        raise RuntimeError("Failed to create job closure event")
    return _row_to_job_closure_event(row)


def get_policy_guardrail_state(scope_key: str = "GLOBAL") -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM policy_guardrail_state
            WHERE scope_key = ?
            """,
            (str(scope_key or "GLOBAL").strip() or "GLOBAL",),
        ).fetchone()
    return _row_to_policy_guardrail_state(row) if row else None


def upsert_policy_guardrail_state(
    *,
    scope_key: str,
    status: str,
    policy_version: str,
    policy_hash: str,
    policy_source: str,
    window_started_at: str,
    window_ended_at: str,
    sample_size: int,
    acceptance_rate: float,
    rejection_rate: float,
    escalation_rate: float,
    median_score: float,
    fairness_flag_rate: float,
    triggered_rules: list[str],
) -> Dict[str, Any]:
    now = _utc_now_iso()
    normalized_scope = str(scope_key or "GLOBAL").strip() or "GLOBAL"
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO policy_guardrail_state (
                scope_key,
                status,
                policy_version,
                policy_hash,
                policy_source,
                window_started_at,
                window_ended_at,
                sample_size,
                acceptance_rate,
                rejection_rate,
                escalation_rate,
                median_score,
                fairness_flag_rate,
                triggered_rules_json,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(scope_key) DO UPDATE SET
                status = excluded.status,
                policy_version = excluded.policy_version,
                policy_hash = excluded.policy_hash,
                policy_source = excluded.policy_source,
                window_started_at = excluded.window_started_at,
                window_ended_at = excluded.window_ended_at,
                sample_size = excluded.sample_size,
                acceptance_rate = excluded.acceptance_rate,
                rejection_rate = excluded.rejection_rate,
                escalation_rate = excluded.escalation_rate,
                median_score = excluded.median_score,
                fairness_flag_rate = excluded.fairness_flag_rate,
                triggered_rules_json = excluded.triggered_rules_json,
                updated_at = excluded.updated_at
            """,
            (
                normalized_scope,
                status,
                policy_version,
                policy_hash,
                policy_source,
                window_started_at,
                window_ended_at,
                int(sample_size),
                float(acceptance_rate),
                float(rejection_rate),
                float(escalation_rate),
                float(median_score),
                float(fairness_flag_rate),
                json.dumps(triggered_rules, ensure_ascii=True),
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM policy_guardrail_state WHERE scope_key = ?",
            (normalized_scope,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to persist policy guardrail state")
    return _row_to_policy_guardrail_state(row)


def create_policy_guardrail_incident(
    *,
    scope_key: str,
    status: str,
    policy_version: str,
    policy_hash: str,
    triggered_rules: list[str],
    metrics: Dict[str, Any],
    resolution_note: str = "",
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO policy_guardrail_incidents (
                scope_key,
                status,
                policy_version,
                policy_hash,
                triggered_rules_json,
                metrics_json,
                resolution_note,
                created_at,
                updated_at,
                resolved_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(scope_key or "GLOBAL").strip() or "GLOBAL",
                status,
                policy_version,
                policy_hash,
                json.dumps(triggered_rules, ensure_ascii=True),
                json.dumps(metrics, ensure_ascii=True, sort_keys=True),
                resolution_note,
                now,
                now,
                now if status == "RESOLVED" else None,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM policy_guardrail_incidents WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create policy guardrail incident")
    return _row_to_policy_guardrail_incident(row)


def list_policy_guardrail_incidents(
    *,
    scope_key: str = "GLOBAL",
    status: str | None = None,
    limit: int = 25,
) -> list[Dict[str, Any]]:
    normalized_scope = str(scope_key or "GLOBAL").strip() or "GLOBAL"
    filters = ["scope_key = ?"]
    params: list[Any] = [normalized_scope]
    if status:
        filters.append("status = ?")
        params.append(status)
    query = "SELECT * FROM policy_guardrail_incidents"
    if filters:
        query += " WHERE " + " AND ".join(filters)
    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(int(limit))
    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_policy_guardrail_incident(row) for row in rows]


def resolve_policy_guardrail_incidents(
    *,
    scope_key: str = "GLOBAL",
    resolution_note: str = "",
) -> int:
    now = _utc_now_iso()
    normalized_scope = str(scope_key or "GLOBAL").strip() or "GLOBAL"
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE policy_guardrail_incidents
            SET status = 'RESOLVED',
                resolution_note = ?,
                updated_at = ?,
                resolved_at = ?
            WHERE scope_key = ?
                AND status != 'RESOLVED'
            """,
            (resolution_note, now, now, normalized_scope),
        )
        conn.commit()
    return int(cursor.rowcount)


def _append_audit_chain_event_conn(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    event_type: str,
    payload: Dict[str, Any],
    created_at: str | None = None,
) -> Dict[str, Any]:
    resolved_created_at = created_at or _utc_now_iso()
    payload_json = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    payload_digest = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()

    prev = conn.execute(
        "SELECT hash FROM audit_events_chain ORDER BY created_at DESC, id DESC LIMIT 1"
    ).fetchone()
    prev_hash = str(prev["hash"]) if prev else ""

    event_without_hash = {
        "event_id": event_id,
        "event_type": event_type,
        "payload_digest": payload_digest,
        "prev_hash": prev_hash,
        "created_at": resolved_created_at,
    }
    canonical_event = json.dumps(
        event_without_hash,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    current_hash = hashlib.sha256(
        prev_hash.encode("utf-8") + canonical_event.encode("utf-8") + payload_digest.encode("utf-8")
    ).hexdigest()

    conn.execute(
        """
        INSERT INTO audit_events_chain (
            event_id,
            event_type,
            payload_digest,
            prev_hash,
            hash,
            payload_json,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            event_type,
            payload_digest,
            prev_hash,
            current_hash,
            payload_json,
            resolved_created_at,
        ),
    )

    return {
        "event_id": event_id,
        "event_type": event_type,
        "payload_digest": payload_digest,
        "prev_hash": prev_hash,
        "hash": current_hash,
        "created_at": resolved_created_at,
    }


def _row_to_retention_run(row: sqlite3.Row) -> Dict[str, Any]:
    details_raw = str(row["details_json"] or "").strip()
    details: Dict[str, Any]
    if details_raw:
        try:
            parsed = json.loads(details_raw)
        except json.JSONDecodeError:
            parsed = {}
        details = parsed if isinstance(parsed, dict) else {}
    else:
        details = {}
    return {
        "id": int(row["id"]),
        "policy_key": str(row["policy_key"] or ""),
        "artifact_class": str(row["artifact_class"] or ""),
        "action": str(row["action"] or ""),
        "trigger": str(row["trigger"] or ""),
        "status": str(row["status"] or ""),
        "affected_count": int(row["affected_count"] or 0),
        "cutoff_at": row["cutoff_at"],
        "details": details,
        "audit_event_id": row["audit_event_id"],
        "created_at": str(row["created_at"] or ""),
    }


def _record_retention_run_conn(
    conn: sqlite3.Connection,
    *,
    policy_key: str,
    artifact_class: str,
    action: str,
    trigger: str,
    status: str,
    affected_count: int,
    cutoff_at: str | None = None,
    details: Dict[str, Any] | None = None,
    audit_event_id: str | None = None,
    created_at: str | None = None,
) -> Dict[str, Any]:
    resolved_created_at = created_at or _utc_now_iso()
    cursor = conn.execute(
        """
        INSERT INTO retention_runs (
            policy_key,
            artifact_class,
            action,
            trigger,
            status,
            affected_count,
            cutoff_at,
            details_json,
            audit_event_id,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(policy_key or "").strip() or "retention.default",
            str(artifact_class or "").strip() or "unknown",
            str(action or "").strip() or "observe",
            str(trigger or "").strip() or "manual",
            str(status or "").strip() or "SUCCEEDED",
            max(0, int(affected_count)),
            cutoff_at,
            json.dumps(details or {}, ensure_ascii=True, separators=(",", ":"), sort_keys=True),
            audit_event_id,
            resolved_created_at,
        ),
    )
    row = conn.execute(
        "SELECT * FROM retention_runs WHERE id = ?",
        (int(cursor.lastrowid),),
    ).fetchone()
    if not row:
        raise RuntimeError("Failed to persist retention run")
    return _row_to_retention_run(row)


def _log_retention_action_conn(
    conn: sqlite3.Connection,
    *,
    event_type: str,
    policy_key: str,
    artifact_class: str,
    action: str,
    trigger: str,
    affected_count: int,
    cutoff_at: str | None = None,
    details: Dict[str, Any] | None = None,
    created_at: str | None = None,
) -> Dict[str, Any]:
    resolved_created_at = created_at or _utc_now_iso()
    payload = {
        "policy_key": str(policy_key or "").strip() or "retention.default",
        "artifact_class": str(artifact_class or "").strip() or "unknown",
        "action": str(action or "").strip() or "observe",
        "trigger": str(trigger or "").strip() or "manual",
        "affected_count": max(0, int(affected_count)),
        "cutoff_at": cutoff_at,
        "details": details or {},
    }
    audit_event = _append_audit_chain_event_conn(
        conn,
        event_id=str(uuid.uuid4()),
        event_type=event_type,
        payload=payload,
        created_at=resolved_created_at,
    )
    run = _record_retention_run_conn(
        conn,
        policy_key=payload["policy_key"],
        artifact_class=payload["artifact_class"],
        action=payload["action"],
        trigger=payload["trigger"],
        status="SUCCEEDED",
        affected_count=payload["affected_count"],
        cutoff_at=cutoff_at,
        details=payload["details"],
        audit_event_id=audit_event["event_id"],
        created_at=resolved_created_at,
    )
    return {"audit_event": audit_event, "run": run}


def append_audit_chain_event(
    *,
    event_id: str,
    event_type: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    with _connect() as conn:
        result = _append_audit_chain_event_conn(
            conn,
            event_id=event_id,
            event_type=event_type,
            payload=payload,
        )
        conn.commit()
    return result


def list_audit_chain_events(
    *,
    since_created_at: str | None = None,
    event_types: list[str] | None = None,
    limit: int = 500,
) -> list[Dict[str, Any]]:
    filters: list[str] = []
    params: list[Any] = []

    if since_created_at:
        filters.append("created_at >= ?")
        params.append(str(since_created_at))

    normalized_types = [str(item).strip() for item in (event_types or []) if str(item).strip()]
    if normalized_types:
        placeholders = ",".join("?" for _ in normalized_types)
        filters.append(f"event_type IN ({placeholders})")
        params.extend(normalized_types)

    query = (
        "SELECT id, event_id, event_type, payload_digest, prev_hash, hash, payload_json, created_at "
        "FROM audit_events_chain"
    )
    if filters:
        query += " WHERE " + " AND ".join(filters)
    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(max(1, min(int(limit), 5000)))

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()

    results: list[Dict[str, Any]] = []
    for row in rows:
        payload_raw = str(row["payload_json"] or "").strip()
        payload: Dict[str, Any]
        if payload_raw:
            try:
                payload = json.loads(payload_raw)
            except json.JSONDecodeError:
                payload = {}
        else:
            payload = {}
        results.append(
            {
                "id": int(row["id"]),
                "event_id": str(row["event_id"] or ""),
                "event_type": str(row["event_type"] or ""),
                "payload_digest": str(row["payload_digest"] or ""),
                "prev_hash": str(row["prev_hash"] or ""),
                "hash": str(row["hash"] or ""),
                "payload": payload,
                "created_at": str(row["created_at"] or ""),
            }
        )
    return results


def list_retention_runs(
    *,
    policy_key: str | None = None,
    artifact_class: str | None = None,
    limit: int = 50,
) -> list[Dict[str, Any]]:
    filters: list[str] = []
    params: list[Any] = []
    if policy_key:
        filters.append("policy_key = ?")
        params.append(str(policy_key))
    if artifact_class:
        filters.append("artifact_class = ?")
        params.append(str(artifact_class))
    query = "SELECT * FROM retention_runs"
    if filters:
        query += " WHERE " + " AND ".join(filters)
    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(max(1, min(int(limit), 500)))
    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_retention_run(row) for row in rows]


def count_retention_runs() -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS total FROM retention_runs").fetchone()
    return int(row["total"]) if row else 0


def get_workflow_observability_snapshot(*, retention_limit: int = 10) -> Dict[str, Any]:
    with _connect() as conn:
        workflow_state_rows = conn.execute(
            """
            SELECT workflow_state, COUNT(*) AS total
            FROM screening_jobs
            GROUP BY workflow_state
            """
        ).fetchall()
        status_rows = conn.execute(
            """
            SELECT status, COUNT(*) AS total
            FROM screening_jobs
            GROUP BY status
            """
        ).fetchall()
        timeline_visibility_rows = conn.execute(
            """
            SELECT visibility, COUNT(*) AS total
            FROM screening_timeline_events
            GROUP BY visibility
            """
        ).fetchall()
        timeline_phase_rows = conn.execute(
            """
            SELECT phase, COUNT(*) AS total
            FROM screening_timeline_events
            GROUP BY phase
            ORDER BY total DESC, phase ASC
            """
        ).fetchall()
        timeline_event_type_rows = conn.execute(
            """
            SELECT event_type, COUNT(*) AS total
            FROM screening_timeline_events
            GROUP BY event_type
            ORDER BY total DESC, event_type ASC
            """
        ).fetchall()
        summary_row = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM screening_jobs WHERE archived_at IS NOT NULL) AS archived_screenings_total,
                (SELECT COUNT(*) FROM jobs WHERE archived_at IS NOT NULL) AS archived_jobs_total,
                (SELECT COUNT(*) FROM candidates WHERE deleted_at IS NOT NULL) AS deleted_candidates_total,
                (SELECT COUNT(*) FROM screening_timeline_events) AS timeline_events_total,
                (SELECT COUNT(*) FROM audit_events_chain) AS audit_chain_events_total,
                (SELECT COUNT(*) FROM retention_runs) AS retention_runs_total
            """
        ).fetchone()
        recent_retention_rows = conn.execute(
            """
            SELECT *
            FROM retention_runs
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (max(1, min(int(retention_limit), 100)),),
        ).fetchall()

    return {
        "screenings_by_workflow_state": {
            str(row["workflow_state"] or "UNKNOWN"): int(row["total"] or 0)
            for row in workflow_state_rows
        },
        "screenings_by_status": {
            str(row["status"] or "UNKNOWN"): int(row["total"] or 0)
            for row in status_rows
        },
        "timeline_events_by_visibility": {
            str(row["visibility"] or "UNKNOWN"): int(row["total"] or 0)
            for row in timeline_visibility_rows
        },
        "timeline_events_by_phase": {
            str(row["phase"] or "unknown"): int(row["total"] or 0)
            for row in timeline_phase_rows
        },
        "timeline_events_by_type": {
            str(row["event_type"] or "unknown"): int(row["total"] or 0)
            for row in timeline_event_type_rows
        },
        "archived_screenings_total": int(summary_row["archived_screenings_total"] or 0) if summary_row else 0,
        "archived_jobs_total": int(summary_row["archived_jobs_total"] or 0) if summary_row else 0,
        "deleted_candidates_total": int(summary_row["deleted_candidates_total"] or 0) if summary_row else 0,
        "timeline_events_total": int(summary_row["timeline_events_total"] or 0) if summary_row else 0,
        "audit_chain_events_total": int(summary_row["audit_chain_events_total"] or 0) if summary_row else 0,
        "retention_runs_total": int(summary_row["retention_runs_total"] or 0) if summary_row else 0,
        "recent_retention_runs": [_row_to_retention_run(row) for row in recent_retention_rows],
    }


def verify_audit_chain() -> tuple[bool, str]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT event_id, event_type, payload_digest, prev_hash, hash, payload_json, created_at
            FROM audit_events_chain
            ORDER BY created_at ASC, id ASC
            """
        ).fetchall()

    prev_hash = ""
    for row in rows:
        payload_json = str(row["payload_json"] or "")
        payload_digest = str(row["payload_digest"] or "")
        recomputed_payload_digest = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        if recomputed_payload_digest != payload_digest:
            return False, f"payload_digest mismatch for event {row['event_id']}"

        event_without_hash = {
            "event_id": row["event_id"],
            "event_type": row["event_type"],
            "payload_digest": payload_digest,
            "prev_hash": row["prev_hash"],
            "created_at": row["created_at"],
        }
        canonical_event = json.dumps(
            event_without_hash,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        )
        recomputed = hashlib.sha256(
            prev_hash.encode("utf-8") + canonical_event.encode("utf-8") + payload_digest.encode("utf-8")
        ).hexdigest()

        if row["prev_hash"] != prev_hash:
            return False, f"prev_hash mismatch for event {row['event_id']}"
        if recomputed != row["hash"]:
            return False, f"hash mismatch for event {row['event_id']}"

        prev_hash = row["hash"]

    return True, "ok"


def create_audit_anchor(*, anchor_date: str, merkle_root: str, anchor_reference: str) -> Dict[str, Any]:
    created_at = _utc_now_iso()
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO audit_anchors(anchor_date, merkle_root, anchor_reference, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (anchor_date, merkle_root, anchor_reference, created_at),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM audit_anchors WHERE anchor_date = ?",
            (anchor_date,),
        ).fetchone()
    if not row:
        raise RuntimeError("Failed to create audit anchor")
    return dict(row)


def count_reviews(
    status: str | None = None,
    job_id: int | None = None,
    candidate_id: str | None = None,
) -> int:
    query = "SELECT COUNT(*) AS total FROM screening_reviews"
    filters: list[str] = []
    params: list[Any] = []

    if status:
        filters.append("status = ?")
        params.append(status)
    if job_id is not None:
        filters.append("job_id = ?")
        params.append(job_id)
    if candidate_id:
        filters.append("candidate_id = ?")
        params.append(candidate_id)

    if filters:
        query += " WHERE " + " AND ".join(filters)

    with _connect() as conn:
        row = conn.execute(query, tuple(params)).fetchone()
    return int(row["total"]) if row else 0


def list_reviews_paginated(
    page: int,
    page_size: int,
    status: str | None = None,
    job_id: int | None = None,
    candidate_id: str | None = None,
) -> list[Dict[str, Any]]:
    query = "SELECT * FROM screening_reviews"
    filters: list[str] = []
    params: list[Any] = []

    if status:
        filters.append("status = ?")
        params.append(status)
    if job_id is not None:
        filters.append("job_id = ?")
        params.append(job_id)
    if candidate_id:
        filters.append("candidate_id = ?")
        params.append(candidate_id)

    if filters:
        query += " WHERE " + " AND ".join(filters)

    query += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
    offset = (page - 1) * page_size
    params.extend([page_size, offset])

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_review(row) for row in rows]


def list_reviews_keyset(
    page_size: int,
    status: str | None = None,
    job_id: int | None = None,
    candidate_id: str | None = None,
    cursor_created_at: str | None = None,
    cursor_id: int | None = None,
) -> list[Dict[str, Any]]:
    base_filters: list[str] = []
    base_params: list[Any] = []

    if status:
        base_filters.append("status = ?")
        base_params.append(status)
    if job_id is not None:
        base_filters.append("job_id = ?")
        base_params.append(job_id)
    if candidate_id:
        base_filters.append("candidate_id = ?")
        base_params.append(candidate_id)

    query = "SELECT * FROM screening_reviews"
    filters = list(base_filters)
    params = list(base_params)
    use_row_value_cursor = (
        cursor_created_at is not None and cursor_id is not None and _row_value_keyset_enabled()
    )
    if cursor_created_at is not None and cursor_id is not None:
        if use_row_value_cursor:
            filters.append("(created_at, id) < (?, ?)")
            params.extend([cursor_created_at, cursor_id])
        else:
            filters.append("(created_at < ? OR (created_at = ? AND id < ?))")
            params.extend([cursor_created_at, cursor_created_at, cursor_id])

    if filters:
        query += " WHERE " + " AND ".join(filters)

    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(page_size + 1)

    with _connect() as conn:
        try:
            rows = conn.execute(query, tuple(params)).fetchall()
            if use_row_value_cursor:
                _mark_row_value_keyset_supported(True)
        except sqlite3.OperationalError as exc:
            if not (use_row_value_cursor and _should_fallback_to_non_row_value(exc)):
                raise
            _mark_row_value_keyset_supported(False)

            fallback_filters = list(base_filters)
            fallback_filters.append("(created_at < ? OR (created_at = ? AND id < ?))")
            fallback_query = "SELECT * FROM screening_reviews"
            if fallback_filters:
                fallback_query += " WHERE " + " AND ".join(fallback_filters)
            fallback_query += " ORDER BY created_at DESC, id DESC LIMIT ?"
            fallback_params = list(base_params)
            fallback_params.extend([cursor_created_at, cursor_created_at, cursor_id, page_size + 1])
            rows = conn.execute(fallback_query, tuple(fallback_params)).fetchall()
    return [_row_to_review(row) for row in rows]


def resolve_review_case(
    review_id: int,
    reviewer_action: str,
    reviewer_notes: str,
    reviewer_id: str,
) -> Dict[str, Any] | None:
    resolved_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        existing_row = conn.execute(
            "SELECT created_at, escalation_category, escalation_sla_json FROM screening_reviews WHERE id = ?",
            (review_id,),
        ).fetchone()
        existing_sla = _json_object(existing_row["escalation_sla_json"]) if existing_row else {}
        cursor = conn.execute(
            """
            UPDATE screening_reviews
            SET
                status = ?,
                reviewer_action = ?,
                reviewer_notes = ?,
                reviewer_id = ?,
                escalation_sla_json = ?,
                updated_at = ?,
                resolved_at = ?
            WHERE id = ? AND status = ?
            """,
            (
                "RESOLVED",
                reviewer_action,
                reviewer_notes,
                reviewer_id,
                json.dumps(
                    build_human_review_sla(
                        str(existing_row["escalation_category"] if existing_row else "BORDERLINE"),
                        created_at=str(existing_row["created_at"] if existing_row else ""),
                        resolved_at=resolved_at,
                        review_status="RESOLVED",
                        base=existing_sla,
                    ),
                    ensure_ascii=True,
                ),
                resolved_at,
                resolved_at,
                review_id,
                "OPEN",
            ),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None

        review_row = conn.execute(
            "SELECT screening_id FROM screening_reviews WHERE id = ?",
            (review_id,),
        ).fetchone()
        if review_row is not None:
            screening_row = _get_screening_workflow_row(conn, int(review_row["screening_id"]))
            if screening_row is not None:
                next_workflow_state = map_screening_workflow_state(
                    screening_row["status"],
                    screening_result=_screening_result_from_value(_json_object(screening_row["result_json"])),
                    review_status="RESOLVED",
                    stored_state=screening_row["workflow_state"],
                )
                next_workflow_state = assert_workflow_transition(
                    _current_screening_workflow_state(screening_row),
                    next_workflow_state,
                )
                conn.execute(
                    """
                    UPDATE screening_jobs
                    SET workflow_state = ?
                    WHERE id = ? AND archived_at IS NULL
                    """,
                    (next_workflow_state, int(review_row["screening_id"])),
                )

        row = conn.execute(
            "SELECT * FROM screening_reviews WHERE id = ?",
            (review_id,),
        ).fetchone()
        conn.commit()
    return _row_to_review(row) if row else None


def _row_to_user(row: sqlite3.Row, include_sensitive: bool = False) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "id": row["id"],
        "email": row["email"],
        "role": row["role"],
        "failed_login_attempts": int(row["failed_login_attempts"]),
        "last_failed_login_at": row["last_failed_login_at"],
        "locked_until": row["locked_until"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "password_updated_at": row["password_updated_at"],
    }
    if include_sensitive:
        payload["password_hash"] = row["password_hash"]
        payload["password_salt"] = row["password_salt"]
    return payload


def _row_to_session(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": int(row["user_id"]),
        "access_token_hash": row["access_token_hash"],
        "refresh_token_hash": row["refresh_token_hash"],
        "access_expires_at": row["access_expires_at"],
        "refresh_expires_at": row["refresh_expires_at"],
        "ip_address": row["ip_address"],
        "user_agent": row["user_agent"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "revoked_at": row["revoked_at"],
        "replaced_by_session_id": row["replaced_by_session_id"],
    }


def _row_to_application(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "candidate_id": row["candidate_id"],
        "job_id": int(row["job_id"]),
        "mode": row["mode"],
        "status": row["status"],
        "source_run_id": row["source_run_id"],
        "decision_package_id": row["decision_package_id"] if "decision_package_id" in row.keys() else None,
        "decision_reason": row["decision_reason"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_resume_pool_entry(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "candidate_id": row["candidate_id"],
        "resume_text": row["resume_text"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "returned_at": row["returned_at"],
        "consumed_at": row["consumed_at"],
    }


def _row_to_auto_match_run(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "candidate_id": row["candidate_id"],
        "resume_pool_id": int(row["resume_pool_id"]),
        "status": row["status"],
        "summary": json.loads(row["summary_json"]) if row["summary_json"] else {},
        "suggestion_count": int(row["suggestion_count"]),
        "accepted_count": int(row["accepted_count"]),
        "rejected_count": int(row["rejected_count"]),
        "created_at": row["created_at"],
        "decided_at": row["decided_at"],
        "decision_by_user_id": row["decision_by_user_id"],
        "error": row["error"],
    }


def _row_to_candidate_generation_job(row: sqlite3.Row) -> Dict[str, Any]:
    skills: list[str]
    try:
        parsed_skills = json.loads(str(row["skills_json"] or "[]"))
    except (TypeError, ValueError, json.JSONDecodeError):
        parsed_skills = []
    if isinstance(parsed_skills, list):
        skills = [str(item).strip() for item in parsed_skills if str(item).strip()]
    else:
        skills = []

    created_candidate_ids: list[str]
    try:
        parsed_ids = json.loads(str(row["created_candidate_ids_json"] or "[]"))
    except (TypeError, ValueError, json.JSONDecodeError):
        parsed_ids = []
    if isinstance(parsed_ids, list):
        created_candidate_ids = [str(item).strip() for item in parsed_ids if str(item).strip()]
    else:
        created_candidate_ids = []

    return {
        "id": int(row["id"]),
        "public_id": row["public_id"] if "public_id" in row.keys() else None,
        "status": str(row["status"]),
        "role_target": str(row["role_target"]),
        "seniority": str(row["seniority"]),
        "experience_years": float(row["experience_years"]) if row["experience_years"] is not None else None,
        "skills": skills,
        "location": str(row["location"]),
        "requested_count": int(row["requested_count"]),
        "created_count": int(row["created_count"]),
        "failed_count": int(row["failed_count"]),
        "duplicate_retry_count": int(row["duplicate_retry_count"]),
        "candidate_id_prefix": row["candidate_id_prefix"],
        "created_candidate_ids": created_candidate_ids,
        "error": row["error"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_job_generation_job(row: sqlite3.Row) -> Dict[str, Any]:
    created_job_ids: list[int]
    try:
        parsed_ids = json.loads(str(row["created_job_ids_json"] or "[]"))
    except (TypeError, ValueError, json.JSONDecodeError):
        parsed_ids = []
    if isinstance(parsed_ids, list):
        normalized_ids: list[int] = []
        for item in parsed_ids:
            try:
                parsed_id = int(item)
            except (TypeError, ValueError):
                continue
            if parsed_id > 0:
                normalized_ids.append(parsed_id)
        created_job_ids = normalized_ids
    else:
        created_job_ids = []

    return {
        "id": int(row["id"]),
        "public_id": row["public_id"] if "public_id" in row.keys() else None,
        "status": str(row["status"]),
        "title_prefix": row["title_prefix"],
        "requested_count": int(row["requested_count"]),
        "created_count": int(row["created_count"]),
        "failed_count": int(row["failed_count"]),
        "duplicate_retry_count": int(row["duplicate_retry_count"]),
        "created_job_ids": created_job_ids,
        "error": row["error"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_auto_match_suggestion(row: sqlite3.Row) -> Dict[str, Any]:
    def _json_list(value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        try:
            parsed = json.loads(str(value))
        except (TypeError, ValueError, json.JSONDecodeError):
            return []
        if not isinstance(parsed, list):
            return []
        return [str(item).strip() for item in parsed if str(item).strip()]

    return {
        "id": int(row["id"]),
        "run_id": int(row["run_id"]),
        "candidate_id": row["candidate_id"],
        "job_id": int(row["job_id"]),
        "job_title": row["job_title"] if "job_title" in row.keys() else None,
        "job_archived_at": row["job_archived_at"] if "job_archived_at" in row.keys() else None,
        "score": float(row["score"]),
        "reason": row["reason"],
        "suggested_action": row["suggested_action"],
        "decision_reason_codes": _json_list(
            row["decision_reason_codes_json"] if "decision_reason_codes_json" in row.keys() else "[]"
        ),
        "uplift_reason_codes": _json_list(
            row["uplift_reason_codes_json"] if "uplift_reason_codes_json" in row.keys() else "[]"
        ),
        "decision_path": _json_list(row["decision_path_json"] if "decision_path_json" in row.keys() else "[]"),
        "role_family": str(row["role_family"]) if "role_family" in row.keys() else "",
        "candidate_decision": row["candidate_decision"] if "candidate_decision" in row.keys() else None,
        "candidate_decided_at": row["candidate_decided_at"] if "candidate_decided_at" in row.keys() else None,
        "created_at": row["created_at"],
    }


def _row_to_job(row: sqlite3.Row) -> Dict[str, Any]:
    public_id = row["public_id"] if "public_id" in row.keys() else None
    return {
        "id": row["id"],
        "public_id": public_id,
        "job_public_id": public_id,
        "title": row["title"],
        "description": row["description"],
        "mandatory_skills": json.loads(row["mandatory_skills_json"]),
        "preferred_skills": json.loads(row["preferred_skills_json"]),
        "structured_requirements": json.loads(row["structured_requirements_json"]),
        "created_at": row["created_at"],
        "archived_at": row["archived_at"],
        "closed_at": row["closed_at"] if "closed_at" in row.keys() else None,
        "closed_by_user_id": row["closed_by_user_id"] if "closed_by_user_id" in row.keys() else None,
        "closure_review_id": row["closure_review_id"] if "closure_review_id" in row.keys() else None,
        "created_by_user_id": row["created_by_user_id"] if "created_by_user_id" in row.keys() else None,
    }


def _row_to_candidate(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "candidate_id": row["candidate_id"],
        "source_type": row["source_type"],
        "extracted_text": row["extracted_text"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "owner_user_id": row["owner_user_id"] if "owner_user_id" in row.keys() else None,
        "deleted_at": row["deleted_at"],
        "archived_at": row["deleted_at"],
    }


def _row_to_match(row: sqlite3.Row, include_result: bool = True) -> Dict[str, Any]:
    has_result = bool(row["has_result"]) if "has_result" in row.keys() else bool(row["screening_result_json"])
    payload = {
        "id": row["id"],
        "job_id": row["job_id"],
        "candidate_id": row["candidate_id"],
        "has_result": has_result,
        "created_at": row["created_at"],
    }
    if include_result and "screening_result_json" in row.keys():
        payload["screening_result"] = (
            json.loads(row["screening_result_json"]) if row["screening_result_json"] else None
        )
    return payload


def _row_to_screening(row: sqlite3.Row, include_result: bool = True) -> Dict[str, Any]:
    has_result = bool(row["has_result"]) if "has_result" in row.keys() else bool(row["result_json"])
    public_id = row["public_id"] if "public_id" in row.keys() else None
    workflow_id = row["workflow_id"] if "workflow_id" in row.keys() else None
    public_workflow_id = row["public_workflow_id"] if "public_workflow_id" in row.keys() else public_id
    screening_result = _screening_result_from_value(
        _json_object(row["result_json"]) if "result_json" in row.keys() else {}
    )
    workflow_state = map_screening_workflow_state(
        row["status"],
        screening_result=screening_result,
        review_status=row["review_status"] if "review_status" in row.keys() else None,
        stored_state=row["workflow_state"] if "workflow_state" in row.keys() else None,
    )
    payload = {
        "id": row["id"],
        "public_id": public_id,
        "screening_public_id": public_id,
        "workflow_id": workflow_id,
        "public_workflow_id": public_workflow_id,
        "job_id": row["job_id"],
        "candidate_id": row["candidate_id"],
        "status": row["status"],
        "workflow_state": workflow_state,
        "stage": row["stage"],
        "error": row["error"],
        "trace_id": row["trace_id"],
        "has_result": has_result,
        "idempotency_key": row["idempotency_key"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "archived_at": row["archived_at"],
    }
    if include_result and "result_json" in row.keys():
        payload["result"] = json.loads(row["result_json"]) if row["result_json"] else None
    else:
        payload["result"] = None
    return payload


def _row_to_rankable_screening(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "job_id": int(row["job_id"]),
        "candidate_id": row["candidate_id"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
    }


def _row_to_review(row: sqlite3.Row) -> Dict[str, Any]:
    public_id = row["public_id"] if "public_id" in row.keys() else None
    escalation_category = row["escalation_category"] if "escalation_category" in row.keys() else "BORDERLINE"
    escalation_reason_code = (
        row["escalation_reason_code"] if "escalation_reason_code" in row.keys() else "MANUAL_REVIEW_BAND"
    )
    escalation_decision_path = (
        json.loads(row["escalation_decision_path_json"]) if "escalation_decision_path_json" in row.keys() and row["escalation_decision_path_json"] else []
    )
    original_decision = (
        json.loads(row["original_decision_json"]) if "original_decision_json" in row.keys() and row["original_decision_json"] else {}
    )
    escalation_sla = (
        json.loads(row["escalation_sla_json"]) if "escalation_sla_json" in row.keys() and row["escalation_sla_json"] else {}
    )
    refreshed_sla = build_human_review_sla(
        escalation_category,
        created_at=row["created_at"],
        resolved_at=row["resolved_at"],
        review_status=row["status"],
        base=escalation_sla if isinstance(escalation_sla, dict) else None,
    )
    return {
        "id": row["id"],
        "public_id": public_id,
        "review_public_id": public_id,
        "screening_id": row["screening_id"],
        "job_id": row["job_id"],
        "candidate_id": row["candidate_id"],
        "ai_action": row["ai_action"],
        "ai_score": row["ai_score"],
        "fairness_flags": json.loads(row["fairness_flags_json"]) if row["fairness_flags_json"] else [],
        "escalation_category": escalation_category,
        "escalation_reason_code": escalation_reason_code,
        "escalation_decision_path": escalation_decision_path if isinstance(escalation_decision_path, list) else [],
        "original_decision": original_decision if isinstance(original_decision, dict) else {},
        "escalation_sla": refreshed_sla,
        "status": row["status"],
        "reviewer_action": row["reviewer_action"],
        "reviewer_notes": row["reviewer_notes"],
        "reviewer_id": row["reviewer_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
    }


def _row_to_review_requirement_label(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "review_id": int(row["review_id"]),
        "requirement_skill": row["requirement_skill"],
        "label": row["label"],
        "note": row["note"],
        "actor_user_id": int(row["actor_user_id"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_review_assignment(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "review_id": int(row["review_id"]),
        "assignee_user_id": int(row["assignee_user_id"]),
        "assignee_email": row["assignee_email"] if "assignee_email" in row.keys() else None,
        "assigned_by_user_id": int(row["assigned_by_user_id"]),
        "assigned_by_email": row["assigned_by_email"] if "assigned_by_email" in row.keys() else None,
        "assignment_note": row["assignment_note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_review_assignment_event(row: sqlite3.Row) -> Dict[str, Any]:
    previous_assignee_user_id = row["previous_assignee_user_id"]
    assignee_user_id = row["assignee_user_id"]
    return {
        "id": int(row["id"]),
        "review_id": int(row["review_id"]),
        "action": row["action"],
        "actor_user_id": int(row["actor_user_id"]),
        "actor_email": row["actor_email"] if "actor_email" in row.keys() else None,
        "previous_assignee_user_id": (
            int(previous_assignee_user_id) if previous_assignee_user_id is not None else None
        ),
        "previous_assignee_email": row["previous_assignee_email"] if "previous_assignee_email" in row.keys() else None,
        "assignee_user_id": int(assignee_user_id) if assignee_user_id is not None else None,
        "assignee_email": row["assignee_email"] if "assignee_email" in row.keys() else None,
        "note": row["note"],
        "created_at": row["created_at"],
    }


def _row_to_final_decision(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "review_id": int(row["review_id"]),
        "screening_id": int(row["screening_id"]),
        "job_id": int(row["job_id"]),
        "candidate_id": row["candidate_id"],
        "final_action": row["final_action"],
        "final_reason": row["final_reason"],
        "final_summary": row["final_summary"],
        "provenance": json.loads(row["provenance_json"]) if row["provenance_json"] else {},
        "decided_by_user_id": int(row["decided_by_user_id"]),
        "decided_by_email": row["decided_by_email"] if "decided_by_email" in row.keys() else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_ranking_snapshot(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "job_id": int(row["job_id"]),
        "limit_value": int(row["limit_value"]),
        "algorithm_version": row["algorithm_version"],
        "config_fingerprint": row["config_fingerprint"] if "config_fingerprint" in row.keys() else "",
        "watermark": row["watermark"] if "watermark" in row.keys() else "",
        "input_hash": row["input_hash"],
        "candidate_count": int(row["candidate_count"]),
        "result": json.loads(row["result_json"]) if row["result_json"] else {},
        "created_by_user_id": (
            int(row["created_by_user_id"])
            if row["created_by_user_id"] is not None
            else None
        ),
        "created_at": row["created_at"],
    }


def _row_to_recommendation_package(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "package_id": row["package_id"],
        "review_id": int(row["review_id"]),
        "screening_id": int(row["screening_id"]),
        "job_id": int(row["job_id"]),
        "candidate_id": row["candidate_id"],
        "sse_version": row["sse_version"],
        "package": json.loads(row["package_json"]) if row["package_json"] else {},
        "verification_status": row["verification_status"],
        "verification_errors": (
            json.loads(row["verification_errors_json"]) if row["verification_errors_json"] else []
        ),
        "created_at": row["created_at"],
    }


def _row_to_review_approval(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "review_id": int(row["review_id"]),
        "level": int(row["level"]),
        "admin_user_id": int(row["admin_user_id"]),
        "admin_email": row["admin_email"] if "admin_email" in row.keys() else None,
        "notes": row["notes"],
        "created_at": row["created_at"],
    }


def _row_to_review_override(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "review_id": int(row["review_id"]),
        "override_type": row["override_type"],
        "override_notes": row["override_notes"],
        "evidence_refs": json.loads(row["evidence_refs_json"]) if row["evidence_refs_json"] else [],
        "actor_user_id": int(row["actor_user_id"]),
        "actor_email": row["actor_email"] if "actor_email" in row.keys() else None,
        "created_at": row["created_at"],
    }


def _row_to_bias_incident(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "review_id": int(row["review_id"]),
        "decision_package_id": row["decision_package_id"],
        "alleged_category": row["alleged_category"],
        "reporter_user_id": int(row["reporter_user_id"]),
        "reporter_email": row["reporter_email"] if "reporter_email" in row.keys() else None,
        "notes": row["notes"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_false_negative_feedback(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "review_id": int(row["review_id"]),
        "screening_id": int(row["screening_id"]),
        "job_id": int(row["job_id"]),
        "candidate_id": str(row["candidate_id"]),
        "ai_action": str(row["ai_action"]),
        "outcome_action": str(row["outcome_action"]),
        "requirement_skill": str(row["requirement_skill"]),
        "candidate_skill": str(row["candidate_skill"]),
        "transfer_group": str(row["transfer_group"]),
        "target_scope": str(row["target_scope"]),
        "recommended_credit": float(row["recommended_credit"]),
        "evidence_note": str(row["evidence_note"]),
        "actor_user_id": int(row["actor_user_id"]),
        "actor_email": row["actor_email"] if "actor_email" in row.keys() else None,
        "created_at": str(row["created_at"]),
    }


def _row_to_appeal(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "application_id": int(row["application_id"]),
        "candidate_id": row["candidate_id"],
        "job_id": int(row["job_id"]),
        "addendum_type": row["addendum_type"],
        "addendum": row["addendum"],
        "window_expires_at": row["window_expires_at"],
        "status": row["status"],
        "rerun_package_id": row["rerun_package_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_ui_event(row: sqlite3.Row) -> Dict[str, Any]:
    metadata_raw = str(row["metadata_json"] or "").strip()
    metadata: Dict[str, Any]
    if metadata_raw:
        try:
            metadata = json.loads(metadata_raw)
        except json.JSONDecodeError:
            metadata = {}
    else:
        metadata = {}
    return {
        "id": int(row["id"]),
        "occurred_at": row["occurred_at"],
        "session_id_hash": row["session_id_hash"],
        "user_role": row["user_role"],
        "user_id_hash": row["user_id_hash"],
        "route": row["route"],
        "surface": row["surface"],
        "event_name": row["event_name"],
        "entity_type": row["entity_type"],
        "entity_id_hash": row["entity_id_hash"],
        "flow_id": row["flow_id"],
        "step_id": row["step_id"],
        "device_class": row["device_class"],
        "viewport_w": int(row["viewport_w"]) if row["viewport_w"] is not None else None,
        "viewport_h": int(row["viewport_h"]) if row["viewport_h"] is not None else None,
        "metadata": metadata,
        "created_at": row["created_at"],
    }


def _row_to_screening_timeline_event(row: sqlite3.Row) -> Dict[str, Any]:
    payload_raw = str(row["payload_json"] or "").strip()
    payload: Dict[str, Any]
    if payload_raw:
        try:
            payload = json.loads(payload_raw)
        except json.JSONDecodeError:
            payload = {}
    else:
        payload = {}
    visibility = str(row["visibility"] or "STRUCTURED")
    event_type = str(row["event_type"] or "")
    phase = str(row["phase"] or "")
    agent_id = row["agent_id"]
    visibility_class = _timeline_visibility_class(event_type, visibility)
    progress = _timeline_progress_metadata(
        phase=phase,
        event_type=event_type,
        agent_id=str(agent_id) if agent_id else None,
        payload=payload,
    )
    if progress:
        phase_progress = str(progress.get("label") or "").strip()
        if phase_progress:
            payload.setdefault("phase_progress", phase_progress)
        if "percent" in progress:
            payload.setdefault("progress_pct", progress["percent"])
    provenance = _json_object(row["provenance_json"] if "provenance_json" in row.keys() else None)
    reason_codes = _json_array(row["reason_codes_json"] if "reason_codes_json" in row.keys() else None)
    return {
        "id": int(row["id"]),
        "screening_id": int(row["screening_id"]),
        "seq": int(row["seq"]),
        "phase": phase,
        "event_type": event_type,
        "standard_event_type": _timeline_standard_event_type(event_type),
        "event_model_version": TIMELINE_EVENT_MODEL_VERSION,
        "agent_id": agent_id,
        "target_agent": row["target_agent"],
        "visibility": visibility,
        "visibility_class": visibility_class,
        "visible_to": _timeline_visible_to(visibility_class),
        "workflow_id": payload.get("workflow_id"),
        "public_workflow_id": payload.get("public_workflow_id"),
        "workflow_state": payload.get("workflow_state"),
        "reason_codes": reason_codes,
        "provenance": provenance,
        "progress": progress,
        "payload": payload,
        "raw_ciphertext": row["raw_ciphertext"],
        "created_at": str(row["created_at"] or ""),
    }


def _row_to_job_closure_event(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "job_id": int(row["job_id"]),
        "closure_review_id": int(row["closure_review_id"]),
        "closed_by_user_id": int(row["closed_by_user_id"]),
        "trigger_type": row["trigger_type"],
        "notification_result": (
            json.loads(row["notification_result_json"]) if row["notification_result_json"] else {}
        ),
        "created_at": row["created_at"],
    }


def _row_to_policy_guardrail_state(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "scope_key": str(row["scope_key"]),
        "status": str(row["status"]),
        "policy_version": str(row["policy_version"]),
        "policy_hash": str(row["policy_hash"]),
        "policy_source": str(row["policy_source"]),
        "window_started_at": str(row["window_started_at"]),
        "window_ended_at": str(row["window_ended_at"]),
        "sample_size": int(row["sample_size"]),
        "acceptance_rate": float(row["acceptance_rate"]),
        "rejection_rate": float(row["rejection_rate"]),
        "escalation_rate": float(row["escalation_rate"]),
        "median_score": float(row["median_score"]),
        "fairness_flag_rate": float(row["fairness_flag_rate"]),
        "triggered_rules": json.loads(row["triggered_rules_json"]) if row["triggered_rules_json"] else [],
        "updated_at": str(row["updated_at"]),
    }


def _row_to_policy_guardrail_incident(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "scope_key": str(row["scope_key"]),
        "status": str(row["status"]),
        "policy_version": str(row["policy_version"]),
        "policy_hash": str(row["policy_hash"]),
        "triggered_rules": json.loads(row["triggered_rules_json"]) if row["triggered_rules_json"] else [],
        "metrics": json.loads(row["metrics_json"]) if row["metrics_json"] else {},
        "resolution_note": str(row["resolution_note"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        "resolved_at": row["resolved_at"],
    }
