"""Tests for orchestration layer."""
import pytest
from src.orchestration import RecruitmentStateMachine
from src.models.schemas import JobDescription, Resume


@pytest.mark.asyncio
async def test_full_workflow():
    """Test the complete recruitment workflow."""
    state_machine = RecruitmentStateMachine()
    
    job_desc = JobDescription(
        title="Senior Python Developer",
        description="Must have: Python, AWS. Preferred: Kubernetes, Docker",
        mandatory_skills=["Python", "AWS"],
        preferred_skills=["Kubernetes", "Docker"]
    )
    
    resume = Resume(
        candidate_id="test_001",
        content="I have 8 years of Python experience and AWS expertise. Strong in Docker.",
        skills=["Python", "AWS", "Docker"],
        experience_years=8.0
    )
    
    result = await state_machine.process_candidate(
        job_id="job_001",
        candidate_id="test_001",
        job_description=job_desc.model_dump(),
        resume=resume.model_dump()
    )
    
    assert result.candidate_id == "test_001"
    assert result.job_id == "job_001"
    assert result.action in ["ACCEPT", "REJECT", "ESCALATE"]
    assert result.score >= 0
    assert len(result.explanation) > 0
