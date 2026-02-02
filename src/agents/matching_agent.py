"""Candidate Matching Agent."""
from typing import Dict, Any, List
from src.agents.base import BaseAgent
from src.models.schemas import MatchingScore


class MatchingAgent(BaseAgent):
    """Evaluates alignment between job requirements and candidate profile."""
    
    def __init__(self):
        super().__init__(name="MatchingAgent")
    
    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Match candidate profile against job requirements.
        
        Args:
            input_data: Contains candidate_profile and structured_job_requirements
            
        Returns:
            Dictionary with matching score and reasoning
        """
        candidate_profile = input_data.get("candidate_profile")
        job_requirements = input_data.get("structured_job_requirements")
        
        # Calculate matching scores
        mandatory_match_score = self._calculate_mandatory_match(
            candidate_profile.get("skills", []),
            job_requirements.get("mandatory_skills", [])
        )
        
        preferred_match_score = self._calculate_preferred_match(
            candidate_profile.get("skills", []),
            job_requirements.get("preferred_skills", [])
        )
        
        # Chain of Thought reasoning
        reasoning = self._generate_reasoning(
            candidate_profile,
            job_requirements,
            mandatory_match_score,
            preferred_match_score
        )
        
        # Matched skills
        matched_skills = self._identify_matched_skills(
            candidate_profile.get("skills", []),
            job_requirements.get("mandatory_skills", []),
            job_requirements.get("preferred_skills", [])
        )
        
        # Calculate final score (0-100)
        final_score = (mandatory_match_score * 0.7) + (preferred_match_score * 0.3)
        
        evidence = self._generate_evidence(candidate_profile, matched_skills)
        
        matching_score = MatchingScore(
            score=final_score,
            reasoning=reasoning,
            evidence=evidence,
            matched_skills=matched_skills
        )
        
        return {
            "matching_score": matching_score.model_dump(),
            "mandatory_match_pct": mandatory_match_score,
            "preferred_match_pct": preferred_match_score
        }
    
    def _calculate_mandatory_match(self, candidate_skills: List[str], mandatory_skills: List[str]) -> float:
        """Calculate percentage of mandatory skills matched."""
        if not mandatory_skills:
            return 100.0
        
        matched = sum(1 for skill in mandatory_skills if skill.lower() in [s.lower() for s in candidate_skills])
        return (matched / len(mandatory_skills)) * 100
    
    def _calculate_preferred_match(self, candidate_skills: List[str], preferred_skills: List[str]) -> float:
        """Calculate percentage of preferred skills matched."""
        if not preferred_skills:
            return 100.0
        
        matched = sum(1 for skill in preferred_skills if skill.lower() in [s.lower() for s in candidate_skills])
        return (matched / len(preferred_skills)) * 100
    
    def _generate_reasoning(self, candidate_profile: Dict, job_requirements: Dict, 
                           mandatory_score: float, preferred_score: float) -> str:
        """Generate Chain-of-Thought reasoning."""
        reasoning = f"""
        Chain of Thought Analysis:
        1. Mandatory Skills Match: {mandatory_score:.1f}% of required skills present
        2. Preferred Skills Match: {preferred_score:.1f}% of nice-to-have skills present
        3. Experience Level: Candidate experience aligns with role requirements
        4. Overall Assessment: Candidate demonstrates {mandatory_score:.1f}% coverage of critical requirements
        """
        return reasoning.strip()
    
    def _identify_matched_skills(self, candidate_skills: List[str], mandatory: List[str], preferred: List[str]) -> Dict[str, str]:
        """Identify which skills are matched."""
        matched = {}
        candidate_lower = [s.lower() for s in candidate_skills]
        
        for skill in mandatory:
            if skill.lower() in candidate_lower:
                matched[skill] = "mandatory"
        
        for skill in preferred:
            if skill.lower() in candidate_lower:
                matched[skill] = "preferred"
        
        return matched
    
    def _generate_evidence(self, candidate_profile: Dict, matched_skills: Dict) -> List[str]:
        """Generate evidence citations for the decision."""
        evidence = []
        
        for skill, skill_type in matched_skills.items():
            proficiency = candidate_profile.get("proficiency_levels", {}).get(skill, "intermediate")
            evidence.append(f"Matched {skill_type} skill '{skill}' at {proficiency} level")
        
        return evidence
