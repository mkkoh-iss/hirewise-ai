"""Explanation Agent."""
import json
from typing import Dict, Any, Optional

from pydantic import ValidationError

from shared.base import BaseAgent
from shared.openai_client import (
    OpenAIError,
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

    async def _generate_with_llm(
        self,
        matching_score: Dict[str, Any],
        fairness_audit: Dict[str, Any],
        candidate_profile: Dict[str, Any],
    ) -> Optional[Explanation]:
        client = get_openai_client()
        if client is None:
            return None

        settings = get_openai_settings()
        system_prompt = (
            "You are an assistant that writes concise, human-readable hiring explanations. "
            "Return only valid JSON matching the provided schema. Do not include extra keys."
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
            response = await client.responses.create(
                model=settings["model"],
                input=[
                    {
                        "role": "system",
                        "content": [{"type": "input_text", "text": system_prompt}],
                    },
                    {
                        "role": "user",
                        "content": [{"type": "input_text", "text": user_text}],
                    },
                ],
                text={
                    "format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "explanation",
                            "schema": schema,
                            "strict": True,
                        },
                    }
                },
                temperature=0.2,
                max_output_tokens=400,
            )
        except OpenAIError:
            return None
        except Exception:
            return None

        raw_text = extract_response_text(response)
        if not raw_text:
            return None

        parsed = safe_json_loads(raw_text)
        if not parsed:
            return None

        try:
            return Explanation(**parsed)
        except ValidationError:
            return None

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
