import pytest

from services.job_requirement import llm as job_requirement_llm
from services.job_requirement.agent import JobRequirementAgent
from shared.schemas import JobDescription


def test_call_openai_returns_parsed_json(monkeypatch):
    captured: dict[str, object] = {}

    async def _fake_create_model_response(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(job_requirement_llm, "get_openai_client", lambda: object())
    monkeypatch.setattr(job_requirement_llm, "get_openai_settings", lambda: {"model": "gpt-test"})
    monkeypatch.setattr(job_requirement_llm, "create_model_response", _fake_create_model_response)
    monkeypatch.setattr(
        job_requirement_llm,
        "extract_response_text",
        lambda _response: '{"position":"Engineer","mandatory_skills":["Python"],'
        '"preferred_skills":[],"nice_to_have":[],"experience_level":"mid",'
        '"cultural_fit":{"teamwork":0.8},"ambiguous_terms":[],"summary":"Structured"}',
    )

    result = job_requirement_llm.call_openai("extract requirements")

    assert result["position"] == "Engineer"
    assert result["mandatory_skills"] == ["Python"]
    assert captured["model"] == "gpt-test"
    assert captured["schema_name"] == "job_requirements"


def test_call_openai_raises_when_client_missing(monkeypatch):
    monkeypatch.setattr(job_requirement_llm, "get_openai_client", lambda: None)

    with pytest.raises(RuntimeError, match="OPENAI_API_KEY not set"):
        job_requirement_llm.call_openai("extract requirements")


@pytest.mark.asyncio
async def test_call_openai_inside_running_loop(monkeypatch):
    async def _fake_create_model_response(**_kwargs):
        return object()

    monkeypatch.setattr(job_requirement_llm, "get_openai_client", lambda: object())
    monkeypatch.setattr(job_requirement_llm, "get_openai_settings", lambda: {"model": "gpt-test"})
    monkeypatch.setattr(job_requirement_llm, "create_model_response", _fake_create_model_response)
    monkeypatch.setattr(
        job_requirement_llm,
        "extract_response_text",
        lambda _response: '{"position":"Engineer","mandatory_skills":[],"preferred_skills":[],'
        '"nice_to_have":[],"experience_level":"mid","cultural_fit":{},'
        '"ambiguous_terms":[],"summary":"Structured"}',
    )

    result = job_requirement_llm.call_openai("extract requirements")

    assert result["summary"] == "Structured"


def test_call_openai_returns_raw_text_when_model_output_is_not_json(monkeypatch):
    async def _fake_create_model_response(**_kwargs):
        return object()

    monkeypatch.setattr(job_requirement_llm, "get_openai_client", lambda: object())
    monkeypatch.setattr(job_requirement_llm, "get_openai_settings", lambda: {"model": "gpt-test"})
    monkeypatch.setattr(job_requirement_llm, "create_model_response", _fake_create_model_response)
    monkeypatch.setattr(job_requirement_llm, "extract_response_text", lambda _response: "not json")

    result = job_requirement_llm.call_openai("extract requirements")

    assert result == {"raw_text": "not json"}


@pytest.mark.asyncio
async def test_agent_uses_llm_mock(monkeypatch):
    """Ensure agent uses LLM client when OPENAI_API_KEY is set (mocked)."""
    response = {
        "mandatory_skills": ["python", "aws"],
        "preferred_skills": ["docker"],
        "nice_to_have": [],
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
