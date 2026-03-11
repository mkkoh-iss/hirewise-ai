"""Tests for matching node GPT-only behavior."""
from __future__ import annotations

import json
import types

import pytest

from services.matching import graph as matching_graph
from services.matching import nodes
from shared import openai_client


@pytest.fixture(autouse=True)
def _disable_real_openai_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "false")


@pytest.mark.asyncio
async def test_matching_node_degrades_without_llm() -> None:
    state = {
        "candidate_profile": {
            "skills": ["Python", "FastAPI"],
            "education_level": "bachelor",
            "school": "",
            "experience_years": 4,
            "experience_summary": "Built APIs and backend services.",
        },
        "structured_job_requirements": {
            "position": "Backend Engineer",
            "summary": "Own backend APIs and services.",
            "mandatory_skills": ["Python", "FastAPI"],
            "preferred_skills": ["Docker"],
            "seniority": "mid",
        },
        "job_requirement_review": {"review": "jr"},
        "resume_analysis_review": {"review": "rr"},
        "messages": [],
    }

    result = await nodes.matching_node(state)

    assert result["score"] == 0.0
    assert result["review"]["status"] == "degraded"
    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["matched_evidence"] == ["matching_model_degraded"]


@pytest.mark.asyncio
async def test_matching_node_uses_gpt_payload_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_gpt(**_kwargs):
        return {
            "score": 84.0,
            "confidence": 0.82,
            "reasoning": "Strong skill and experience alignment.",
            "missing_mandatory": [],
            "missing_preferred": ["kubernetes"],
            "matched_primary": ["python", "fastapi"],
            "matched_additional": ["docker"],
            "evidence": ["python experience", "fastapi delivery"],
            "review": {
                "summary": "High-merit profile.",
                "detailed_remarks": "Candidate matches the mandatory stack and has adjacent deployment experience.",
                "strengths": ["Mandatory skill coverage"],
                "weaknesses": ["One preferred gap"],
                "risks": ["Limited direct kubernetes evidence"],
                "ambiguities": [],
                "evidence_refs": ["job_requirement_review", "resume_analysis_review"],
                "confidence": 0.82,
            },
        }

    monkeypatch.setattr(nodes, "_gpt_matching_assessment", _fake_gpt)

    state = {
        "candidate_profile": {
            "skills": ["Python", "FastAPI", "Docker"],
            "education_level": "bachelor",
            "school": "",
            "experience_years": 6,
            "experience_summary": "Built backend systems and APIs.",
        },
        "structured_job_requirements": {
            "title": "Senior Backend Engineer",
            "position": "Backend Engineer",
            "summary": "Own backend APIs and reliability.",
            "mandatory_skills": ["Python", "FastAPI"],
            "preferred_skills": ["Docker", "Kubernetes"],
            "seniority": "senior",
        },
        "job_requirement_review": {"review": "jr"},
        "resume_analysis_review": {"review": "rr"},
        "messages": [],
    }

    result = await nodes.matching_node(state)

    assert result["score"] == 84.0
    assert result["review"]["status"] == "ok"
    assert result["analysis_runtime"]["status"] == "ok"
    assert result["analysis_runtime"]["reasoning_effort"] == "none"
    assert result["matched_skills"]["python"] == "primary"
    assert result["missing_skills"]["preferred"] == ["kubernetes"]
    assert result["score_components"]["skills_mandatory"]["score"] > 0.0
    assert result["eligibility_components"]["capability_coverage"]["score"] >= 0.0
    assert set(result["score_divergence"]) == {
        "gpt_score",
        "deterministic_score",
        "delta",
        "flagged",
    }


@pytest.mark.asyncio
async def test_matching_node_flags_gpt_vs_deterministic_divergence(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_gpt(**_kwargs):
        return {
            "score": 95.0,
            "confidence": 0.87,
            "reasoning": "Model rated this as a very strong fit.",
            "missing_mandatory": ["aws"],
            "missing_preferred": [],
            "matched_primary": ["python"],
            "matched_additional": [],
            "evidence": ["Strong Python evidence"],
            "review": {
                "summary": "Strong model fit.",
                "detailed_remarks": "The model favored overall trajectory over exact coverage.",
                "strengths": ["Python depth"],
                "weaknesses": ["Missing AWS"],
                "risks": ["Potential over-scoring"],
                "ambiguities": [],
                "evidence_refs": ["job_requirement_review", "resume_analysis_review"],
                "confidence": 0.87,
            },
        }

    monkeypatch.setattr(nodes, "_gpt_matching_assessment", _fake_gpt)

    state = {
        "candidate_profile": {
            "skills": ["Python"],
            "education_level": "bachelor",
            "school": "",
            "experience_years": 2,
            "experience_summary": "Built Python APIs.",
            "proficiency_levels": {"python": "senior"},
        },
        "structured_job_requirements": {
            "title": "Platform Engineer",
            "position": "Platform Engineer",
            "summary": "Need Python, AWS, and Terraform ownership.",
            "mandatory_skills": ["Python", "AWS", "Terraform"],
            "preferred_skills": ["Docker"],
            "nice_to_have": [],
            "seniority": "senior",
        },
        "job_requirement_review": {"review": "jr"},
        "resume_analysis_review": {"review": "rr"},
        "messages": [],
    }

    result = await nodes.matching_node(state)

    assert result["score_divergence"]["flagged"] is True
    assert result["score_divergence"]["delta"] > 15.0
    assert any("Score divergence detected" in item for item in result["evidence"])


@pytest.mark.asyncio
async def test_matching_node_threads_proficiency_into_nice_to_have_scoring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_gpt(**_kwargs):
        return {
            "score": 78.0,
            "confidence": 0.8,
            "reasoning": "Strong fit with one optional design skill.",
            "missing_mandatory": [],
            "missing_preferred": [],
            "matched_primary": [],
            "matched_additional": ["figma"],
            "evidence": ["Optional design tooling present"],
            "review": {
                "summary": "Good fit.",
                "detailed_remarks": "Optional skill strength should be reflected deterministically.",
                "strengths": ["Optional skill present"],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": ["job_requirement_review", "resume_analysis_review"],
                "confidence": 0.8,
            },
        }

    monkeypatch.setattr(nodes, "_gpt_matching_assessment", _fake_gpt)

    base_state = {
        "candidate_profile": {
            "skills": ["Figma"],
            "education_level": "bachelor",
            "school": "",
            "experience_years": 3,
            "experience_summary": "Designed product interfaces and collaborated with engineers.",
        },
        "structured_job_requirements": {
            "title": "Product Designer",
            "position": "Product Designer",
            "summary": "Own interface design and collaborate across product teams.",
            "mandatory_skills": [],
            "preferred_skills": [],
            "nice_to_have": ["Figma"],
            "seniority": "mid",
            "role_family": "go_to_market",
        },
        "job_requirement_review": {"review": "jr"},
        "resume_analysis_review": {"review": "rr"},
        "messages": [],
    }

    learning_state = {
        **base_state,
        "candidate_profile": {
            **base_state["candidate_profile"],
            "proficiency_levels": {"figma": "learning"},
        },
    }
    expert_state = {
        **base_state,
        "candidate_profile": {
            **base_state["candidate_profile"],
            "proficiency_levels": {"figma": "expert"},
        },
    }

    learning = await nodes.matching_node(learning_state)
    expert = await nodes.matching_node(expert_state)

    assert learning["score_components"]["nice_to_have"]["score"] < expert["score_components"]["nice_to_have"]["score"]
    assert learning["score_components"]["nice_to_have"]["matched"] == expert["score_components"]["nice_to_have"]["matched"] == 1


@pytest.mark.asyncio
async def test_matching_node_degrades_on_model_runtime_misconfig(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_gpt(**_kwargs):
        raise openai_client.OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "Model response was incomplete because max_output_tokens was exhausted",
        )

    monkeypatch.setattr(nodes, "_gpt_matching_assessment", _fake_gpt)

    state = {
        "candidate_profile": {
            "skills": ["Python", "FastAPI"],
            "education_level": "bachelor",
            "school": "",
            "experience_years": 4,
            "experience_summary": "Built APIs and backend services.",
        },
        "structured_job_requirements": {
            "position": "Backend Engineer",
            "summary": "Own backend APIs and services.",
            "mandatory_skills": ["Python", "FastAPI"],
            "preferred_skills": ["Docker"],
            "seniority": "mid",
        },
        "job_requirement_review": {"review": "jr"},
        "resume_analysis_review": {"review": "rr"},
        "messages": [],
    }

    result = await nodes.matching_node(state)

    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["analysis_runtime"]["error_code"] == "MODEL_RUNTIME_MISCONFIG"
    assert "max_output_tokens" in result["analysis_runtime"]["error_detail"]
    assert result["analysis_runtime"]["response_status"] == "incomplete"
    assert result["analysis_runtime"]["incomplete_reason"] == "max_output_tokens"


def test_matching_graph_conditional_edge_handles_empty_messages() -> None:
    assert matching_graph.conditional_edge({"messages": []}) == matching_graph.END


@pytest.mark.asyncio
async def test_matching_assessment_uses_expanded_user_text_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    async def _fake_create_model_response(**kwargs):
        captured.update(kwargs)
        return types.SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "score": 84.0,
                    "confidence": 0.82,
                    "reasoning": "Strong skill and experience alignment.",
                    "missing_mandatory": [],
                    "missing_preferred": ["kubernetes"],
                    "matched_primary": ["python", "fastapi"],
                    "matched_additional": ["docker"],
                    "evidence": ["python experience", "fastapi delivery"],
                }
            ),
        )

    monkeypatch.setattr(nodes, "require_openai_client", lambda: object())
    monkeypatch.setattr(nodes, "get_openai_settings", lambda: {"model": "gpt-5.4-2026-03-05"})
    monkeypatch.setattr(nodes, "create_model_response", _fake_create_model_response)

    await nodes._gpt_matching_assessment(
        candidate_extract={
            "skills": ", ".join(f"candidate_skill_{index}" for index in range(120)),
            "education_level": "bachelor",
            "school": "State University",
            "experience_years": 9.0,
            "experience_summary": " ".join(f"experience_{index}" for index in range(500)),
        },
        job_extract={
            "position": "Backend Engineer",
            "summary": " ".join(f"requirement_{index}" for index in range(500)),
            "mandatory": ", ".join(f"required_{index}" for index in range(80)),
            "preferred": ", ".join(f"preferred_{index}" for index in range(80)),
            "seniority": "senior",
        },
        role_family="engineering",
        state={
            "job_requirement_remarks": " ".join(f"jr_{index}" for index in range(600)),
            "resume_analysis_remarks": " ".join(f"rr_{index}" for index in range(600)),
        },
    )

    assert len(str(captured["user_text"])) == 12000
    assert captured["max_output_tokens"] == 1800
