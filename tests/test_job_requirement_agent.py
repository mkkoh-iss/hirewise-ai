import pytest

from services.job_requirement.agent import JobRequirementAgent
from shared.schemas import JobDescription

@pytest.fixture(autouse=True)
def _disable_real_openai_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep unit tests deterministic and offline."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_GPT52_REQUIRED", "false")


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
            {"mandatory": [], "preferred": ["java", "aws"]},
        ),
    ],
)
async def test_job_requirement_agent_parsing(title, description, expected_experience, expected_skills):
    agent = JobRequirementAgent()
    jd = JobDescription(title=title, description=description)
    res = await agent.execute({"job_description": jd})

    structured = res["structured_job_requirements"]

    assert structured["experience_level"] == expected_experience

    # mandatory skills may be empty for second test
    for s in expected_skills.get("mandatory", []):
        assert s in structured["mandatory_skills"]

    for s in expected_skills.get("preferred", []):
        assert s in structured["preferred_skills"] or s in structured["nice_to_have"]

    # ambiguous phrases should be detected for the first case
    if "communication" in description.lower():
        assert any("communication" in a.lower() for a in structured["ambiguous_terms"]) 


@pytest.mark.asyncio
async def test_prompt_and_cultural_scoring():
    agent = JobRequirementAgent()
    jd = JobDescription(
        title="Team Lead",
        description="Lead a cross-functional team, strong ownership and collaboration. Must have experience presenting to stakeholders.",
    )
    res = await agent.execute({"job_description": jd})
    structured = res["structured_job_requirements"]

    # cultural fit heuristics should detect teamwork/ownership/communication signals
    assert structured["cultural_fit"].get("teamwork", 0.0) > 0.0
    assert structured["cultural_fit"].get("ownership", 0.0) > 0.0
    assert structured["experience_level"] == "mid-level" or structured["experience_level"] == "senior"
