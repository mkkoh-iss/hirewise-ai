"""Escalation Agent."""
from typing import Dict, Any, Tuple
from shared.base import BaseAgent
from shared.schemas import EscalationDecision


class EscalationAgent(BaseAgent):
    """Routes decisions: ACCEPT, REJECT, or ESCALATE for human review."""

    def __init__(self):
        super().__init__(name="EscalationAgent")
        self.accept_threshold = 80.0
        self.reject_threshold = 50.0

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        matching_score = input_data.get("matching_score", {})
        fairness_audit = input_data.get("fairness_audit", {})

        score = matching_score.get("score", 0)
        bias_detected = fairness_audit.get("bias_detected", False)
        fairness_recommendation = fairness_audit.get("recommendation", "ESCALATE")

        action, confidence, reason = self._determine_action(
            score,
            bias_detected,
            fairness_recommendation,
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

    def _determine_action(self, score: float, bias_detected: bool, fairness_rec: str) -> Tuple[str, float, str]:
        if bias_detected:
            return ("ESCALATE", 0.5, "Fairness concerns require human review")

        if fairness_rec == "ESCALATE":
            confidence = score / 100.0
            reason = f"Score {score:.1f}/100 falls in review range (50-80)"
            return ("ESCALATE", confidence, reason)

        if fairness_rec == "ACCEPT":
            confidence = min(score / 100.0, 0.95)
            reason = f"Strong match ({score:.1f}/100) with no fairness concerns"
            return ("ACCEPT", confidence, reason)

        if fairness_rec == "REJECT":
            confidence = 1.0 - (score / 100.0)
            reason = f"Insufficient match ({score:.1f}/100) against requirements"
            return ("REJECT", confidence, reason)

        return ("ESCALATE", 0.5, "Unable to determine clear recommendation")
