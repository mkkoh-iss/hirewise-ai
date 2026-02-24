"""Escalation Agent."""
from __future__ import annotations

import os
from typing import Dict, Any, Tuple

from shared.base import BaseAgent
from shared.schemas import EscalationDecision


def _read_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class EscalationAgent(BaseAgent):
    """Routes decisions: ACCEPT, REJECT, or ESCALATE for human review."""

    def __init__(self):
        super().__init__(name="EscalationAgent")
        # Balanced policy guardrails:
        # - Accept strong candidates at >=70 when fairness/trust risk is clear.
        # - Default to human review for low-fit outcomes.
        # - Auto-reject is opt-in and requires strict hard-gap confidence.
        # - Otherwise escalate.
        self.accept_threshold = 70.0
        self.reject_threshold = 45.0
        self.min_reject_confidence = 0.80
        self.min_reject_mandatory_gaps = 2
        self.min_evidence_confidence = 0.45
        self.enable_auto_reject = _read_bool_env("ESCALATION_ENABLE_AUTO_REJECT", False)

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        matching_score = input_data.get("matching_score", {})
        fairness_audit = input_data.get("fairness_audit", {})

        score = self._normalize_score_100(matching_score.get("score", 0))
        confidence = self._normalize_confidence(matching_score)
        mandatory_missing = self._mandatory_missing_count(matching_score)
        fairness_needs_review = self._fairness_needs_review(fairness_audit)

        action, confidence, reason = self._determine_action(
            score,
            confidence,
            mandatory_missing,
            fairness_needs_review,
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
        fairness_needs_review: bool,
    ) -> Tuple[str, float, str]:
        if fairness_needs_review:
            return ("ESCALATE", max(0.45, confidence), "Fairness review requires manual decision")

        if confidence < self.min_evidence_confidence:
            return (
                "ESCALATE",
                max(0.45, confidence),
                "Evidence confidence is too low for automated accept/reject",
            )

        if score >= self.accept_threshold:
            return (
                "ACCEPT",
                min(0.98, max(confidence, score / 100.0)),
                f"Strong fit score ({score:.1f}/100) with sufficient evidence confidence",
            )

        if score <= self.reject_threshold:
            hard_no_go = (
                self.enable_auto_reject
                and mandatory_missing >= self.min_reject_mandatory_gaps
                and confidence >= self.min_reject_confidence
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

    def _fairness_needs_review(self, fairness_audit: Dict[str, Any]) -> bool:
        if bool(fairness_audit.get("bias_detected", False)):
            return True
        if bool(fairness_audit.get("needs_review", False)):
            return True

        risk_level = str(fairness_audit.get("risk_level") or "").strip().upper()
        if risk_level in {"MEDIUM", "HIGH"}:
            return True

        flags = fairness_audit.get("flags")
        if isinstance(flags, list) and any(str(item).strip() for item in flags):
            return True
        return False
