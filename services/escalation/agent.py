"""Escalation Agent."""
from __future__ import annotations

import os
from typing import Dict, Any, Tuple

from shared.base import BaseAgent
from shared.scoring_profiles import resolve_role_profile, sanitize_role_family
from shared.schemas import EscalationDecision

_FAIRNESS_RISK_RANK: Dict[str, int] = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}


def _read_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _read_float_env(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    if value < minimum:
        return minimum
    if value > maximum:
        return maximum
    return value


class EscalationAgent(BaseAgent):
    """Routes decisions: ACCEPT, REJECT, or ESCALATE for human review."""

    def __init__(self):
        super().__init__(name="EscalationAgent")
        # Keep auto-reject explicitly opt-in regardless of score tuning profile.
        self.enable_auto_reject = _read_bool_env("ESCALATION_ENABLE_AUTO_REJECT", False)

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        matching_score = input_data.get("matching_score", {})
        fairness_audit = input_data.get("fairness_audit", {})
        role_family = sanitize_role_family(matching_score.get("role_family"))
        policy = self._policy_for_role_family(role_family)

        score = self._normalize_score_100(matching_score.get("score", 0))
        confidence = self._normalize_confidence(matching_score)
        mandatory_missing = self._mandatory_missing_count(matching_score)
        mandatory_hard_ratio = self._mandatory_hard_ratio(matching_score)
        fairness_needs_review = self._fairness_needs_review(fairness_audit)

        action, confidence, reason = self._determine_action(
            score,
            confidence,
            mandatory_missing,
            mandatory_hard_ratio,
            fairness_needs_review,
            policy,
            role_family,
        )

        escalation_decision = EscalationDecision(
            action=action,
            confidence=confidence,
            reason=reason,
        )

        return {
            "escalation_decision": escalation_decision.model_dump(),
            "should_escalate": action == "ESCALATE",
        }

    def _determine_action(
        self,
        score: float,
        confidence: float,
        mandatory_missing: int,
        mandatory_hard_ratio: float,
        fairness_needs_review: bool,
        policy: Dict[str, float],
        role_family: str,
    ) -> Tuple[str, float, str]:
        if fairness_needs_review:
            return ("ESCALATE", max(0.45, confidence), "Fairness review requires manual decision")

        min_evidence_confidence = float(policy["min_evidence_confidence"])
        if confidence < min_evidence_confidence:
            return (
                "ESCALATE",
                max(0.45, confidence),
                "Evidence confidence is too low for automated accept/reject",
            )

        hard_accept_floor = float(policy["hard_mandatory_accept_floor"])
        if mandatory_hard_ratio < hard_accept_floor:
            return (
                "ESCALATE",
                max(0.50, confidence),
                (
                    f"Hard mandatory coverage {mandatory_hard_ratio:.2f} is below "
                    f"accept floor {hard_accept_floor:.2f} for role family {role_family}"
                ),
            )

        accept_threshold = float(policy["accept_threshold"])
        if score >= accept_threshold:
            return (
                "ACCEPT",
                min(0.98, max(confidence, score / 100.0)),
                f"Strong fit score ({score:.1f}/100) for role family {role_family}",
            )

        near_accept_margin = float(policy["near_accept_margin"])
        near_accept_threshold = max(0.0, accept_threshold - near_accept_margin)
        near_accept_max_gaps = int(max(0.0, policy["near_accept_max_mandatory_gaps"]))
        near_accept_min_confidence = float(policy["near_accept_min_confidence"])
        if (
            near_accept_margin > 0.0
            and score >= near_accept_threshold
            and mandatory_missing <= near_accept_max_gaps
            and confidence >= near_accept_min_confidence
        ):
            return (
                "ACCEPT",
                min(0.96, max(confidence, 0.62)),
                (
                    f"Borderline fit score ({score:.1f}/100) accepted in near-threshold band "
                    f"for role family {role_family}"
                ),
            )

        reject_threshold = float(policy["reject_threshold"])
        if score <= reject_threshold:
            hard_no_go = (
                self.enable_auto_reject
                and mandatory_missing >= int(policy["min_reject_mandatory_gaps"])
                and confidence >= float(policy["min_reject_confidence"])
            )
            if hard_no_go:
                return (
                    "REJECT",
                    min(0.98, max(confidence, 0.70)),
                    (
                        f"Low fit score ({score:.1f}/100) with {mandatory_missing} unresolved "
                        "mandatory requirement gaps at high confidence"
                    ),
                )
            return (
                "ESCALATE",
                max(0.50, confidence),
                "Low score detected; routed to human review per conservative reject policy",
            )

        return (
            "ESCALATE",
            max(0.55, confidence),
            f"Score {score:.1f}/100 is in the manual review band",
        )

    def _policy_for_role_family(self, role_family: str) -> Dict[str, float]:
        profile = resolve_role_profile(role_family)
        return {
            "accept_threshold": _read_float_env(
                "ESCALATION_ACCEPT_THRESHOLD",
                float(profile.get("accept_threshold", 57.0)),
                minimum=0.0,
                maximum=100.0,
            ),
            "reject_threshold": _read_float_env(
                "ESCALATION_REJECT_THRESHOLD",
                float(profile.get("reject_threshold", 28.0)),
                minimum=0.0,
                maximum=100.0,
            ),
            "min_reject_confidence": _read_float_env(
                "ESCALATION_MIN_REJECT_CONFIDENCE",
                float(profile.get("min_reject_confidence", 0.88)),
                minimum=0.0,
                maximum=1.0,
            ),
            "min_reject_mandatory_gaps": _read_float_env(
                "ESCALATION_MIN_REJECT_MANDATORY_GAPS",
                float(profile.get("min_reject_mandatory_gaps", 3.0)),
                minimum=0.0,
                maximum=20.0,
            ),
            "min_evidence_confidence": _read_float_env(
                "ESCALATION_MIN_EVIDENCE_CONFIDENCE",
                float(profile.get("min_evidence_confidence", 0.30)),
                minimum=0.0,
                maximum=1.0,
            ),
            "hard_mandatory_accept_floor": _read_float_env(
                "ESCALATION_HARD_MANDATORY_ACCEPT_FLOOR",
                float(profile.get("hard_mandatory_accept_floor", 0.15)),
                minimum=0.0,
                maximum=1.0,
            ),
            "near_accept_margin": _read_float_env(
                "ESCALATION_NEAR_ACCEPT_MARGIN",
                float(profile.get("near_accept_margin", 0.0)),
                minimum=0.0,
                maximum=20.0,
            ),
            "near_accept_max_mandatory_gaps": _read_float_env(
                "ESCALATION_NEAR_ACCEPT_MAX_MANDATORY_GAPS",
                float(profile.get("near_accept_max_mandatory_gaps", 0.0)),
                minimum=0.0,
                maximum=20.0,
            ),
            "near_accept_min_confidence": _read_float_env(
                "ESCALATION_NEAR_ACCEPT_MIN_CONFIDENCE",
                float(profile.get("near_accept_min_confidence", 0.5)),
                minimum=0.0,
                maximum=1.0,
            ),
        }

    def _normalize_score_100(self, score: Any) -> float:
        if not isinstance(score, (int, float)):
            return 0.0
        normalized = float(score)
        if 0.0 <= normalized <= 1.0:
            normalized *= 100.0
        if normalized < 0.0:
            return 0.0
        if normalized > 100.0:
            return 100.0
        return normalized

    def _normalize_confidence(self, matching_score: Dict[str, Any]) -> float:
        raw = matching_score.get("evidence_confidence", matching_score.get("confidence"))
        if isinstance(raw, (int, float)):
            value = float(raw)
            if value > 1.0:
                value = value / 100.0
            return max(0.0, min(1.0, value))
        score = self._normalize_score_100(matching_score.get("score", 0))
        return max(0.0, min(1.0, score / 100.0))

    def _mandatory_missing_count(self, matching_score: Dict[str, Any]) -> int:
        missing = matching_score.get("missing_skills")
        if not isinstance(missing, dict):
            return 0
        mandatory = missing.get("mandatory")
        if isinstance(mandatory, list):
            return len([item for item in mandatory if str(item).strip()])
        return 0

    def _mandatory_hard_ratio(self, matching_score: Dict[str, Any]) -> float:
        score_components = matching_score.get("score_components")
        if not isinstance(score_components, dict):
            return 1.0
        mandatory = score_components.get("skills_mandatory")
        if not isinstance(mandatory, dict):
            return 1.0
        ratio = mandatory.get("hard_coverage_ratio")
        if isinstance(ratio, (int, float)):
            value = float(ratio)
            if value < 0.0:
                return 0.0
            if value > 1.0:
                return 1.0
            return value
        return 1.0

    def _fairness_needs_review(self, fairness_audit: Dict[str, Any]) -> bool:
        if bool(fairness_audit.get("bias_detected", False)):
            return True
        if bool(fairness_audit.get("needs_review", False)):
            return True

        min_risk = str(os.getenv("ESCALATION_FAIRNESS_MIN_RISK", "HIGH") or "HIGH").strip().upper()
        min_rank = _FAIRNESS_RISK_RANK.get(min_risk, _FAIRNESS_RISK_RANK["HIGH"])
        risk_level = str(fairness_audit.get("risk_level") or "").strip().upper()
        risk_rank = _FAIRNESS_RISK_RANK.get(risk_level, _FAIRNESS_RISK_RANK["LOW"])
        return risk_rank >= min_rank
