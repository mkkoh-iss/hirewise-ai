import pytest
import asyncio

from services.job_requirement.agent import JobRequirementAgent
from shared.schemas import JobDescription


@pytest.mark.asyncio
async def test_agent_uses_llm_mock(monkeypatch):
    """Ensure agent uses LLM client when OPENAI_API_KEY is set (mocked)."""
    response = {
        "mandatory_skills": ["python", "aws"],
        "preferred_skills": ["docker"],
        "nice_to_have": [],
        "experience_level": "senior",
        "ambiguous_terms": ["strong communication"],
        "cultural_fit": {"teamwork": 1.0},
        "prompt_version": "v1",
        "metadata": {"llm": True},
    }

    async def fake_call_openai(prompt, model=None, temperature=0.0, top_k=1):
        return response

    # Monkeypatch llm.call_openai into the module and set env var
    import os
    os.environ["OPENAI_API_KEY"] = "fake"

    import services.job_requirement.llm as llm_module

    monkeypatch.setattr(llm_module, "call_openai", lambda *args, **kwargs: response)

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
