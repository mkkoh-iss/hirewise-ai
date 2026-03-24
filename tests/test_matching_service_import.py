"""Regression test for matching service module import dependencies."""
from __future__ import annotations

import importlib

import services.matching.nodes as matching_nodes
from fastapi.testclient import TestClient

import services.matching.app as matching_app
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER
from shared.schemas import AgentReview


def test_matching_service_imports_successfully():
    module = importlib.import_module("services.matching.app")
    assert hasattr(module, "app")


def _run_payload() -> dict:
    return {
        "candidate_profile": {
            "candidate_id": "cand_matching_service",
            "skills": ["python", "docker"],
            "experience_summary": "Built Python APIs and Dockerized services.",
            "experience_years": 5.0,
            "education_level": "bachelor",
            "school": "NUS",
            "proficiency_levels": {"python": "senior"},
        },
        "structured_job_requirements": {
            "mandatory_skills": ["python"],
            "preferred_skills": ["docker", "kubernetes"],
            "nice_to_have": [],
            "experience_level": "mid",
            "position": "Backend Engineer",
            "summary": "Need Python and Docker.",
            "seniority": "mid",
        },
        "job_requirement_remarks": "Job requirement review complete.",
        "resume_analysis_remarks": "Resume analysis review complete.",
    }


def test_matching_prefs_get_returns_weights(monkeypatch):
    monkeypatch.setattr(
        matching_app,
        "get_preferences",
        lambda: {"skills_mandatory": 40, "skills_preferred": 20, "experience": 20, "education": 20},
    )
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    client = TestClient(matching_app.app)
    response = client.get(
        "/prefs",
        headers={INTERNAL_SERVICE_AUTH_HEADER: "s" * 24},
    )
    assert response.status_code == 200
    assert response.json()["skills_mandatory"] == 40


def test_matching_prefs_post_updates_weights(monkeypatch):
    captured: dict[str, object] = {}

    def _fake_set_preferences(new_prefs: dict) -> None:
        captured["prefs"] = dict(new_prefs)

    monkeypatch.setattr(matching_app, "set_preferences", _fake_set_preferences)
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    client = TestClient(matching_app.app)
    response = client.post(
        "/prefs",
        json={
            "skills_mandatory": 40,
            "skills_preferred": 20,
            "experience": 20,
            "education": 20,
        },
        headers={INTERNAL_SERVICE_AUTH_HEADER: "s" * 24},
    )
    assert response.status_code == 200
    assert captured["prefs"]["skills_mandatory"] == 40


def test_matching_prefs_requires_internal_token(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    client = TestClient(matching_app.app)

    missing_get = client.get("/prefs")
    assert missing_get.status_code == 401
    assert missing_get.json()["detail"]["error_code"] == "INTERNAL_AUTH_FAILED"

    missing_post = client.post(
        "/prefs",
        json={"skills_mandatory": 40, "skills_preferred": 20, "experience": 20, "education": 20},
    )
    assert missing_post.status_code == 401
    assert missing_post.json()["detail"]["error_code"] == "INTERNAL_AUTH_FAILED"


def test_matching_run_round_trips_review_through_real_graph(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "false")
    monkeypatch.setattr("services.matching.app.log_event", lambda *a, **kw: None)

    async def _fake_matching_assessment(**_kwargs):
        return {
            "score": 88.0,
            "confidence": 0.91,
            "reasoning": "The candidate covers the core backend stack with strong evidence.",
            "evidence": ["Python and Docker evidence found."],
            "missing_mandatory": [],
            "missing_preferred": ["kubernetes"],
            "matched_primary": ["python"],
            "matched_additional": ["docker"],
            "review": {
                "summary": "Strong merit match.",
                "detailed_remarks": "Mandatory skills are covered and the candidate has credible backend delivery evidence.",
                "domain_lens": "Direct fit, transferable fit, and evidence sufficiency",
                "strengths": ["Primary requirements are covered"],
                "weaknesses": ["One preferred gap remains"],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["job_requirement_review", "resume_analysis_review"],
                "confidence": 0.91,
                "recommendation": "ACCEPT",
                "rationale": "The candidate meets the core requirements with strong supporting evidence.",
                "unresolved_concerns": [],
            },
        }

    monkeypatch.setattr(matching_nodes, "_gpt_matching_assessment", _fake_matching_assessment)
    with TestClient(matching_app.app) as client:
        response = client.post(
            "/run",
            json=_run_payload(),
            headers={INTERNAL_SERVICE_AUTH_HEADER: "s" * 24},
        )

    assert response.status_code == 200
    payload = response.json()
    review = AgentReview.model_validate(payload["review"])
    assert review.persona_role == "Matching"
    assert review.status == "ok"
    assert payload["analysis_runtime"]["status"] == "ok"


def test_matching_run_synthesizes_degraded_review_when_graph_output_omits_review(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "false")
    monkeypatch.setattr("services.matching.app.log_event", lambda *a, **kw: None)

    async def _fake_invoke(state):
        return {
            **state,
            "score": 63.0,
            "reasoning": "Graph output omitted the matching review payload.",
            "score_components": {
                "skills_mandatory": {"score": 36.0, "weight": 45.0},
                "skills_preferred": {"score": 8.0, "weight": 20.0},
                "experience": {"score": 11.0, "weight": 20.0},
                "education": {"score": 8.0, "weight": 15.0},
            },
            "eligibility_components": {},
            "criteria_version": "eligibility_v1",
            "missing_skills": {"mandatory": ["aws"], "preferred": ["kubernetes"]},
            "role_family": "engineering",
            "scoring_profile": "engineering",
        }

    monkeypatch.setattr("services.matching.agent.graph.ainvoke", _fake_invoke)
    with TestClient(matching_app.app) as client:
        response = client.post(
            "/run",
            json=_run_payload(),
            headers={INTERNAL_SERVICE_AUTH_HEADER: "s" * 24},
        )

    assert response.status_code == 200
    review = AgentReview.model_validate(response.json()["review"])
    assert review.status == "degraded"
    assert review.recommendation == "ESCALATE"
