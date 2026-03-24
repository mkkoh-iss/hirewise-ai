"""Regression tests for internal service-to-service auth on /run endpoints."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import services.matching.app as matching_app_module
from services.escalation.app import app as escalation_app
from services.explanation.app import app as explanation_app
from services.fairness.app import app as fairness_app
from services.job_requirement.app import app as job_requirement_app
from services.matching.app import app as matching_app
from services.resume_analysis.app import app as resume_analysis_app
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER


SERVICE_CASES = [
    (
        "job_requirement",
        job_requirement_app,
        {"title": "Backend Engineer", "description": "Python role", "mandatory_skills": [], "preferred_skills": []},
    ),
    (
        "resume_analysis",
        resume_analysis_app,
        {"candidate_id": "cand_1", "content": "resume text", "skills": [], "experience_years": 2.0},
    ),
    ("matching", matching_app, {}),
    ("fairness", fairness_app, {}),
    ("explanation", explanation_app, {}),
    ("escalation", escalation_app, {}),
]


@pytest.mark.parametrize(("service_name", "service_app", "payload"), SERVICE_CASES)
def test_run_requires_valid_internal_token(monkeypatch, service_name, service_app, payload):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    client = TestClient(service_app)

    missing = client.post("/run", json=payload)
    assert missing.status_code == 401, service_name
    assert missing.json()["detail"]["error_code"] == "INTERNAL_AUTH_FAILED"

    wrong = client.post("/run", json=payload, headers={INTERNAL_SERVICE_AUTH_HEADER: "wrong-token"})
    assert wrong.status_code == 401, service_name
    assert wrong.json()["detail"]["error_code"] == "INTERNAL_AUTH_FAILED"


def test_run_returns_503_when_internal_token_missing(monkeypatch):
    monkeypatch.delenv("INTERNAL_SERVICE_AUTH_TOKEN", raising=False)
    client = TestClient(matching_app)
    response = client.post("/run", json={})
    assert response.status_code == 503
    assert response.json()["detail"]["error_code"] == "INTERNAL_AUTH_MISCONFIGURED"


def test_matching_run_accepts_valid_internal_token(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "false")
    # Prevent Redis connection for logging
    monkeypatch.setattr("services.matching.app.log_event", lambda *a, **kw: None)

    async def _fake_execute(self, _state):
        return {
            "matching_score": {
                "score": 82.0,
                "merit_score": 82.0,
                "score_components": {
                    "skills_mandatory": {"score": 41.0, "weight": 45.0},
                    "skills_preferred": {"score": 16.0, "weight": 20.0},
                    "experience": {"score": 15.0, "weight": 20.0},
                    "education": {"score": 10.0, "weight": 15.0},
                },
                "eligibility_components": {},
                "criteria_version": "eligibility_v1",
                "missing_skills": {"mandatory": [], "preferred": []},
                "reasoning": "Strong backend fit.",
                "matched_skills": {"python": "primary"},
                "matched_evidence": ["python: primary"],
                "evidence": ["Strong backend fit."],
                "confidence": 0.82,
                "evidence_confidence": 0.82,
                "insufficient_evidence_reasons": [],
                "role_family": "engineering",
                "scoring_profile": "engineering",
            },
            "review": {
                "persona_role": "Matching",
                "summary": "Matching review complete.",
                "detailed_remarks": "Mandatory skills are covered.",
                "strengths": ["Core skills matched"],
                "weaknesses": [],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["matching_score"],
                "confidence": 0.82,
                "recommendation": "ACCEPT",
                "rationale": "Matching evidence supports a strong fit.",
                "unresolved_concerns": [],
                "status": "ok",
            },
            "analysis_runtime": {
                "model": "gpt-5.4-2026-03-05",
                "reasoning_effort": "xhigh",
                "provider": "openai",
                "latency_ms": 12,
                "status": "ok",
                "error_code": "",
            },
        }

    monkeypatch.setattr(matching_app_module, "agent", type("_AgentStub", (), {"execute": _fake_execute})())
    client = TestClient(matching_app)
    response = client.post(
        "/run",
        json={"candidate_profile": {}, "structured_job_requirements": {}},
        headers={INTERNAL_SERVICE_AUTH_HEADER: "s" * 24},
    )
    assert response.status_code == 200
    assert response.json()["review"]["persona_role"] == "Matching"


def test_health_remains_public_without_internal_token(monkeypatch):
    monkeypatch.delenv("INTERNAL_SERVICE_AUTH_TOKEN", raising=False)
    client = TestClient(job_requirement_app)
    response = client.get("/health")
    assert response.status_code == 200
