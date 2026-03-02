"""Tests for matching node fallback behavior."""
from __future__ import annotations

import pytest

from services.matching import nodes
from services.matching import graph as matching_graph


@pytest.fixture(autouse=True)
def _disable_real_openai_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep matching-node unit tests deterministic and offline."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_GPT52_REQUIRED", "false")


@pytest.mark.asyncio
async def test_matching_node_uses_deterministic_fallback_without_llm(monkeypatch):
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
        "messages": [],
    }

    result = await nodes.matching_node(state)

    assert isinstance(result.get("score"), (int, float))
    assert result.get("reasoning")
    assert "skills_mandatory" in result.get("score_components", {})
    assert "skills_preferred" in result.get("score_components", {})


def test_matching_graph_conditional_edge_handles_empty_messages():
    assert matching_graph.conditional_edge({"messages": []}) == matching_graph.END


@pytest.mark.asyncio
async def test_matching_node_fallback_sets_role_family_and_hard_mandatory_metrics(monkeypatch):
    state = {
        "candidate_profile": {
            "skills": ["Python"],
            "education_level": "bachelor",
            "school": "",
            "experience_years": 6,
            "experience_summary": "Built backend systems and APIs.",
        },
        "structured_job_requirements": {
            "title": "Senior Backend Engineer",
            "position": "Backend Engineer",
            "summary": "Own backend APIs and reliability.",
            "mandatory_skills": ["Python", "AWS"],
            "hard_mandatory_skills": ["Python", "AWS", "Terraform"],
            "preferred_skills": ["Docker"],
            "seniority": "senior",
        },
        "messages": [],
    }

    result = await nodes.matching_node(state)

    assert result["role_family"] == "engineering"
    mandatory = result["score_components"]["skills_mandatory"]
    assert mandatory["hard_required_total"] == 0
    assert mandatory["hard_coverage_ratio"] == 1.0
    assert isinstance(result.get("scoring_profile"), str)
