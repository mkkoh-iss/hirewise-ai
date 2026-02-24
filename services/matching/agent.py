"""Candidate Matching Agent."""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

from shared.base import BaseAgent
from shared.schemas import MatchingResponse

from .graph import graph
from .state import AgentState


class MatchingAgent(BaseAgent):
    """Evaluates alignment between job requirements and candidate profile."""

    def __init__(self):
        super().__init__(name="MatchingAgent")

    async def execute(self, state: AgentState) -> Dict[str, Any]:
        state = await graph.ainvoke(state)

        score = float(state.get("score", 0.0) or 0.0)
        score_components = state.get("score_components", {})
        role_family = str(
            state.get("role_family")
            or (
                score_components.get("skills_mandatory", {}).get("role_family")
                if isinstance(score_components, dict)
                else ""
            )
            or "generalist"
        )
        scoring_profile = str(state.get("scoring_profile") or role_family)
        missing_skills = self._normalize_missing_skills(state.get("missing_skills", {}))
        matched_skills = self._collect_matched_skills(state)
        candidate_profile = state.get("candidate_profile", {})
        insufficient_evidence_reasons = self._insufficient_evidence_reasons(
            candidate_profile=candidate_profile,
            score_components=score_components,
        )
        evidence = self._build_evidence(
            score=score,
            score_components=score_components,
            missing_skills=missing_skills,
            matched_skills=matched_skills,
            reasoning=str(state.get("reasoning", "") or ""),
        )
        confidence = self._estimate_confidence(
            score=score,
            missing_skills=missing_skills,
            insufficient_evidence_reasons=insufficient_evidence_reasons,
            score_components=score_components,
        )

        payload = MatchingResponse(
            score=score,
            score_components=score_components,
            missing_skills=missing_skills,
            reasoning=str(state.get("reasoning", "") or ""),
            matched_skills=matched_skills,
            evidence=evidence,
            confidence=confidence,
            evidence_confidence=confidence,
            insufficient_evidence_reasons=insufficient_evidence_reasons,
            role_family=role_family,
            scoring_profile=scoring_profile,
        ).model_dump()
        return {"matching_score": payload}

    def _normalize_missing_skills(self, raw: Any) -> Dict[str, List[str]]:
        normalized: Dict[str, List[str]] = {"mandatory": [], "preferred": []}
        if not isinstance(raw, dict):
            return normalized

        for key in ("mandatory", "preferred"):
            value = raw.get(key)
            if isinstance(value, list):
                items = [str(item).strip().lower() for item in value if str(item).strip()]
            elif isinstance(value, str):
                items = [part.strip().lower() for part in value.split(",") if part.strip()]
            else:
                items = []
            normalized[key] = sorted(set(items))
        return normalized

    def _collect_matched_skills(self, state: AgentState) -> Dict[str, str]:
        candidate_profile = state.get("candidate_profile", {})
        requirements = state.get("structured_job_requirements", {})
        candidate_skills = self._skill_set(candidate_profile.get("skills", []))

        matched: Dict[str, str] = {}
        mandatory = self._skill_list(requirements.get("mandatory_skills", []))
        preferred = self._skill_list(requirements.get("preferred_skills", []))

        for skill in mandatory:
            if skill in candidate_skills:
                matched[skill] = "mandatory"
        for skill in preferred:
            if skill in candidate_skills and skill not in matched:
                matched[skill] = "preferred"
        return matched

    def _build_evidence(
        self,
        *,
        score: float,
        score_components: Any,
        missing_skills: Dict[str, List[str]],
        matched_skills: Dict[str, str],
        reasoning: str,
    ) -> List[str]:
        evidence: List[str] = []
        component_labels = {
            "skills_mandatory": "Mandatory Skills",
            "skills_preferred": "Preferred Skills",
            "experience": "Experience",
            "education": "Education",
        }
        mandatory_matched = sum(1 for category in matched_skills.values() if category == "mandatory")
        preferred_matched = sum(1 for category in matched_skills.values() if category == "preferred")
        evidence.append(f"Mandatory matched skills: {mandatory_matched}")
        evidence.append(f"Preferred matched skills: {preferred_matched}")

        mandatory_missing = missing_skills.get("mandatory", [])
        preferred_missing = missing_skills.get("preferred", [])
        if mandatory_missing:
            evidence.append(f"Missing mandatory skills: {', '.join(mandatory_missing)}")
        else:
            evidence.append("No missing mandatory skills detected")
        if preferred_missing:
            evidence.append(f"Missing preferred skills: {', '.join(preferred_missing)}")

        if isinstance(score_components, dict):
            for component in ("skills_mandatory", "skills_preferred", "experience", "education"):
                value = score_components.get(component)
                if not isinstance(value, dict):
                    continue
                raw_score = value.get("score", 0.0)
                raw_weight = value.get("weight", 0.0)
                try:
                    component_score = float(raw_score)
                    component_weight = float(raw_weight)
                except (TypeError, ValueError):
                    continue
                evidence.append(
                    f"{component_labels.get(component, component)} contribution: {component_score:.2f}/{component_weight:.2f}"
                )

        if reasoning.strip():
            evidence.append(f"Reasoning summary: {reasoning.strip()[:240]}")
        evidence.append(f"Overall fit score: {score:.2f}")
        return evidence

    def _estimate_confidence(
        self,
        *,
        score: float,
        missing_skills: Dict[str, List[str]],
        insufficient_evidence_reasons: List[str],
        score_components: Any,
    ) -> float:
        normalized_score = score / 100.0 if score > 1.0 else score
        normalized_score = max(0.0, min(1.0, float(normalized_score)))
        # Confidence tracks evidence completeness more than absolute score so
        # low/intermediate scores can still be handled decisively when signals are strong.
        confidence = 0.40 + (0.60 * normalized_score)
        mandatory_missing = len(missing_skills.get("mandatory", []))
        if mandatory_missing > 0:
            confidence = max(0.05, confidence - min(0.18, mandatory_missing * 0.04))
        if isinstance(score_components, dict):
            mandatory_component = score_components.get("skills_mandatory")
            if isinstance(mandatory_component, dict):
                hard_ratio = mandatory_component.get("hard_coverage_ratio")
                if isinstance(hard_ratio, (int, float)) and float(hard_ratio) < 0.5:
                    confidence = max(0.05, confidence - min(0.08, (0.5 - float(hard_ratio)) * 0.20))
        if insufficient_evidence_reasons:
            confidence = max(0.05, confidence - min(0.15, len(insufficient_evidence_reasons) * 0.05))
        return round(max(0.0, min(1.0, confidence)), 4)

    def _insufficient_evidence_reasons(
        self,
        *,
        candidate_profile: Any,
        score_components: Any,
    ) -> List[str]:
        reasons: List[str] = []
        if not isinstance(candidate_profile, dict):
            return ["Candidate profile was unavailable"]

        experience_years = candidate_profile.get("experience_years")
        if not isinstance(experience_years, (int, float)) or float(experience_years) <= 0.0:
            reasons.append("Experience duration could not be reliably inferred")

        education_level = str(candidate_profile.get("education_level") or "").strip()
        school = str(candidate_profile.get("school") or "").strip()
        if not education_level and not school:
            reasons.append("Education metadata was incomplete")

        if isinstance(score_components, dict):
            education_component = score_components.get("education")
            if isinstance(education_component, dict) and not bool(education_component.get("available", True)):
                reasons.append("Education signals were unavailable and defaulted conservatively")

        return reasons

    def _skill_set(self, raw: Any) -> set[str]:
        return set(self._skill_list(raw))

    def _skill_list(self, raw: Any) -> List[str]:
        if not isinstance(raw, Iterable) or isinstance(raw, (str, bytes)):
            return []
        skills: List[str] = []
        seen: set[str] = set()
        for item in raw:
            cleaned = str(item).strip().lower()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            skills.append(cleaned)
        return skills
