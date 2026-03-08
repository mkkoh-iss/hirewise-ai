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
