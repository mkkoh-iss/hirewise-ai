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
        self._pronoun_patterns = (
            re.compile(r"\bhe\b", re.IGNORECASE),
            re.compile(r"\bshe\b", re.IGNORECASE),
            re.compile(r"\bhim\b", re.IGNORECASE),
            re.compile(r"\bher\b", re.IGNORECASE),
        )
        self._feature_name_patterns = (
            re.compile(r"age", re.IGNORECASE),
            re.compile(r"gender", re.IGNORECASE),
            re.compile(r"race", re.IGNORECASE),
            re.compile(r"religion", re.IGNORECASE),
            re.compile(r"marital", re.IGNORECASE),
            re.compile(r"national[_\s]?origin", re.IGNORECASE),
        )

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        matching_score = input_data.get("matching_score", {})
        candidate_profile = input_data.get("candidate_profile", {})
        reasoning = matching_score.get("reasoning", "")
        evidence = matching_score.get("evidence", [])
        score = self._normalize_score_100(matching_score.get("score", 0))

        flags = self._check_for_bias(
            reasoning,
            evidence,
            matching_score=matching_score,
            candidate_profile=candidate_profile,
        )
        hard_flags, soft_flags = self._partition_flags(flags)
        bias_detected = len(hard_flags) > 0

        recommendation = self._determine_recommendation(score, bias_detected, hard_flags, soft_flags)
        risk_level = self._determine_risk_level(hard_flags=hard_flags, soft_flags=soft_flags)
        needs_review = risk_level == "HIGH"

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

    def _check_for_bias(
        self,
        reasoning: str,
        evidence: List[str],
        *,
        matching_score: Dict[str, Any],
        candidate_profile: Dict[str, Any],
    ) -> List[str]:
        flags: List[str] = []
        combined_text = reasoning + " " + " ".join(str(item) for item in evidence)
        lowered = combined_text.lower()

        for criterion, pattern in self._criterion_patterns.items():
            if pattern.search(combined_text):
                flags.append(f"Potential reference to protected criterion: {criterion}")

        if any(pattern.search(combined_text) for pattern in self._prestige_patterns):
            flags.append("Potential educational prestige bias detected")

        if any(pattern.search(combined_text) for pattern in self._gap_patterns):
            flags.append("Potential employment gap discrimination detected")

        if any(pattern.search(combined_text) for pattern in self._pronoun_patterns):
            flags.append("Counterfactual invariance risk: gendered pronouns appear in decision rationale")

        candidate_name = ""
        if isinstance(candidate_profile, dict):
            candidate_name = str(candidate_profile.get("candidate_name") or "").strip().lower()
        if candidate_name and len(candidate_name) >= 3 and candidate_name in lowered:
            flags.append("Counterfactual invariance risk: candidate name appears in decision rationale")

        flags.extend(self._feature_audit_flags(matching_score))
        return sorted(set(flags))

    def _partition_flags(self, flags: List[str]) -> tuple[List[str], List[str]]:
        hard_flags: List[str] = []
        soft_flags: List[str] = []
        for flag in flags:
            normalized = str(flag or "").strip().lower()
            if not normalized:
                continue
            if normalized.startswith("potential reference to protected criterion:"):
                hard_flags.append(flag)
                continue
            if normalized.startswith("feature audit flag:"):
                hard_flags.append(flag)
                continue
            soft_flags.append(flag)
        return hard_flags, soft_flags

    def _feature_audit_flags(self, matching_score: Dict[str, Any]) -> List[str]:
        score_components = matching_score.get("score_components")
        if not isinstance(score_components, dict):
            return []
        flags: List[str] = []
        for key, value in score_components.items():
            key_text = str(key or "")
            if not key_text:
                continue
            if any(pattern.search(key_text) for pattern in self._feature_name_patterns):
                score_value = None
                if isinstance(value, dict) and isinstance(value.get("score"), (int, float)):
                    score_value = float(value.get("score"))
                if score_value is None or score_value > 0.0:
                    flags.append(f"Feature audit flag: protected criterion-like feature key present: {key_text}")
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

    def _determine_recommendation(
        self,
        score: float,
        bias_detected: bool,
        hard_flags: List[str],
        soft_flags: List[str],
    ) -> str:
        # Fairness service should not drive direct rejection. It only determines review risk.
        if bias_detected or hard_flags:
            return "ESCALATE"
        if len(soft_flags) >= 2 and score < 65.0:
            return "ESCALATE"
        # Keep backward-compatible contract for existing consumers.
        return "ACCEPT"

    def _determine_risk_level(self, *, hard_flags: List[str], soft_flags: List[str]) -> str:
        if hard_flags:
            return "HIGH"
        if len(soft_flags) >= 2:
            return "MEDIUM"
        return "LOW"
