"""Fairness Review Agent."""
import re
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
        self._criterion_patterns = {
            criterion: re.compile(rf"\b{re.escape(criterion)}\b", re.IGNORECASE)
            for criterion in self.prohibited_criteria
        }
        self._prestige_patterns = (
            re.compile(r"\buniversity prestige\b", re.IGNORECASE),
            re.compile(r"\bivy league\b", re.IGNORECASE),
        )
        self._gap_patterns = (
            re.compile(r"\bemployment gap\b", re.IGNORECASE),
            re.compile(r"\bgap in resume\b", re.IGNORECASE),
        )

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        matching_score = input_data.get("matching_score", {})
        reasoning = matching_score.get("reasoning", "")
        evidence = matching_score.get("evidence", [])
        score = self._normalize_score_100(matching_score.get("score", 0))

        flags = self._check_for_bias(reasoning, evidence)
        bias_detected = len(flags) > 0

        recommendation = self._determine_recommendation(score, bias_detected, flags)
        risk_level = self._determine_risk_level(bias_detected=bias_detected, flags=flags)
        needs_review = risk_level != "LOW"

        fairness_audit = FairnessAudit(
            is_fair=not bias_detected,
            flags=flags,
            bias_detected=bias_detected,
            recommendation=recommendation,
            risk_level=risk_level,
            needs_review=needs_review,
        )

        return {
            "fairness_audit": fairness_audit.model_dump(),
            "audit_passed": not bias_detected,
        }

    def _check_for_bias(self, reasoning: str, evidence: List[str]) -> List[str]:
        flags = []
        combined_text = reasoning + " " + " ".join(str(item) for item in evidence)

        for criterion, pattern in self._criterion_patterns.items():
            if pattern.search(combined_text):
                flags.append(f"Potential reference to protected criterion: {criterion}")

        if any(pattern.search(combined_text) for pattern in self._prestige_patterns):
            flags.append("Potential educational prestige bias detected")

        if any(pattern.search(combined_text) for pattern in self._gap_patterns):
            flags.append("Potential employment gap discrimination detected")

        return flags

    def _normalize_score_100(self, score: Any) -> float:
        if not isinstance(score, (int, float)):
            return 0.0
        normalized = float(score)
        if 0.0 <= normalized <= 1.0:
            normalized *= 100.0
        if normalized < 0:
            return 0.0
        if normalized > 100.0:
            return 100.0
        return normalized

    def _determine_recommendation(self, score: float, bias_detected: bool, flags: List[str]) -> str:
        # Fairness service should not drive direct rejection. It only determines review risk.
        if bias_detected or flags:
            return "ESCALATE"
        # Keep backward-compatible contract for existing consumers.
        return "ACCEPT"

    def _determine_risk_level(self, *, bias_detected: bool, flags: List[str]) -> str:
        if bias_detected:
            return "HIGH"
        if len(flags) >= 2:
            return "MEDIUM"
        if flags:
            return "MEDIUM"
        return "LOW"
