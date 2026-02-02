"""State machine orchestrator for HireWise-AI recruitment workflow."""
from typing import Dict, Any, Optional
from src.agents import (
    JobRequirementAgent,
    ResumeAnalysisAgent,
    MatchingAgent,
    FairnessAgent,
    ExplanationAgent,
    EscalationAgent
)
from src.models.schemas import ScreeningResult


class RecruitmentStateMachine:
    """Orchestrates the multi-agent recruitment workflow."""
    
    def __init__(self):
        self.job_requirement_agent = JobRequirementAgent()
        self.resume_analysis_agent = ResumeAnalysisAgent()
        self.matching_agent = MatchingAgent()
        self.fairness_agent = FairnessAgent()
        self.explanation_agent = ExplanationAgent()
        self.escalation_agent = EscalationAgent()
    
    async def process_candidate(
        self, 
        job_id: str,
        candidate_id: str,
        job_description: Dict,
        resume: Dict
    ) -> ScreeningResult:
        """Process a candidate through the complete workflow.
        
        Args:
            job_id: Job posting ID
            candidate_id: Candidate ID
            job_description: Job description data
            resume: Resume data
            
        Returns:
            Final screening result
        """
        
        # Stage 1: Job Requirement Interpretation
        job_requirements_output = await self.job_requirement_agent.execute({
            "job_description": job_description
        })
        
        # Stage 2: Resume Analysis
        resume_analysis_output = await self.resume_analysis_agent.execute({
            "resume": resume
        })
        
        # Stage 3: Candidate Matching
        matching_output = await self.matching_agent.execute({
            "candidate_profile": resume_analysis_output["candidate_profile"],
            "structured_job_requirements": job_requirements_output["structured_job_requirements"]
        })
        
        # Stage 4: Fairness Review
        fairness_output = await self.fairness_agent.execute({
            "matching_score": matching_output["matching_score"]
        })
        
        # Stage 5: Explanation Generation
        explanation_output = await self.explanation_agent.execute({
            "matching_score": matching_output["matching_score"],
            "fairness_audit": fairness_output["fairness_audit"],
            "candidate_profile": resume_analysis_output["candidate_profile"]
        })
        
        # Stage 6: Escalation Decision
        escalation_output = await self.escalation_agent.execute({
            "matching_score": matching_output["matching_score"],
            "fairness_audit": fairness_output["fairness_audit"]
        })
        
        # Compile final result
        decision = escalation_output["escalation_decision"]
        matching_score = matching_output["matching_score"]["score"]
        explanation = explanation_output["explanation"]["summary"]
        
        screening_result = ScreeningResult(
            candidate_id=candidate_id,
            job_id=job_id,
            action=decision["action"],
            score=matching_score,
            explanation=explanation,
            reasoning_trace=self._compile_trace(
                job_requirements_output,
                resume_analysis_output,
                matching_output,
                fairness_output,
                explanation_output,
                escalation_output
            ),
            should_escalate=decision["action"] == "ESCALATE"
        )
        
        return screening_result
    
    def _compile_trace(self, *outputs) -> Dict[str, Any]:
        """Compile reasoning trace from all agent outputs."""
        return {
            "job_requirement_interpretation": outputs[0],
            "resume_analysis": outputs[1],
            "candidate_matching": outputs[2],
            "fairness_review": outputs[3],
            "explanation": outputs[4],
            "escalation_decision": outputs[5]
        }
