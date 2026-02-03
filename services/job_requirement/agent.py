"""Job Requirement Interpretation Agent."""
from typing import Dict, Any, List
from shared.base import BaseAgent
from shared.schemas import StructuredJobRequirements, JobDescription


class JobRequirementAgent(BaseAgent):
    """Extracts and structures job requirements from job descriptions."""

    def __init__(self):
        super().__init__(name="JobRequirementAgent")

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Parse job description and extract structured requirements."""
        job_desc = input_data.get("job_description")
        if isinstance(job_desc, dict):
            job_desc = JobDescription(**job_desc)

        mandatory_skills = self._extract_mandatory_skills(job_desc.description)
        preferred_skills = self._extract_preferred_skills(job_desc.description)
        if job_desc.mandatory_skills:
            mandatory_skills.extend(job_desc.mandatory_skills)
        if job_desc.preferred_skills:
            preferred_skills.extend(job_desc.preferred_skills)
        mandatory_skills = list(set(mandatory_skills))
        preferred_skills = list(set(preferred_skills))
        nice_to_have = self._extract_nice_to_have(job_desc.description)
        experience_level = self._infer_experience_level(job_desc.description)

        structured_requirements = StructuredJobRequirements(
            mandatory_skills=mandatory_skills,
            preferred_skills=preferred_skills,
            nice_to_have=nice_to_have,
            experience_level=experience_level,
        )

        return {
            "structured_job_requirements": structured_requirements.model_dump(),
            "original_jd": job_desc.model_dump(),
        }

    def _extract_mandatory_skills(self, description: str) -> List[str]:
        mandatory_keywords = ["must have", "required", "essential"]
        skills = []
        for keyword in mandatory_keywords:
            if keyword in description.lower():
                skills.extend(self._extract_skills_from_text(description))
        return list(set(skills))

    def _extract_preferred_skills(self, description: str) -> List[str]:
        preferred_keywords = ["preferred", "nice to have", "bonus"]
        skills = []
        for keyword in preferred_keywords:
            if keyword in description.lower():
                skills.extend(self._extract_skills_from_text(description))
        return list(set(skills))

    def _extract_nice_to_have(self, description: str) -> List[str]:
        return []

    def _infer_experience_level(self, description: str) -> str:
        text = description.lower()
        if "senior" in text or "lead" in text:
            return "senior"
        if "junior" in text or "entry" in text or "graduate" in text:
            return "junior"
        return "mid-level"

    def _extract_skills_from_text(self, text: str) -> List[str]:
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
        ]
        found_skills = []
        text_lower = text.lower()
        for skill in common_skills:
            if skill in text_lower:
                found_skills.append(skill)
        return found_skills
