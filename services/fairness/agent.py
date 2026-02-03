"""Fairness Review Agent."""
from typing import Dict, Any, List
from shared.base import BaseAgent
from shared.schemas import FairnessAudit


class FairnessAgent(BaseAgent):
    """Audits decisions for bias and fairness concerns."""

    def __init__(self):
        super().__init__(name="FairnessAgent")
        self.prohibited_criteria = [
            "age",
            "gender",
            "race",
            "ethnicity",
            "religion",
            "disability",
            "marital status",
            "national origin",
        ]

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        matching_score = input_data.get("matching_score", {})
        reasoning = matching_score.get("reasoning", "")
        evidence = matching_score.get("evidence", [])
        score = matching_score.get("score", 0)

        flags = self._check_for_bias(reasoning, evidence)
        bias_detected = len(flags) > 0

        recommendation = self._determine_recommendation(score, bias_detected, flags)

        fairness_audit = FairnessAudit(
            is_fair=not bias_detected,
            flags=flags,
            bias_detected=bias_detected,
            recommendation=recommendation,
        )

        return {
            "fairness_audit": fairness_audit.model_dump(),
            "audit_passed": not bias_detected,
        }

    def _check_for_bias(self, reasoning: str, evidence: List[str]) -> List[str]:
        flags = []
        combined_text = (reasoning + " " + " ".join(evidence)).lower()

        for criterion in self.prohibited_criteria:
            if criterion in combined_text:
                flags.append(f"Potential reference to protected criterion: {criterion}")

        if "university prestige" in combined_text or "ivy league" in combined_text:
            flags.append("Potential educational prestige bias detected")

        if "employment gap" in combined_text or "gap in resume" in combined_text:
            flags.append("Potential employment gap discrimination detected")

        return flags

    def _determine_recommendation(self, score: float, bias_detected: bool, flags: List[str]) -> str:
        if bias_detected:
            return "ESCALATE"

        if score >= 80:
            return "ACCEPT"
        if score >= 60:
            return "ESCALATE"
        return "REJECT"
