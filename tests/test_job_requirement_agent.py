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


@pytest.mark.asyncio
async def test_job_requirement_agent_caps_and_deduplicates_skill_buckets(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = JobRequirementAgent()

    async def _fake_call_llm(_prompt: str):
        return {
            "mandatory_skills": [
                "Python",
                "python",
                "Python 3",
                "SQL",
                "Airflow",
                "Spark",
                "AWS",
                "Docker",
                "Kubernetes",
                "dbt",
                "Kafka",
            ],
            "preferred_skills": [
                "Python",
                "SQL",
                "Data Modeling",
                "Communication",
                "Snowflake",
                "Mentoring",
                "Leadership",
                "Statistics",
            ],
            "nice_to_have": ["Leadership", "Communication", "ETL", "ML", "Excel", "SQL"],
            "experience_level": "senior",
            "position": "Staff Data Engineer",
            "summary": "High-signal role.",
            "seniority": "senior",
            "ambiguous_terms": [],
            "cultural_fit_scores": {"teamwork": 0.6, "ownership": 0.7, "communication": 0.8},
            "prompt_version": "v1",
            "review": {
                "summary": "Role requirements normalized.",
                "detailed_remarks": "Role requirements normalized.",
                "domain_lens": "Requirement interpretation",
                "strengths": [],
                "weaknesses": [],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["job_description"],
                "confidence": 0.9,
                "recommendation": "ACCEPT",
                "rationale": "Role requirements normalized.",
                "unresolved_concerns": [],
            },
        }

    monkeypatch.setattr(agent, "_call_llm", _fake_call_llm)

    result = await agent.execute(
        {
            "job_description": JobDescription(
                title="Staff Data Engineer",
                description="Must have Python, SQL, Airflow, Spark, AWS, Docker, Kubernetes, dbt, Kafka. "
                "Preferred Snowflake, mentoring, leadership, communication, statistics.",
                mandatory_skills=["PYTHON", "Sql"],
                preferred_skills=["Snowflake"],
            )
        }
    )

    structured = result["structured_job_requirements"]
    mandatory = structured["mandatory_skills"]
    preferred = structured["preferred_skills"]
    nice_to_have = structured["nice_to_have"]

    assert len(mandatory) <= 8
    assert len(preferred) <= 6
    assert len(nice_to_have) <= 4
    assert mandatory.count("python") == 1
    assert "python" in mandatory
    assert "sql" in mandatory
    assert "python" not in preferred
    assert "sql" not in preferred
    assert set(mandatory).isdisjoint(preferred)
    assert set(mandatory).isdisjoint(nice_to_have)


@pytest.mark.asyncio
async def test_job_requirement_agent_populates_prompt_version_when_model_omits_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = JobRequirementAgent()

    async def _fake_call_llm(_prompt: str):
        return {
            "mandatory_skills": ["Python"],
            "preferred_skills": [],
            "nice_to_have": [],
            "experience_level": "mid",
            "position": "Backend Engineer",
            "summary": "Backend role.",
            "seniority": "mid",
            "ambiguous_terms": [],
            "cultural_fit_scores": {"teamwork": 0.5, "ownership": 0.5, "communication": 0.5},
        }

    monkeypatch.setattr(agent, "_call_llm", _fake_call_llm)

    result = await agent.execute(
        {"job_description": JobDescription(title="Backend Engineer", description="Python FastAPI")}
    )

    assert result["structured_job_requirements"]["prompt_version"] == agent.prompt_config.version
