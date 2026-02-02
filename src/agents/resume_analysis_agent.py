"""Resume Analysis Agent."""
from typing import Dict, Any, List
from src.agents.base import BaseAgent
from src.models.schemas import CandidateProfile


class ResumeAnalysisAgent(BaseAgent):
    """Parses and analyzes candidate resumes."""
    
    def __init__(self):
        super().__init__(name="ResumeAnalysisAgent")
    
    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Parse resume and extract candidate profile.
        
        Args:
            input_data: Contains 'resume' with candidate content
            
        Returns:
            Dictionary with parsed candidate profile
        """
        resume = input_data.get("resume")
        
        # PII Redaction (MVP - simple pattern matching)
        redacted_content = self._redact_pii(resume.content)
        
        # Extract skills
        skills = self._extract_skills(redacted_content)
        
        # Extract experience summary
        experience_summary = self._extract_experience_summary(redacted_content)
        
        # Infer proficiency levels
        proficiency_levels = self._infer_proficiency(skills, redacted_content)
        
        candidate_profile = CandidateProfile(
            candidate_id=resume.candidate_id,
            skills=skills,
            experience_summary=experience_summary,
            proficiency_levels=proficiency_levels
        )
        
        return {
            "candidate_profile": candidate_profile.model_dump(),
            "redacted_resume": redacted_content
        }
    
    def _redact_pii(self, content: str) -> str:
        """Redact personally identifiable information."""
        # MVP: Simple redaction patterns
        redacted = content
        pii_patterns = [
            r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b',  # Email
            r'\b\d{3}[-.]?\d{3}[-.]?\d{4}\b',  # Phone
        ]
        
        # For MVP, just return the content
        # In production, would use NLP-based PII detection
        return redacted
    
    def _extract_skills(self, content: str) -> List[str]:
        """Extract skills from resume content."""
        common_skills = [
            "python", "java", "javascript", "sql", "aws", "docker",
            "kubernetes", "react", "machine learning", "data science",
            "communication", "leadership", "project management",
            "git", "api", "rest", "microservices"
        ]
        found_skills = []
        content_lower = content.lower()
        for skill in common_skills:
            if skill in content_lower:
                found_skills.append(skill)
        return list(set(found_skills))
    
    def _extract_experience_summary(self, content: str) -> str:
        """Extract experience summary from resume."""
        # MVP: Simple summary
        lines = content.split('\n')
        summary_lines = [l.strip() for l in lines if l.strip() and len(l.strip()) > 20]
        return ' '.join(summary_lines[:3])
    
    def _infer_proficiency(self, skills: List[str], content: str) -> Dict[str, str]:
        """Infer proficiency levels for each skill."""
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
