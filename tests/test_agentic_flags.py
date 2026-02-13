"""Tests for agentic feature flags."""
import asyncio

import pytest

from services.orchestrator import agentic


def test_agentic_order_flags_disabled(monkeypatch):
    monkeypatch.setenv("ENABLE_LOCALIZATION", "false")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "false")

    order = agentic.build_agent_order()

    assert "localization" not in order
    assert "skill_normalization" not in order
    assert order == [
        "job_requirement",
        "resume_analysis",
        "matching",
        "fairness",
        "explanation",
        "escalation",
    ]


def test_agentic_order_flags_enabled(monkeypatch):
    monkeypatch.setenv("ENABLE_LOCALIZATION", "true")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "true")

    order = agentic.build_agent_order()

    assert order == [
        "job_requirement",
        "localization",
        "resume_analysis",
        "skill_normalization",
        "matching",
        "fairness",
        "explanation",
        "escalation",
    ]


def test_agentic_order_partial_flags(monkeypatch):
    monkeypatch.setenv("ENABLE_LOCALIZATION", "false")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "true")

    order = agentic.build_agent_order()

    assert "localization" not in order
    assert "skill_normalization" in order
    assert order == [
        "job_requirement",
        "resume_analysis",
        "skill_normalization",
        "matching",
        "fairness",
        "explanation",
        "escalation",
    ]


@pytest.mark.asyncio
async def test_select_next_agent_skips_client_init_without_coordinator(monkeypatch):
    monkeypatch.delenv("AGENTIC_COORDINATOR_MODEL", raising=False)

    def _boom():
        raise AssertionError("get_openai_client should not be called when coordinator model is disabled")

    monkeypatch.setattr(agentic, "get_openai_client", _boom)
    selected = await agentic._select_next_agent({"messages": [], "trace": []}, ["job_requirement"])
    assert selected == "job_requirement"


@pytest.mark.asyncio
async def test_terminal_agents_run_in_parallel_with_deterministic_trace_order(monkeypatch):
    monkeypatch.setenv("AGENTIC_COORDINATOR_MODEL", "")
    monkeypatch.setenv("AGENTIC_ENABLE_TERMINAL_PARALLELISM", "true")
    monkeypatch.setenv("ENABLE_LOCALIZATION", "false")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "false")

    explanation_started = asyncio.Event()
    escalation_started = asyncio.Event()

    async def _fake_post_json(url: str, payload):
        if url.endswith(":8001/run"):
            return {
                "structured_job_requirements": {
                    "mandatory_skills": ["python"],
                    "preferred_skills": [],
                    "nice_to_have": [],
                    "experience_level": "mid",
                }
            }
        if url.endswith(":8002/run"):
            return {
                "candidate_profile": {
                    "candidate_id": payload.get("candidate_id", "cand_001"),
                    "skills": ["python"],
                    "experience_summary": "Backend engineer",
                    "proficiency_levels": {"python": "senior"},
                }
            }
        if url.endswith(":8003/run"):
            return {
                "matching_score": {
                    "score": 90.0,
                    "reasoning": "Strong fit",
                    "evidence": ["Python"],
                    "matched_skills": {"python": "mandatory"},
                }
            }
        if url.endswith(":8004/run"):
            return {
                "fairness_audit": {
                    "is_fair": True,
                    "flags": [],
                    "bias_detected": False,
                    "recommendation": "ACCEPT",
                }
            }
        if url.endswith(":8005/run"):
            explanation_started.set()
            await asyncio.wait_for(escalation_started.wait(), timeout=0.25)
            return {"explanation": {"summary": "Clear fit", "key_points": [], "evidence_citations": []}}
        if url.endswith(":8006/run"):
            escalation_started.set()
            await asyncio.wait_for(explanation_started.wait(), timeout=0.25)
            return {
                "escalation_decision": {
                    "action": "ACCEPT",
                    "confidence": 0.92,
                    "reason": "No fairness issues",
                }
            }
        raise AssertionError(f"Unexpected URL: {url}")

    result = await agentic.run_agentic_pipeline(
        job={
            "id": 1,
            "title": "Backend Engineer",
            "description": "Need python",
            "mandatory_skills": ["python"],
            "preferred_skills": [],
        },
        candidate={"candidate_id": "cand_001", "extracted_text": "Python backend engineer"},
        trace_id="trace-parallel",
        job_id="1",
        post_json=_fake_post_json,
    )
    trace = result["screening_result"]["reasoning_trace"]["agentic_trace"]
    assert [step["agent_id"] for step in trace[-2:]] == ["explanation", "escalation"]
