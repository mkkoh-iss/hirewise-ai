"""API endpoints for HireWise-AI system."""
from fastapi import APIRouter, HTTPException
from typing import List
from src.models.schemas import MatchingRequest, ScreeningResult
from src.orchestration import RecruitmentStateMachine

router = APIRouter(prefix="/api", tags=["recruitment"])
state_machine = RecruitmentStateMachine()


@router.post("/match", response_model=ScreeningResult)
async def match_candidate(request: MatchingRequest):
    """Match a candidate with a job position.
    
    Args:
        request: Matching request with job description and resume
        
    Returns:
        Screening result with recommendation
    """
    try:
        result = await state_machine.process_candidate(
            job_id="job_001",
            candidate_id=request.resume.candidate_id,
            job_description=request.job_description.model_dump(),
            resume=request.resume.model_dump()
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Matching failed: {str(e)}")


@router.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "service": "HireWise-AI"}
