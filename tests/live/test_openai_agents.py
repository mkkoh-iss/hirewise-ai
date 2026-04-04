"""Deterministic service contract tests for the FastAPI agent apps."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

import services.escalation.app as escalation_app_module
import services.explanation.app as explanation_app_module
import services.fairness.app as fairness_app_module
import services.job_requirement.app as job_requirement_app_module
import services.matching.app as matching_app_module
import services.resume_analysis.app as resume_analysis_app_module
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER


AsyncExecute = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


@pytest.fixture
def internal_auth(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    token = "integration-test-internal-auth-token-0123456789"
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", token)
    return {INTERNAL_SERVICE_AUTH_HEADER: token}


@pytest.fixture(autouse=True)
def stub_service_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(job_requirement_app_module, "log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(resume_analysis_app_module, "log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(matching_app_module, "log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(fairness_app_module, "log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(explanation_app_module, "log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(escalation_app_module, "log_event", lambda *args, **kwargs: None)


def _install_stub_agent(
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    response: dict[str, Any],
) -> None:
    async def _execute(_: dict[str, Any]) -> dict[str, Any]:
        return response

    monkeypatch.setattr(module.agent, "execute", _execute)


def test_job_requirement_service_requires_internal_auth() -> None:
    with TestClient(job_requirement_app_module.app) as client:
        response = client.post(
            "/run",
            json={
                "title": "Backend Engineer",
                "description": "Python and SQL required.",
                "mandatory_skills": ["python", "sql"],
                "preferred_skills": ["docker"],
            },
        )
    assert response.status_code == 401
    assert response.json()["detail"]["error_code"] == "INTERNAL_AUTH_FAILED"


def test_job_requirement_service_run_returns_agent_payload(
    monkeypatch: pytest.MonkeyPatch,
    internal_auth: dict[str, str],
) -> None:
    _install_stub_agent(
        monkeypatch,
        job_requirement_app_module,
        {
            "structured_job_requirements": {
                "mandatory_skills": ["python", "sql"],
                "preferred_skills": ["docker"],
                "position": "Backend Engineer",
                "cultural_fit": {"collaboration": "high"},
            },
            "review": {"status": "ok"},
            "analysis_runtime": {"status": "ok"},
        },
    )

    with TestClient(job_requirement_app_module.app) as client:
        response = client.post(
            "/run",
            json={
                "title": "Backend Engineer",
                "description": "Python and SQL required.",
                "mandatory_skills": ["python", "sql"],
                "preferred_skills": ["docker"],
            },
            headers=internal_auth,
        )
    assert response.status_code == 200
    data = response.json()
    assert data["structured_job_requirements"]["mandatory_skills"] == ["python", "sql"]
    assert data["review"]["status"] == "ok"


def test_resume_analysis_service_run_returns_agent_payload(
    monkeypatch: pytest.MonkeyPatch,
    internal_auth: dict[str, str],
) -> None:
    _install_stub_agent(
        monkeypatch,
        resume_analysis_app_module,
        {
            "candidate_profile": {
                "candidate_id": "cand-001",
                "skills": ["python", "fastapi"],
                "proficiency_levels": {"python": "advanced"},
            },
            "review": {"status": "ok"},
            "analysis_runtime": {"status": "ok"},
        },
    )

    with TestClient(resume_analysis_app_module.app) as client:
        response = client.post(
            "/run",
            json={
                "candidate_id": "cand-001",
                "content": "Python FastAPI backend engineer",
                "skills": [],
                "experience_years": 0,
            },
            headers=internal_auth,
        )
    assert response.status_code == 200
    data = response.json()
    assert data["candidate_profile"]["skills"] == ["python", "fastapi"]


def test_matching_service_run_and_prefs_require_auth(
    monkeypatch: pytest.MonkeyPatch,
    internal_auth: dict[str, str],
) -> None:
    _install_stub_agent(
        monkeypatch,
        matching_app_module,
        {
            "matching_score": {
                "score": 87.0,
                "reasoning": "Strong backend match",
                "score_components": {
                    "mandatory": {"score": 40.0, "weight": 40.0},
                    "preferred": {"score": 20.0, "weight": 20.0},
                },
                "missing_skills": {"mandatory": [], "preferred": []},
            },
            "review": {"status": "ok"},
            "analysis_runtime": {"status": "ok"},
        },
    )

    with TestClient(matching_app_module.app) as client:
        unauthorized = client.get("/prefs")
        assert unauthorized.status_code == 401

        run_response = client.post(
            "/run",
            json={
                "candidate_profile": {"skills": ["python", "fastapi"]},
                "structured_job_requirements": {"mandatory_skills": ["python"]},
            },
            headers=internal_auth,
        )
        assert run_response.status_code == 200
        assert run_response.json()["matching_score"]["score"] == 87.0

        prefs_response = client.get("/prefs", headers=internal_auth)
        assert prefs_response.status_code == 200
        assert prefs_response.json() == {
            "skills_mandatory": 40,
            "skills_preferred": 20,
            "experience": 20,
            "education": 20,
        }


def test_fairness_service_run_returns_agent_payload(
    monkeypatch: pytest.MonkeyPatch,
    internal_auth: dict[str, str],
) -> None:
    _install_stub_agent(
        monkeypatch,
        fairness_app_module,
        {
            "fairness_audit": {
                "recommendation": "ACCEPT",
                "flags": [],
                "bias_detected": False,
            },
            "review": {"status": "ok"},
            "analysis_runtime": {"status": "ok"},
        },
    )

    with TestClient(fairness_app_module.app) as client:
        response = client.post(
            "/run",
            json={"matching_score": {"score": 88.0}, "candidate_profile": {"skills": ["python"]}},
            headers=internal_auth,
        )
    assert response.status_code == 200
    assert response.json()["fairness_audit"]["recommendation"] == "ACCEPT"


def test_explanation_service_run_returns_agent_payload(
    monkeypatch: pytest.MonkeyPatch,
    internal_auth: dict[str, str],
) -> None:
    _install_stub_agent(
        monkeypatch,
        explanation_app_module,
        {
            "explanation": {
                "summary": "Clear backend fit.",
                "key_points": ["Python evidence"],
                "evidence_citations": [],
            },
            "review": {"status": "ok"},
            "analysis_runtime": {"status": "ok"},
        },
    )

    with TestClient(explanation_app_module.app) as client:
        response = client.post(
            "/run",
            json={
                "matching_score": {"score": 88.0},
                "fairness_audit": {"recommendation": "ACCEPT"},
                "candidate_profile": {"skills": ["python"]},
            },
            headers=internal_auth,
        )
    assert response.status_code == 200
    assert response.json()["explanation"]["summary"] == "Clear backend fit."


def test_escalation_service_run_returns_agent_payload(
    monkeypatch: pytest.MonkeyPatch,
    internal_auth: dict[str, str],
) -> None:
    _install_stub_agent(
        monkeypatch,
        escalation_app_module,
        {
            "escalation_decision": {
                "action": "ESCALATE",
                "confidence": 0.72,
                "reason": "Manual review required.",
            },
            "review": {"status": "ok"},
            "analysis_runtime": {"status": "ok"},
        },
    )

    with TestClient(escalation_app_module.app) as client:
        response = client.post(
            "/run",
            json={"matching_score": {"score": 55.0}, "fairness_audit": {"recommendation": "ESCALATE"}},
            headers=internal_auth,
        )
    assert response.status_code == 200
    assert response.json()["escalation_decision"]["action"] == "ESCALATE"
