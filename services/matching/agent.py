"""Candidate Matching Agent."""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

from pydantic import ValidationError

from shared.base import BaseAgent
from shared.analysis_runtime import normalize_recommendation, utc_now_iso
from shared.schemas import AgentReview, AnalysisRuntime, MatchingResponse

from .graph import graph
from .state import AgentState

_PERSONA_VERSION = "matching_v1"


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
        score_divergence = (
            state.get("score_divergence")
            if isinstance(state.get("score_divergence"), dict)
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
            score_divergence=score_divergence,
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
            score_divergence=score_divergence,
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
        review = self._coerce_review(
            raw_review=state.get("review"),
            reasoning=str(state.get("reasoning", "") or ""),
            score=score,
            confidence=confidence,
            matched_skills=matched_skills,
            missing_skills=missing_skills,
        )
        analysis_runtime = self._coerce_analysis_runtime(
            raw_runtime=state.get("analysis_runtime"),
            degraded=review["status"] != "ok",
        )
        return {
            "matching_score": payload,
            "review": review,
            "analysis_runtime": analysis_runtime,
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
        score_divergence: Dict[str, Any],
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

        if bool(score_divergence.get("flagged")):
            try:
                gpt_score = float(score_divergence.get("gpt_score", score))
                deterministic_score = float(score_divergence.get("deterministic_score", 0.0))
                delta = float(score_divergence.get("delta", 0.0))
            except (TypeError, ValueError):
                gpt_score = score
                deterministic_score = 0.0
                delta = 0.0
            evidence.append(
                "Score divergence detected: "
                f"model={gpt_score:.2f}, deterministic={deterministic_score:.2f}, delta={delta:.2f}"
            )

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

    def _coerce_review(
        self,
        *,
        raw_review: Any,
        reasoning: str,
        score: float,
        confidence: float,
        matched_skills: Dict[str, str],
        missing_skills: Dict[str, List[str]],
    ) -> Dict[str, Any]:
        if isinstance(raw_review, dict):
            try:
                normalized_review = dict(raw_review)
                normalized_review.setdefault("persona_version", _PERSONA_VERSION)
                normalized_review["recommendation"] = normalize_recommendation(raw_review.get("recommendation"))
                return AgentReview.model_validate(normalized_review).model_dump()
            except ValidationError:
                partial_review = dict(raw_review)
        else:
            partial_review = {}

        matched_primary = sorted(skill for skill, category in matched_skills.items() if category == "primary")
        matched_additional = sorted(skill for skill, category in matched_skills.items() if category == "additional")
        mandatory_gaps = [str(item).strip() for item in missing_skills.get("mandatory", []) if str(item).strip()]
        preferred_gaps = [str(item).strip() for item in missing_skills.get("preferred", []) if str(item).strip()]

        strengths = self._string_list(partial_review.get("strengths"), limit=16)
        if not strengths and matched_primary:
            strengths.append(f"Primary skills matched: {', '.join(matched_primary[:4])}")
        if not strengths and matched_additional:
            strengths.append(f"Additional skills matched: {', '.join(matched_additional[:4])}")

        weaknesses = self._string_list(partial_review.get("weaknesses"), limit=16)
        if not weaknesses and mandatory_gaps:
            weaknesses.append(f"Primary-skill gaps: {', '.join(mandatory_gaps[:4])}")
        if not weaknesses and preferred_gaps:
            weaknesses.append(f"Additional-skill gaps: {', '.join(preferred_gaps[:4])}")

        fallback_review = AgentReview(
            persona_role="Matching",
            persona_version=_PERSONA_VERSION,
            domain_lens=str(
                partial_review.get("domain_lens")
                or "Direct fit, transferable fit, and evidence sufficiency"
            ).strip()[:240],
            summary=str(partial_review.get("summary") or "Matching review degraded.").strip()[:1200]
            or "Matching review degraded.",
            detailed_remarks=str(
                partial_review.get("detailed_remarks")
                or (
                    "The matching agent produced a score but omitted or corrupted the structured review payload. "
                    f"Matching score was {score:.2f}. Downstream evaluation should treat this response conservatively."
                )
            ).strip()[:6000],
            strengths=strengths,
            weaknesses=weaknesses,
            risks=self._string_list(partial_review.get("risks"), limit=16)
            or ["Matching review payload was incomplete; automated reasoning could not be fully defended."],
            tradeoffs=self._string_list(partial_review.get("tradeoffs"), limit=16)
            or ["A score was available, but the explanatory review contract was incomplete."],
            ambiguities=self._string_list(partial_review.get("ambiguities"), limit=16)
            or ["matching_review_missing"],
            evidence_refs=self._string_list(partial_review.get("evidence_refs"), limit=24)
            or ["matching_score", "job_requirement_review", "resume_analysis_review"],
            confidence=min(confidence, 0.25),
            recommendation="ESCALATE",
            rationale=str(
                partial_review.get("rationale")
                or reasoning
                or "Matching review payload missing; escalating for safety."
            ).strip()[:6000],
            unresolved_concerns=self._string_list(
                partial_review.get("unresolved_concerns"),
                limit=16,
            )
            or ["Human review is required because the structured matching review was missing or invalid."],
            status="degraded",
        )
        return fallback_review.model_dump()

    def _coerce_analysis_runtime(self, *, raw_runtime: Any, degraded: bool) -> Dict[str, Any]:
        runtime_payload = dict(raw_runtime) if isinstance(raw_runtime, dict) else {}
        if degraded or not runtime_payload:
            runtime_payload.setdefault("status", "degraded")
            runtime_payload.setdefault("error_code", "MATCHING_RUNTIME_MISSING")
        runtime_payload.setdefault("model_version", str(runtime_payload.get("model") or ""))
        runtime_payload.setdefault("started_at", utc_now_iso())
        runtime_payload.setdefault("completed_at", utc_now_iso())
        return AnalysisRuntime.model_validate(runtime_payload).model_dump()

    def _string_list(self, raw: Any, *, limit: int) -> List[str]:
        if not isinstance(raw, Iterable) or isinstance(raw, (str, bytes)):
            return []
        values: List[str] = []
        for item in raw:
            cleaned = str(item).strip()
            if not cleaned:
                continue
            values.append(cleaned[:240])
            if len(values) >= limit:
                break
        return values
