from __future__ import annotations

import pytest

from services.job_requirement.agent import JobRequirementAgent
from shared.schemas import JobDescription


@pytest.fixture(autouse=True)
def _disable_real_openai_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "false")


@pytest.mark.asyncio
async def test_job_requirement_agent_returns_review_and_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = JobRequirementAgent()

    async def _fake_call_llm(_prompt: str):
        return {
            "mandatory_skills": ["Python", "SQL"],
            "preferred_skills": ["Docker"],
            "nice_to_have": [],
            "experience_level": "senior",
            "position": "Data Engineer",
            "summary": "Senior data engineer role.",
            "seniority": "senior",
            "ambiguous_terms": ["strong communication"],
            "cultural_fit_scores": {"teamwork": 0.7, "ownership": 0.4, "communication": 0.9},
            "prompt_version": "v1",
            "review": {
                "summary": "Job requirements are clear.",
                "detailed_remarks": "Mandatory skills are explicit and the only ambiguity is communication breadth.",
                "strengths": ["Clear technical core"],
                "weaknesses": ["Communication requirement is vague"],
                "risks": ["Behavioral bar may be inconsistently applied"],
                "ambiguities": ["strong communication"],
                "evidence_refs": ["job_description"],
                "confidence": 0.88,
            },
        }

    monkeypatch.setattr(agent, "_call_llm", _fake_call_llm)

    result = await agent.execute(
        {
            "job_description": JobDescription(
                title="Data Engineer",
                description="Must have Python and SQL. Preferred Docker. Strong communication.",
            )
        }
    )

    assert result["structured_job_requirements"]["experience_level"] == "senior"
    assert result["structured_job_requirements"]["cultural_fit"] == {
        "teamwork": 0.7,
        "ownership": 0.4,
        "communication": 0.9,
    }
    assert result["review"]["persona_role"] == "Job Requirement"
    assert result["review"]["status"] == "ok"
    assert result["analysis_runtime"]["status"] == "ok"
    assert result["analysis_runtime"]["reasoning_effort"] == "none"


@pytest.mark.asyncio
async def test_job_requirement_agent_degrades_without_model() -> None:
    agent = JobRequirementAgent()
    result = await agent.execute(
        {
            "job_description": JobDescription(
                title="Backend Engineer",
                description="Must have Python and FastAPI.",
                mandatory_skills=["Python"],
                preferred_skills=["FastAPI"],
            )
        }
    )

    assert result["review"]["status"] == "degraded"
    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["structured_job_requirements"]["mandatory_skills"] == ["Python"]
