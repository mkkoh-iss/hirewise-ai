"""Tests for orchestration layer."""
import pytest
from shared.schemas import JobDescription, Resume


@pytest.mark.skip(reason="Orchestrator now calls external services; run as integration test.")
@pytest.mark.asyncio
async def test_full_workflow():
    """Integration test placeholder for orchestrated workflow."""
    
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
    
    assert job_desc.title
    assert resume.candidate_id
