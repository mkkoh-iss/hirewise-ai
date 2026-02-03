"""Resume Analysis Agent."""
import re
from typing import Dict, Any, List
from shared.base import BaseAgent
from shared.schemas import CandidateProfile, Resume


class ResumeAnalysisAgent(BaseAgent):
    """Parses and analyzes candidate resumes."""

    def __init__(self):
        super().__init__(name="ResumeAnalysisAgent")

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        resume = input_data.get("resume")
        if isinstance(resume, dict):
            resume = Resume(**resume)

        redacted_content = self._redact_pii(resume.content)
        skills = self._extract_skills(redacted_content)
        experience_summary = self._extract_experience_summary(redacted_content)
        proficiency_levels = self._infer_proficiency(skills, redacted_content)

        candidate_profile = CandidateProfile(
            candidate_id=resume.candidate_id,
            skills=skills,
            experience_summary=experience_summary,
            proficiency_levels=proficiency_levels,
        )

        return {
            "candidate_profile": candidate_profile.model_dump(),
            "redacted_resume": redacted_content,
        }

    def _redact_pii(self, content: str) -> str:
        redacted = content
        redacted = re.sub(
            r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
            "[REDACTED_EMAIL]",
            redacted,
        )
        redacted = re.sub(
            r"\+?\d[\d\s().-]{7,}\d",
            "[REDACTED_PHONE]",
            redacted,
        )
        return redacted

    def _extract_skills(self, content: str) -> List[str]:
        common_skills = [
            "python",
            "java",
            "javascript",
            "sql",
            "aws",
            "docker",
            "kubernetes",
            "react",
            "machine learning",
            "data science",
            "communication",
            "leadership",
            "project management",
            "git",
            "api",
            "rest",
            "microservices",
        ]
        found_skills = []
        content_lower = content.lower()
        for skill in common_skills:
            if skill in content_lower:
                found_skills.append(skill)
        return list(set(found_skills))

    def _extract_experience_summary(self, content: str) -> str:
        lines = content.split("\n")
        summary_lines = [l.strip() for l in lines if l.strip() and len(l.strip()) > 20]
        return " ".join(summary_lines[:3])

    def _infer_proficiency(self, skills: List[str], content: str) -> Dict[str, str]:
        proficiency_map = {}
        content_lower = content.lower()

        for skill in skills:
            if f"expert {skill}" in content_lower or f"lead {skill}" in content_lower:
                proficiency_map[skill] = "expert"
            elif f"senior {skill}" in content_lower:
                proficiency_map[skill] = "senior"
            elif f"junior {skill}" in content_lower or f"learning {skill}" in content_lower:
                proficiency_map[skill] = "junior"
            else:
                proficiency_map[skill] = "intermediate"

        return proficiency_map
