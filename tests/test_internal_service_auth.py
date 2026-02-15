"""Regression tests for internal service-to-service auth on /run endpoints."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.escalation.app import app as escalation_app
from services.explanation.app import app as explanation_app
from services.fairness.app import app as fairness_app
from services.job_requirement.app import app as job_requirement_app
from services.localization.app import app as localization_app
from services.matching.app import app as matching_app
from services.resume_analysis.app import app as resume_analysis_app
from services.skill_normalization.app import app as skill_normalization_app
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
    (
        "localization",
        localization_app,
        {"candidate_id": "cand_1", "content": "resume text", "skills": [], "experience_years": 2.0},
    ),
    (
        "skill_normalization",
        skill_normalization_app,
        {
            "candidate_profile": {
                "candidate_id": "cand_1",
                "skills": [],
                "experience_summary": "",
                "proficiency_levels": {},
            },
            "structured_job_requirements": {
                "mandatory_skills": [],
                "preferred_skills": [],
                "nice_to_have": [],
                "experience_level": "mid-level",
            },
        },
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


def test_health_remains_public_without_internal_token(monkeypatch):
    monkeypatch.delenv("INTERNAL_SERVICE_AUTH_TOKEN", raising=False)
    client = TestClient(job_requirement_app)
    response = client.get("/health")
    assert response.status_code == 200
