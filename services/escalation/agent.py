"""Escalation Agent."""
from __future__ import annotations

import os
from typing import Dict, Any, List, Tuple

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
        fairness_needs_review = self._fairness_needs_review(fairness_audit)

        action, confidence, reason, reason_code, decision_path = self._determine_action(
            score,
            confidence,
            fairness_needs_review,
            policy,
            role_family,
        )

        escalation_decision = EscalationDecision(
            action=action,
            confidence=confidence,
            reason=reason,
            reason_code=reason_code,
            decision_path=decision_path,
        )

        return {
            "escalation_decision": escalation_decision.model_dump(),
            "should_escalate": action == "ESCALATE",
        }

    def _determine_action(
        self,
        score: float,
        confidence: float,
        fairness_needs_review: bool,
        policy: Dict[str, float],
        role_family: str,
    ) -> Tuple[str, float, str, str, List[str]]:
        decision_path: List[str] = ["fairness_gate"]
        if fairness_needs_review:
            decision_path.append("fairness_escalate")
            return (
                "ESCALATE",
                max(0.45, confidence),
                "Fairness review requires manual decision",
                "FAIRNESS_REVIEW_REQUIRED",
                decision_path,
            )

        min_evidence_confidence = float(policy["min_evidence_confidence"])
        decision_path.append("evidence_confidence_gate")
        if confidence < min_evidence_confidence:
            decision_path.append("low_evidence_escalate")
            return (
                "ESCALATE",
                max(0.45, confidence),
                "Evidence confidence is too low for automated accept/reject",
                "LOW_EVIDENCE_CONFIDENCE",
                decision_path,
            )

        accept_threshold = float(policy["accept_threshold"])
        min_accept_confidence = float(policy["min_accept_confidence"])
        decision_path.append("accept_threshold_gate")
        if score >= accept_threshold and confidence >= min_accept_confidence:
            decision_path.append("accept")
            return (
                "ACCEPT",
                min(0.98, max(confidence, score / 100.0)),
                (
                    f"Eligibility criteria score ({score:.1f}/100) meets accept threshold "
                    f"for role family {role_family}"
                ),
                "ACCEPT_THRESHOLD_MET",
                decision_path,
            )

        reject_threshold = float(policy["reject_threshold"])
        decision_path.append("reject_threshold_gate")
        if score < reject_threshold:
            if self.enable_auto_reject and confidence >= float(policy["min_reject_confidence"]):
                decision_path.append("reject")
                return (
                    "REJECT",
                    min(0.98, max(confidence, 0.70)),
                    (
                        f"Low eligibility criteria score ({score:.1f}/100) at high confidence "
                        f"for role family {role_family}"
                    ),
                    "REJECT_THRESHOLD_MET_HIGH_CONFIDENCE",
                    decision_path,
                )
            decision_path.append("conservative_low_score_escalate")
            return (
                "ESCALATE",
                max(0.50, confidence),
                "Low eligibility score detected; routed to human review per conservative reject policy",
                "LOW_SCORE_CONSERVATIVE_ESCALATE",
                decision_path,
            )

        decision_path.append("manual_band_escalate")
        return (
            "ESCALATE",
            max(0.55, confidence),
            f"Eligibility score {score:.1f}/100 is in the manual review band",
            "MANUAL_REVIEW_BAND",
            decision_path,
        )

    def _policy_for_role_family(self, role_family: str) -> Dict[str, float]:
        profile = resolve_role_profile(role_family)
        return {
            "accept_threshold": _read_float_env(
                "ESCALATION_ACCEPT_THRESHOLD",
                float(profile.get("accept_threshold", 50.0)),
                minimum=0.0,
                maximum=100.0,
            ),
            "reject_threshold": _read_float_env(
                "ESCALATION_REJECT_THRESHOLD",
                float(profile.get("reject_threshold", 32.0)),
                minimum=0.0,
                maximum=100.0,
            ),
            "min_accept_confidence": _read_float_env(
                "ESCALATION_MIN_ACCEPT_CONFIDENCE",
                0.40,
                minimum=0.0,
                maximum=1.0,
            ),
            "min_reject_confidence": _read_float_env(
                "ESCALATION_MIN_REJECT_CONFIDENCE",
                float(profile.get("min_reject_confidence", 0.75)),
                minimum=0.0,
                maximum=1.0,
            ),
            "min_evidence_confidence": _read_float_env(
                "ESCALATION_MIN_EVIDENCE_CONFIDENCE",
                float(profile.get("min_evidence_confidence", 0.40)),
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

    def _fairness_needs_review(self, fairness_audit: Dict[str, Any]) -> bool:
        if bool(fairness_audit.get("bias_detected", False)):
            return True
        if bool(fairness_audit.get("needs_review", False)):
            return True

        min_risk = str(os.getenv("ESCALATION_FAIRNESS_MIN_RISK", "MEDIUM") or "MEDIUM").strip().upper()
        min_rank = _FAIRNESS_RISK_RANK.get(min_risk, _FAIRNESS_RISK_RANK["MEDIUM"])
        risk_level = str(fairness_audit.get("risk_level") or "").strip().upper()
        risk_rank = _FAIRNESS_RISK_RANK.get(risk_level, _FAIRNESS_RISK_RANK["LOW"])
        return risk_rank >= min_rank
