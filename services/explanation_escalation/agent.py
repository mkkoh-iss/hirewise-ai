"""Explanation and Escalation Agents."""
from typing import Dict, Any, Tuple
from shared.base import BaseAgent
from shared.schemas import Explanation, EscalationDecision


class ExplanationAgent(BaseAgent):
    """Translates technical logs into human-readable explanations."""

    def __init__(self):
        super().__init__(name="ExplanationAgent")

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        matching_score = input_data.get("matching_score", {})
        fairness_audit = input_data.get("fairness_audit", {})
        candidate_profile = input_data.get("candidate_profile", {})

        summary = self._generate_summary(
            matching_score.get("score", 0),
            matching_score.get("matched_skills", {}),
            candidate_profile,
        )

        key_points = self._extract_key_points(
            matching_score,
            fairness_audit,
            candidate_profile,
        )

        evidence_citations = matching_score.get("evidence", [])

        explanation = Explanation(
            summary=summary,
            key_points=key_points,
            evidence_citations=evidence_citations,
        )

        return {"explanation": explanation.model_dump()}

    def _generate_summary(self, score: float, matched_skills: Dict, candidate_profile: Dict) -> str:
        skills_str = ", ".join(matched_skills.keys()) if matched_skills else "no matching skills"

        if score >= 80:
            action = "strongly recommended for interview"
        elif score >= 60:
            action = "recommended for human review"
        else:
            action = "not recommended at this time"

        summary = f"""
        Candidate is {action}. 
        Matched critical skills: {skills_str}.
        Overall compatibility score: {score:.1f}/100.
        """
        return summary.strip()

    def _extract_key_points(self, matching_score: Dict, fairness_audit: Dict, candidate_profile: Dict) -> list:
        key_points = []

        matched_skills = matching_score.get("matched_skills", {})
        if matched_skills:
            key_points.append(f"Candidate has {len(matched_skills)} skills matching the job requirements")

        if fairness_audit.get("is_fair", True):
            key_points.append("Decision passed fairness review with no bias indicators")
        else:
            flags = fairness_audit.get("flags", [])
            key_points.append(f"Fairness review flagged: {flags[0] if flags else 'Review recommended'}")

        if candidate_profile.get("experience_summary"):
            key_points.append("Candidate has relevant professional experience")

        return key_points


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
