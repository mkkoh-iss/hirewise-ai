"""Explanation Agent."""
import json
import os
from typing import Dict, Any, Optional

from pydantic import ValidationError

from shared.base import BaseAgent
from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    get_openai_settings,
    safe_json_loads,
)
from shared.schemas import Explanation


class ExplanationAgent(BaseAgent):
    """Translates technical logs into human-readable explanations."""

    def __init__(self):
        super().__init__(name="ExplanationAgent")
        self.strict_mode = os.getenv("STRICT_AGENT_MODE", "false").lower() in ("1", "true", "yes")

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        matching_score = input_data.get("matching_score", {})
        fairness_audit = input_data.get("fairness_audit", {})
        candidate_profile = input_data.get("candidate_profile", {})

        llm_explanation = await self._generate_with_llm(
            matching_score,
            fairness_audit,
            candidate_profile,
        )
        if llm_explanation is not None:
            return {"explanation": llm_explanation.model_dump()}
        if self.strict_mode:
            raise RuntimeError("STRICT_AGENT_MODE enabled: explanation LLM failed")

        summary = self._generate_summary(
            matching_score.get("score", 0),
            matching_score.get("matched_skills", {}),
            candidate_profile,
            score_components=matching_score.get("score_components"),
            missing_skills=matching_score.get("missing_skills"),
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

    async def _generate_with_llm(
        self,
        matching_score: Dict[str, Any],
        fairness_audit: Dict[str, Any],
        candidate_profile: Dict[str, Any],
    ) -> Optional[Explanation]:
        client = get_openai_client()
        if client is None:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: explanation requires OpenAI client")
            return None

        settings = get_openai_settings()
        system_prompt = (
            "You are an assistant that writes concise, human-readable hiring explanations. "
            "CRITICAL RULES: "
            "1. Base your explanation on the MATCHING SCORE and its REASONING, NOT on fairness recommendations. "
            "2. If fairness_audit.bias_detected is FALSE, do NOT mention fairness in the explanation. "
            "3. Fairness recommendations (ACCEPT/REJECT/ESCALATE) are derived FROM the matching score, not the other way around. "
            "4. Score interpretation: 0-30=poor fit, 30-60=weak, 60-80=moderate, 80+=strong. "
            "5. For low scores, explain WHY (missing mandatory skills, low experience match, etc.) using matching_score.reasoning. "
            "6. Do not fabricate positive assessments when scores are low. "
            "7. In key_points, list each score component (mandatory skills, preferred skills, experience, education) "
            "   that meaningfully contributed to or reduced the score — cite the component name and its contribution. "
            "   This makes the decision traceable and auditable (explainability by feature relevance). "
            "8. Include at least one key_point that tells the candidate what they could improve. "
            "9. Return only valid JSON matching the provided schema. Do not include extra keys."
        )

        user_payload = {
            "matching_score": matching_score,
            "fairness_audit": fairness_audit,
            "candidate_profile": candidate_profile,
        }
        user_text = json.dumps(user_payload, ensure_ascii=True)
        if len(user_text) > 12000:
            user_text = user_text[:12000] + "...(truncated)"

        schema = {
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "key_points": {"type": "array", "items": {"type": "string"}},
                "evidence_citations": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["summary", "key_points", "evidence_citations"],
            "additionalProperties": False,
        }

        try:
            response = await create_model_response(
                client=client,
                model=settings["model"],
                system_prompt=system_prompt,
                user_text=user_text,
                schema_name="explanation",
                schema=schema,
                temperature=0.2,
                max_output_tokens=400,
            )
        except OpenAIError:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: explanation OpenAI error")
            return None
        except Exception:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: explanation error")
            return None

        raw_text = extract_response_text(response)
        if not raw_text:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: explanation empty response")
            return None

        parsed = safe_json_loads(raw_text)
        if not parsed:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: explanation invalid JSON")
            return None

        try:
            return Explanation(**parsed)
        except ValidationError:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: explanation schema validation failed")
            return None

    def _generate_summary(
        self,
        score: float,
        matched_skills: Dict,
        candidate_profile: Dict,
        score_components: Dict = None,
        missing_skills: Dict = None,
    ) -> str:
        """Generate a data-rich fallback summary when LLM is unavailable."""
        skills_str = ", ".join(matched_skills.keys()) if matched_skills else "no matching skills"

        if score >= 80:
            action = "strongly recommended for interview"
        elif score >= 60:
            action = "recommended for human review"
        else:
            action = "not recommended at this time"

        parts = [f"Candidate is {action} with an overall compatibility score of {score:.1f}/100."]

        if matched_skills:
            parts.append(f"Matched skills: {skills_str}.")

        if missing_skills:
            mandatory_missing = missing_skills.get("mandatory", "")
            preferred_missing = missing_skills.get("preferred", "")
            if mandatory_missing:
                parts.append(f"Missing mandatory skills: {mandatory_missing}.")
            if preferred_missing:
                parts.append(f"Missing preferred skills: {preferred_missing}.")

        if score_components:
            component_parts = []
            for component_name, component_data in score_components.items():
                if isinstance(component_data, dict) and "score" in component_data and "weight" in component_data:
                    component_parts.append(
                        f"{component_name}: {component_data['score']:.1f}/{component_data['weight']}"
                    )
            if component_parts:
                parts.append(f"Score breakdown: {'; '.join(component_parts)}.")

        return " ".join(parts)

    def _extract_key_points(self, matching_score: Dict, fairness_audit: Dict, candidate_profile: Dict) -> list:
        key_points = []

        matched_skills = matching_score.get("matched_skills", {})
        if matched_skills:
            key_points.append(f"Candidate has {len(matched_skills)} skills matching the job requirements")

        # Feature-relevance decomposition: surface each score component
        score_components = matching_score.get("score_components", {})
        for component_name, component_data in score_components.items():
            if isinstance(component_data, dict) and "score" in component_data and "weight" in component_data:
                pct = round((component_data["score"] / component_data["weight"]) * 100) if component_data["weight"] else 0
                key_points.append(
                    f"{component_name.replace('_', ' ').title()}: scored {pct}% of available {component_data['weight']} points"
                )

        missing_skills = matching_score.get("missing_skills", {})
        mandatory_missing = missing_skills.get("mandatory", "") if isinstance(missing_skills, dict) else ""
        if mandatory_missing:
            key_points.append(f"To improve fit, candidate could develop: {mandatory_missing}")

        if fairness_audit.get("is_fair", True):
            key_points.append("Decision passed fairness review with no bias indicators")
        else:
            flags = fairness_audit.get("flags", [])
            key_points.append(f"Fairness review flagged: {flags[0] if flags else 'Review recommended'}")

        return key_points
