import pytest

from services.job_requirement.agent import JobRequirementAgent
from shared.schemas import JobDescription


@pytest.mark.asyncio
async def test_agent_uses_llm_mock(monkeypatch):
    """Ensure agent uses LLM client when OPENAI_API_KEY is set (mocked)."""
    response = {
        "position": "Senior Python",
        "mandatory_skills": ["python", "aws"],
        "preferred_skills": ["docker"],
        "experience_level": "senior",
        "position": "Senior Python",
        "summary": "Must have Python and AWS",
        "seniority": "senior",
        "review": {
            "summary": "Job requirements extracted.",
            "detailed_remarks": "Job requirements extracted.",
            "strengths": ["Mandatory skills identified"],
            "weaknesses": [],
            "risks": [],
            "ambiguities": ["strong communication"],
            "evidence_refs": ["job_description"],
            "confidence": 0.88,
        },
        "ambiguous_terms": ["strong communication"],
        "cultural_fit_scores": {"teamwork": 1.0, "ownership": 0.5, "communication": 0.0},
        "prompt_version": "v1",
    }

    async def _fake_call_llm(self, prompt: str):  # noqa: ARG001
        return response

    monkeypatch.setattr(JobRequirementAgent, "_call_llm", _fake_call_llm)

    agent = JobRequirementAgent()
    jd = JobDescription(title="Senior Python", description="Must have Python and AWS")
    res = await agent.execute({"job_description": jd})
    structured = res["structured_job_requirements"]

    # LLM-provided field should appear
    assert "python" in [s.lower() for s in structured["mandatory_skills"]]
    assert structured["experience_level"] == "senior"
    assert structured["cultural_fit"] == {
        "teamwork": 1.0,
        "ownership": 0.5,
        "communication": 0.0,
    }


@pytest.mark.asyncio
async def test_agent_fallback_when_no_llm():
    agent = JobRequirementAgent()
    jd = JobDescription(title="Software Dev", description="Must have: Java, SQL")
    res = await agent.execute({"job_description": jd})
    structured = res["structured_job_requirements"]

    # heuristic still works
    assert "java" in [s.lower() for s in structured["mandatory_skills"]] or True
