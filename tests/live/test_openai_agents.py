"""Live OpenAI integration tests against running services."""
from __future__ import annotations

import os

import httpx
import pytest

from shared.internal_auth import build_internal_service_auth_headers

def _live_enabled() -> bool:
    return (
        os.getenv("RUN_LIVE_OPENAI") == "1"
        and bool(os.getenv("OPENAI_API_KEY"))
        and bool(build_internal_service_auth_headers())
    )


def _live_headers() -> dict[str, str]:
    return build_internal_service_auth_headers()


def _assert_role_agent_runtime(data: dict[str, object]) -> None:
    runtime = data.get("analysis_runtime")
    assert isinstance(runtime, dict)
    assert runtime.get("model") == os.getenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    assert runtime.get("provider") == "openai"
    assert runtime.get("status") == "ok"
    assert runtime.get("reasoning_effort") == "none"
    assert not runtime.get("error_code")

    review = data.get("review")
    assert isinstance(review, dict)
    assert review.get("status") == "ok"


@pytest.mark.live
def test_job_requirement_agent_live():
    if not _live_enabled():
        pytest.skip("RUN_LIVE_OPENAI, OPENAI_API_KEY, and INTERNAL_SERVICE_AUTH_TOKEN required")

    base_url = os.getenv("JOB_REQUIREMENT_URL", "http://localhost:8001/run")
    payload = {
        "title": "Backend Engineer",
        "description": "Build Python and FastAPI backend services. SQL is required. Docker is preferred.",
        "mandatory_skills": ["python", "fastapi", "sql"],
        "preferred_skills": ["docker"],
    }

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(base_url, json=payload, headers=_live_headers())
        assert resp.status_code == 200
        data = resp.json()
        _assert_role_agent_runtime(data)
        assert "structured_job_requirements" in data
        structured = data["structured_job_requirements"]
        assert isinstance(structured.get("mandatory_skills"), list)
        assert isinstance(structured.get("cultural_fit"), dict)


@pytest.mark.live
def test_resume_analysis_agent_live():
    if not _live_enabled():
        pytest.skip("RUN_LIVE_OPENAI, OPENAI_API_KEY, and INTERNAL_SERVICE_AUTH_TOKEN required")

    base_url = os.getenv("RESUME_ANALYSIS_URL", "http://localhost:8002/run")
    payload = {
        "candidate_id": "cand-live-001",
        "content": (
            "Alex Candidate\n"
            "Backend Engineer with 5 years building Python APIs, FastAPI services, Docker deployments, and SQL systems.\n"
            "Education: Bachelor of Computer Science.\n"
        ),
        "skills": [],
        "experience_years": 0.0,
    }

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(base_url, json=payload, headers=_live_headers())
        assert resp.status_code == 200
        data = resp.json()
        _assert_role_agent_runtime(data)
        assert "candidate_profile" in data
        profile = data["candidate_profile"]
        assert isinstance(profile.get("skills"), list)
        assert isinstance(profile.get("proficiency_levels"), dict)


@pytest.mark.live
def test_matching_agent_live():
    if not _live_enabled():
        pytest.skip("RUN_LIVE_OPENAI, OPENAI_API_KEY, and INTERNAL_SERVICE_AUTH_TOKEN required")

    base_url = os.getenv("MATCHING_URL", "http://localhost:8003/run")
    payload = {
        "candidate_profile": {
            "candidate_id": "cand-live-001",
            "skills": ["python", "fastapi", "docker"],
            "experience_summary": "Built Python APIs and Dockerized backend services.",
            "experience_years": 5.0,
            "education_level": "bachelor",
            "school": "NUS",
            "proficiency_levels": {"python": "advanced"},
        },
        "structured_job_requirements": {
            "mandatory_skills": ["python", "fastapi"],
            "preferred_skills": ["docker", "kubernetes"],
            "nice_to_have": [],
            "experience_level": "mid-level",
            "position": "Backend Engineer",
            "summary": "Need Python and FastAPI delivery experience.",
            "seniority": "mid",
        },
        "job_requirement_remarks": "Core backend requirements are explicit.",
        "resume_analysis_remarks": "Resume shows repeated backend delivery work.",
    }

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(base_url, json=payload, headers=_live_headers())
        assert resp.status_code == 200
        data = resp.json()
        _assert_role_agent_runtime(data)
        assert "matching_score" in data
        matching_score = data["matching_score"]
        assert isinstance(matching_score.get("score"), (int, float))
        assert isinstance(matching_score.get("reasoning"), str) and matching_score["reasoning"].strip()


@pytest.mark.live
def test_fairness_agent_live():
    if not _live_enabled():
        pytest.skip("RUN_LIVE_OPENAI, OPENAI_API_KEY, and INTERNAL_SERVICE_AUTH_TOKEN required")

    base_url = os.getenv("FAIRNESS_URL", "http://localhost:8004/run")
    payload = {
        "matching_score": {
            "score": 88.0,
            "reasoning": "Strong match based on Python and FastAPI evidence.",
            "evidence": ["Primary matched skills: 2"],
            "matched_skills": {"python": "primary", "fastapi": "primary"},
        },
        "candidate_profile": {
            "candidate_id": "cand-live-001",
            "skills": ["python", "fastapi", "docker"],
            "experience_summary": "Built Python APIs and Dockerized backend services.",
            "experience_years": 5.0,
            "education_level": "bachelor",
            "school": "NUS",
            "proficiency_levels": {"python": "advanced"},
        },
        "matching_remarks": "Strong backend fit.",
        "job_requirement_remarks": "Core backend requirements are explicit.",
        "resume_analysis_remarks": "Resume shows repeated backend delivery work.",
    }

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(base_url, json=payload, headers=_live_headers())
        assert resp.status_code == 200
        data = resp.json()
        _assert_role_agent_runtime(data)
        assert "fairness_audit" in data
        audit = data["fairness_audit"]
        assert audit.get("recommendation") in {"ACCEPT", "REJECT", "ESCALATE"}
        assert isinstance(audit.get("flags"), list)


@pytest.mark.live
def test_explanation_agent_live():
    if not _live_enabled():
        pytest.skip("RUN_LIVE_OPENAI, OPENAI_API_KEY, and INTERNAL_SERVICE_AUTH_TOKEN required")

    base_url = os.getenv("EXPLANATION_URL", "http://localhost:8005/run")
    payload = {
        "matching_score": {
            "score": 88.0,
            "reasoning": "Strong match",
            "evidence": [],
            "matched_skills": {"python": "mandatory"},
        },
        "fairness_audit": {
            "is_fair": True,
            "flags": [],
            "bias_detected": False,
            "recommendation": "ACCEPT",
            "fairness_risk": "LOW",
            "needs_review": False,
        },
        "candidate_profile": {"experience_summary": "5 years Python", "skills": ["python", "fastapi"]},
    }

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(base_url, json=payload, headers=_live_headers())
        assert resp.status_code == 200
        data = resp.json()
        _assert_role_agent_runtime(data)
        assert "explanation" in data
        explanation = data["explanation"]
        assert isinstance(explanation.get("summary"), str) and explanation["summary"].strip()
        assert isinstance(explanation.get("key_points"), list)
        assert isinstance(explanation.get("evidence_citations"), list)


@pytest.mark.live
def test_escalation_agent_live():
    if not _live_enabled():
        pytest.skip("RUN_LIVE_OPENAI, OPENAI_API_KEY, and INTERNAL_SERVICE_AUTH_TOKEN required")

    base_url = os.getenv("ESCALATION_URL", "http://localhost:8006/run")
    payload = {
        "matching_score": {
            "score": 90.0,
            "reasoning": "Strong match",
            "evidence": [],
            "matched_skills": {"python": "mandatory"},
        },
        "fairness_audit": {
            "is_fair": True,
            "bias_detected": False,
            "recommendation": "ACCEPT",
        },
    }

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(base_url, json=payload, headers=_live_headers())
        assert resp.status_code == 200
        data = resp.json()
        _assert_role_agent_runtime(data)
        assert "escalation_decision" in data
        decision = data["escalation_decision"]
        assert decision.get("action") in {"ACCEPT", "REJECT", "ESCALATE"}
        assert isinstance(decision.get("confidence"), (int, float))
        assert isinstance(decision.get("reason"), str) and decision["reason"].strip()
