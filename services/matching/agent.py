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
        eligibility_components = (
            state.get("eligibility_components")
            if isinstance(state.get("eligibility_components"), dict)
            else {}
        )
        criteria_version = str(state.get("criteria_version") or "eligibility_v1")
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
            eligibility_components=eligibility_components,
            missing_skills=missing_skills,
            matched_skills=matched_skills,
            reasoning=str(state.get("reasoning", "") or ""),
        )
        confidence = self._estimate_confidence(
            score=score,
            insufficient_evidence_reasons=insufficient_evidence_reasons,
            score_components=score_components,
            eligibility_components=eligibility_components,
        )

        payload = MatchingResponse(
            score=score,
            merit_score=score,
            score_components=score_components,
            eligibility_components=eligibility_components,
            criteria_version=criteria_version,
            missing_skills=missing_skills,
            reasoning=str(state.get("reasoning", "") or ""),
            matched_skills=matched_skills,
            matched_evidence=self._build_matched_evidence(matched_skills),
            evidence=evidence,
            confidence=confidence,
            evidence_confidence=confidence,
            insufficient_evidence_reasons=insufficient_evidence_reasons,
            role_family=role_family,
            scoring_profile=scoring_profile,
        ).model_dump()
        analysis_runtime = state.get("analysis_runtime")
        return {
            "matching_score": payload,
            "review": state.get("review", {}),
            "analysis_runtime": analysis_runtime if isinstance(analysis_runtime, dict) else {},
        }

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
        mandatory = self._skill_list(
            requirements.get("mandatory_skills", []) or requirements.get("primary_skills", [])
        )
        preferred = self._skill_list(
            requirements.get("preferred_skills", []) or requirements.get("additional_skills", [])
        )
        nice_to_have = self._skill_list(requirements.get("nice_to_have", []))

        for skill in mandatory:
            if skill in candidate_skills:
                matched[skill] = "primary"
        for skill in preferred:
            if skill in candidate_skills and skill not in matched:
                matched[skill] = "additional"
        for skill in nice_to_have:
            if skill in candidate_skills and skill not in matched:
                matched[skill] = "additional"
        return matched

    def _build_evidence(
        self,
        *,
        score: float,
        score_components: Any,
        eligibility_components: Dict[str, Dict[str, Any]],
        missing_skills: Dict[str, List[str]],
        matched_skills: Dict[str, str],
        reasoning: str,
    ) -> List[str]:
        evidence: List[str] = []
        component_labels = {
            "skills_mandatory": "Primary Skill Evidence",
            "skills_preferred": "Additional Skill Evidence",
            "experience": "Experience",
            "education": "Education",
        }
        mandatory_matched = sum(1 for category in matched_skills.values() if category == "primary")
        preferred_matched = sum(1 for category in matched_skills.values() if category == "additional")
        evidence.append(f"Primary matched skills: {mandatory_matched}")
        evidence.append(f"Additional matched skills: {preferred_matched}")

        mandatory_missing = missing_skills.get("mandatory", [])
        preferred_missing = missing_skills.get("preferred", [])
        if mandatory_missing:
            evidence.append(f"Primary-skill gaps (compatibility list): {', '.join(mandatory_missing)}")
        else:
            evidence.append("No primary-skill gaps detected")
        if preferred_missing:
            evidence.append(f"Additional-skill gaps: {', '.join(preferred_missing)}")

        if isinstance(eligibility_components, dict) and eligibility_components:
            criteria_labels = {
                "capability_coverage": "Capability Coverage",
                "transferable_readiness": "Transferable Readiness",
                "experience_alignment": "Experience Alignment",
                "impact_evidence": "Impact Evidence",
                "learnability_signal": "Learnability Signal",
                "collaboration_signal": "Collaboration Signal",
            }
            for key in (
                "capability_coverage",
                "transferable_readiness",
                "experience_alignment",
                "impact_evidence",
                "learnability_signal",
                "collaboration_signal",
            ):
                payload = eligibility_components.get(key)
                if not isinstance(payload, dict):
                    continue
                raw_score = payload.get("score", 0.0)
                raw_weight = payload.get("weight", 0.0)
                try:
                    component_score = float(raw_score)
                    component_weight = float(raw_weight)
                except (TypeError, ValueError):
                    continue
                evidence.append(
                    f"{criteria_labels.get(key, key)} contribution: {component_score:.2f}/{component_weight:.2f}"
                )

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

    def _build_matched_evidence(self, matched_skills: Dict[str, str]) -> List[str]:
        evidence: List[str] = []
        for skill, category in matched_skills.items():
            label = "primary" if category == "primary" else "additional"
            evidence.append(f"{skill}: {label}")
        return evidence[:24]

    def _estimate_confidence(
        self,
        *,
        score: float,
        insufficient_evidence_reasons: List[str],
        score_components: Any,
        eligibility_components: Dict[str, Dict[str, Any]],
    ) -> float:
        available_legacy = 0
        if isinstance(score_components, dict):
            for key in ("skills_mandatory", "skills_preferred", "experience", "education"):
                value = score_components.get(key)
                if isinstance(value, dict) and isinstance(value.get("score"), (int, float)):
                    available_legacy += 1
        available_criteria = 0
        if isinstance(eligibility_components, dict):
            for payload in eligibility_components.values():
                if isinstance(payload, dict) and isinstance(payload.get("score"), (int, float)):
                    available_criteria += 1
        evidence_completeness = min(1.0, ((available_legacy / 4.0) * 0.5) + ((available_criteria / 6.0) * 0.5))
        
        confidence = 0.50 + (0.50 * evidence_completeness)
        if insufficient_evidence_reasons:
            confidence -= min(0.40, len(insufficient_evidence_reasons) * 0.15)
            
        return round(max(0.05, min(1.0, confidence)), 4)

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
