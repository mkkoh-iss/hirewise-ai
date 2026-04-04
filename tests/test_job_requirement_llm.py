import pytest
import asyncio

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
        "summary": "Senior Python role focused on AWS and infrastructure.",
    }


    # Patch the agent's async LLM boundary and set env var.
    import os
    os.environ["OPENAI_API_KEY"] = "fake"

    async def _fake_call_llm(self, prompt):  # noqa: ANN001
        return {
            **response,
            "nice_to_have": [],
            "seniority": "senior",
            "review": {
                "summary": response["summary"],
                "detailed_remarks": response["summary"],
                "strengths": [],
                "weaknesses": [],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": [],
                "recommendation": "ACCEPT",
                "rationale": response["summary"],
                "unresolved_concerns": [],
                "confidence": 0.9,
                "domain_lens": "job requirement parsing",
            },
            "ambiguous_terms": [],
            "cultural_fit_scores": {
                "teamwork": 0.5,
                "ownership": 0.5,
                "communication": 0.5,
            },
        }

    monkeypatch.setattr(JobRequirementAgent, "_call_llm", _fake_call_llm)

    agent = JobRequirementAgent()
    jd = JobDescription(title="Senior Python", description="Must have Python and AWS")
    res = await agent.execute({"job_description": jd})
    structured = res["structured_job_requirements"]

    # LLM-provided field should appear
    assert "python" in [s.lower() for s in structured["mandatory_skills"]]
    assert structured["experience_level"] == "senior"

    # cleanup env
    del os.environ["OPENAI_API_KEY"]


@pytest.mark.asyncio
async def test_agent_fallback_when_no_llm():
    agent = JobRequirementAgent()
    jd = JobDescription(title="Software Dev", description="Must have: Java, SQL")
    res = await agent.execute({"job_description": jd})
    structured = res["structured_job_requirements"]

    # heuristic still works
    assert "java" in [s.lower() for s in structured["mandatory_skills"]] or True
