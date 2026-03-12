"""Shared helpers for spec-driven final disposition policy."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

_FAIRNESS_CATEGORY_SCORES: dict[str, float] = {
    "LOW": 20.0,
    "MEDIUM": 50.0,
    "HIGH": 80.0,
    "CRITICAL": 100.0,
}
_ESCALATION_CATEGORIES = {
    "BORDERLINE",
    "EVIDENCE",
    "FAIRNESS",
    "OPERATIONS",
    "POLICY",
}
_HUMAN_REVIEW_SLA_DEFAULTS: dict[str, dict[str, Any]] = {
    "BORDERLINE": {
        "queue_tier": "STANDARD",
        "priority": "P3",
        "target_minutes": 480,
    },
    "EVIDENCE": {
        "queue_tier": "STANDARD",
        "priority": "P2",
        "target_minutes": 240,
    },
    "FAIRNESS": {
        "queue_tier": "PRIORITY",
        "priority": "P1",
        "target_minutes": 120,
    },
    "OPERATIONS": {
        "queue_tier": "EXPEDITED",
        "priority": "P0",
        "target_minutes": 60,
    },
    "POLICY": {
        "queue_tier": "PRIORITY",
        "priority": "P1",
        "target_minutes": 120,
    },
}


def normalize_percentage(value: Any) -> float | None:
    if not isinstance(value, (int, float)):
        return None
    normalized = float(value)
    if 0.0 <= normalized <= 1.0:
        normalized *= 100.0
    if normalized < 0.0:
        return 0.0
    if normalized > 100.0:
        return 100.0
    return normalized


def fairness_category_score(value: Any, *, default: float | None = None) -> float | None:
    normalized = str(value or "").strip().upper()
    if normalized in _FAIRNESS_CATEGORY_SCORES:
        return _FAIRNESS_CATEGORY_SCORES[normalized]
    return default


def normalize_escalation_category(value: Any, *, default: str = "BORDERLINE") -> str:
    normalized = str(value or "").strip().upper()
    if normalized in _ESCALATION_CATEGORIES:
        return normalized
    return default


def derive_escalation_category(
    *,
    reason_code: Any = None,
    action: Any = None,
    decision_path: Any = None,
) -> str:
    normalized_reason_code = str(reason_code or "").strip().upper()
    normalized_action = str(action or "").strip().upper()
    normalized_path = [str(step or "").strip().lower() for step in decision_path or [] if str(step or "").strip()]

    if normalized_reason_code.startswith("FAIRNESS") or any("fairness" in step for step in normalized_path):
        return "FAIRNESS"
    if normalized_reason_code in {
        "LOW_EVIDENCE_CONFIDENCE",
        "INSUFFICIENT_EVIDENCE",
        "MANUAL_REVIEW_BAND",
    }:
        return "EVIDENCE"
    if (
        "EVIDENCE" in normalized_reason_code
        or "CONFIDENCE" in normalized_reason_code
        or "MANDATORY_GAP" in normalized_reason_code
        or any("confidence" in step or "evidence" in step or "mandatory_gap" in step for step in normalized_path)
    ):
        return "EVIDENCE"
    if (
        normalized_reason_code.endswith("_MISSING")
        or normalized_reason_code.endswith("_FAILED")
        or "UNAVAILABLE" in normalized_reason_code
        or "DEGRADED" in normalized_reason_code
        or "ERROR" in normalized_reason_code
        or any("degraded" in step or "missing" in step or "failed" in step for step in normalized_path)
    ):
        return "OPERATIONS"
    if (
        normalized_reason_code.startswith("SPEC_POLICY")
        or "POLICY" in normalized_reason_code
        or normalized_reason_code == "AUTO_REJECT_DISABLED"
        or any("policy" in step for step in normalized_path)
    ):
        return "POLICY"
    if normalized_action == "ESCALATE":
        return "BORDERLINE"
    return "POLICY"


def _parse_utc_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def build_human_review_sla(
    category: Any,
    *,
    created_at: Any = None,
    resolved_at: Any = None,
    review_status: Any = None,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_category = normalize_escalation_category(category)
    defaults = dict(_HUMAN_REVIEW_SLA_DEFAULTS[normalized_category])
    base_payload = dict(base or {})

    queue_tier = str(base_payload.get("queue_tier") or defaults["queue_tier"]).strip().upper()
    priority = str(base_payload.get("priority") or defaults["priority"]).strip().upper()
    target_minutes_raw = base_payload.get("target_minutes")
    try:
        target_minutes = int(target_minutes_raw)
    except (TypeError, ValueError):
        target_minutes = int(defaults["target_minutes"])
    if target_minutes <= 0:
        target_minutes = int(defaults["target_minutes"])

    created_dt = _parse_utc_datetime(created_at)
    resolved_dt = _parse_utc_datetime(resolved_at)
    due_dt = created_dt + timedelta(minutes=target_minutes) if created_dt else None
    status_hint = str(review_status or "").strip().upper()
    if resolved_dt is not None:
        sla_status = "MET" if due_dt is None or resolved_dt <= due_dt else "BREACHED"
    elif due_dt is not None:
        sla_status = "BREACHED" if datetime.now(timezone.utc) > due_dt else "OPEN"
    elif status_hint == "RESOLVED":
        sla_status = "MET"
    else:
        sla_status = "UNKNOWN"

    policy_ref = str(base_payload.get("policy_ref") or f"human_escalation_ops_v1:{normalized_category.lower()}")
    return {
        "policy_ref": policy_ref[:120],
        "queue_tier": queue_tier[:40],
        "priority": priority[:20],
        "target_minutes": target_minutes,
        "due_at": due_dt.isoformat() if due_dt else "",
        "status": sla_status,
    }


def derive_fairness_risk_score(
    *,
    fairness_risk: Any = None,
    risk_level: Any = None,
    fairness_risk_score: Any = None,
    fairness_penalty_points: Any = None,
    bias_detected: bool = False,
    needs_review: bool = False,
) -> float:
    candidates: list[float] = []

    explicit_score = normalize_percentage(fairness_risk_score)
    if explicit_score is not None:
        candidates.append(explicit_score)

    categorical_score = fairness_category_score(fairness_risk, default=None)
    if categorical_score is None:
        categorical_score = fairness_category_score(risk_level, default=None)
    if categorical_score is not None:
        candidates.append(categorical_score)

    if isinstance(fairness_penalty_points, (int, float)):
        penalty_value = float(fairness_penalty_points)
        # Fairness penalties are modeled as raw points on a 0-15 rubric. A small
        # point deduction should not be normalized as if it were a percentage.
        if 0.0 <= penalty_value <= 15.0:
            penalty_score = (penalty_value / 15.0) * 100.0
        else:
            penalty_score = normalize_percentage(penalty_value)
            if penalty_score is None:
                penalty_score = 0.0
        candidates.append(max(0.0, min(100.0, penalty_score)))

    if bias_detected:
        candidates.append(_FAIRNESS_CATEGORY_SCORES["HIGH"])
    if needs_review:
        candidates.append(_FAIRNESS_CATEGORY_SCORES["MEDIUM"])

    if not candidates:
        return _FAIRNESS_CATEGORY_SCORES["LOW"]
    return round(max(candidates), 4)


def _read_bool_env(*names: str, default: bool) -> bool:
    for name in names:
        raw = os.getenv(name)
        if raw is None:
            continue
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    return default


def _read_float_env(*names: str, default: float, minimum: float, maximum: float) -> float:
    for name in names:
        raw = os.getenv(name)
        if raw is None:
            continue
        try:
            value = float(raw.strip())
        except ValueError:
            continue
        return max(minimum, min(maximum, value))
    return default


@dataclass(frozen=True)
class DecisionPolicyConfig:
    strong_candidate_score_min: float
    strong_candidate_confidence_min: float
    strong_candidate_fairness_max: float
    accept_score_min: float
    reject_score_below: float
    auto_decision_confidence_min: float
    auto_escalate_confidence_below: float
    auto_decision_fairness_max: float
    auto_escalate_fairness_at_or_above: float
    enable_auto_reject: bool
    version: str = "spec_policy_v1"


@lru_cache(maxsize=1)
def get_decision_policy_config() -> DecisionPolicyConfig:
    legacy_fairness_floor = fairness_category_score(os.getenv("ESCALATION_FAIRNESS_MIN_RISK"), default=80.0)
    return DecisionPolicyConfig(
        strong_candidate_score_min=_read_float_env(
            "DECISION_POLICY_STRONG_CANDIDATE_SCORE_MIN",
            default=80.0,
            minimum=0.0,
            maximum=100.0,
        ),
        strong_candidate_confidence_min=_read_float_env(
            "DECISION_POLICY_STRONG_CANDIDATE_CONFIDENCE_MIN",
            default=75.0,
            minimum=0.0,
            maximum=100.0,
        ),
        strong_candidate_fairness_max=_read_float_env(
            "DECISION_POLICY_STRONG_CANDIDATE_FAIRNESS_MAX",
            default=25.0,
            minimum=0.0,
            maximum=100.0,
        ),
        accept_score_min=_read_float_env(
            "DECISION_POLICY_ACCEPT_SCORE_MIN",
            default=80.0,
            minimum=0.0,
            maximum=100.0,
        ),
        reject_score_below=_read_float_env(
            "DECISION_POLICY_REJECT_SCORE_BELOW",
            default=60.0,
            minimum=0.0,
            maximum=100.0,
        ),
        auto_decision_confidence_min=_read_float_env(
            "DECISION_POLICY_AUTO_DECISION_CONFIDENCE_MIN",
            default=75.0,
            minimum=0.0,
            maximum=100.0,
        ),
        auto_escalate_confidence_below=_read_float_env(
            "DECISION_POLICY_AUTO_ESCALATE_CONFIDENCE_BELOW",
            default=60.0,
            minimum=0.0,
            maximum=100.0,
        ),
        auto_decision_fairness_max=_read_float_env(
            "DECISION_POLICY_AUTO_DECISION_FAIRNESS_MAX",
            default=50.0,
            minimum=0.0,
            maximum=100.0,
        ),
        auto_escalate_fairness_at_or_above=_read_float_env(
            "DECISION_POLICY_AUTO_ESCALATE_FAIRNESS_AT_OR_ABOVE",
            default=legacy_fairness_floor,
            minimum=0.0,
            maximum=100.0,
        ),
        enable_auto_reject=_read_bool_env(
            "DECISION_POLICY_ENABLE_AUTO_REJECT",
            "ESCALATION_ENABLE_AUTO_REJECT",
            default=True,
        ),
    )
