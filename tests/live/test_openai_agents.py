"""Live OpenAI integration tests against running services."""
from __future__ import annotations

import os

import httpx
import pytest


def _live_enabled() -> bool:
    return os.getenv("RUN_LIVE_OPENAI") == "1" and bool(os.getenv("OPENAI_API_KEY"))


@pytest.mark.live
def test_explanation_agent_live():
    if not _live_enabled():
        pytest.skip("RUN_LIVE_OPENAI and OPENAI_API_KEY required")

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
        },
        "candidate_profile": {"experience_summary": "5 years Python"},
    }

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(base_url, json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert "explanation" in data
        explanation = data["explanation"]
        assert isinstance(explanation.get("summary"), str) and explanation["summary"].strip()
        assert isinstance(explanation.get("key_points"), list)
        assert isinstance(explanation.get("evidence_citations"), list)


@pytest.mark.live
def test_escalation_agent_live():
    if not _live_enabled():
        pytest.skip("RUN_LIVE_OPENAI and OPENAI_API_KEY required")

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
        resp = client.post(base_url, json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert "escalation_decision" in data
        decision = data["escalation_decision"]
        assert decision.get("action") in {"ACCEPT", "REJECT", "ESCALATE"}
        assert isinstance(decision.get("confidence"), (int, float))
        assert isinstance(decision.get("reason"), str) and decision["reason"].strip()
