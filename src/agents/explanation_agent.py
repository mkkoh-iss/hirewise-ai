"""Explanation Agent."""
from typing import Dict, Any
from src.agents.base import BaseAgent
from src.models.schemas import Explanation


class ExplanationAgent(BaseAgent):
    """Translates technical logs into human-readable explanations."""
    
    def __init__(self):
        super().__init__(name="ExplanationAgent")
    
    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Generate human-readable explanation of the decision.
        
        Args:
            input_data: Contains matching_score, fairness_audit, and candidate_profile
            
        Returns:
            Dictionary with human-readable explanation
        """
        matching_score = input_data.get("matching_score", {})
        fairness_audit = input_data.get("fairness_audit", {})
        candidate_profile = input_data.get("candidate_profile", {})
        
        # Generate summary
        summary = self._generate_summary(
            matching_score.get("score", 0),
            matching_score.get("matched_skills", {}),
            candidate_profile
        )
        
        # Extract key points
        key_points = self._extract_key_points(
            matching_score,
            fairness_audit,
            candidate_profile
        )
        
        # Get evidence citations
        evidence_citations = matching_score.get("evidence", [])
        
        explanation = Explanation(
            summary=summary,
            key_points=key_points,
            evidence_citations=evidence_citations
        )
        
        return {
            "explanation": explanation.model_dump()
        }
    
    def _generate_summary(self, score: float, matched_skills: Dict, candidate_profile: Dict) -> str:
        """Generate a concise summary of the decision."""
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
        """Extract key points for the explanation."""
        key_points = []
        
        # Matched skills
        matched_skills = matching_score.get("matched_skills", {})
        if matched_skills:
            key_points.append(f"Candidate has {len(matched_skills)} skills matching the job requirements")
        
        # Fairness
        if fairness_audit.get("is_fair", True):
            key_points.append("Decision passed fairness review with no bias indicators")
        else:
            flags = fairness_audit.get("flags", [])
            key_points.append(f"Fairness review flagged: {flags[0] if flags else 'Review recommended'}")
        
        # Experience
        if candidate_profile.get("experience_summary"):
            key_points.append("Candidate has relevant professional experience")
        
        return key_points
