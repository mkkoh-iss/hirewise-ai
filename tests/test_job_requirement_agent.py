import pytest

from services.job_requirement.agent import JobRequirementAgent
from shared.schemas import JobDescription


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "title, description, expected_experience, expected_skills",
    [
        (
            "Data Engineer",
            "We are looking for a Senior Data Engineer. Must have Python, SQL. Preferred: Docker. Strong communication skills required.",
            "senior",
            {"mandatory": ["python", "sql"], "preferred": ["docker"]},
        ),
        (
            "Junior Developer",
            "Entry level developer. Familiar with Java and AWS. Nice to have: machine learning experience.",
            "junior",
            {"mandatory": ["java", "aws"], "preferred": ["machine learning"]},
        ),
    ],
)
async def test_job_requirement_agent_parsing(title, description, expected_experience, expected_skills):
    agent = JobRequirementAgent()
    jd = JobDescription(title=title, description=description)
    res = await agent.execute({"job_description": jd})

    structured = res["structured_job_requirements"]

    assert structured["experience_level"] == expected_experience

    mandatory_lower = [s.lower() for s in structured["mandatory_skills"]]
    preferred_lower = [s.lower() for s in structured["preferred_skills"]]

    # mandatory skills may be empty for second test
    for s in expected_skills.get("mandatory", []):
        assert s in mandatory_lower

    for s in expected_skills.get("preferred", []):
        assert s in preferred_lower


@pytest.mark.asyncio
async def test_prompt_and_summary_fallback():
    agent = JobRequirementAgent()
    jd = JobDescription(
        title="Team Lead",
        description="Lead a cross-functional team, strong ownership and collaboration. Must have experience presenting to stakeholders.",
    )
    res = await agent.execute({"job_description": jd})
    structured = res["structured_job_requirements"]

    assert structured["summary"]
    assert structured["experience_level"] == "mid-level" or structured["experience_level"] == "senior"
