"""Tests for fixed nine-agent pipeline ordering and orchestration behavior."""
from __future__ import annotations

import asyncio

import pytest

from services.orchestrator import agentic


def _review(role: str) -> dict[str, object]:
    return {
        "persona_role": role,
        "persona_version": f"{role.lower().replace(' ', '_')}_v1",
        "summary": f"{role} summary",
        "detailed_remarks": f"{role} remarks",
        "strengths": [],
        "weaknesses": [],
        "risks": [],
        "ambiguities": [],
        "evidence_refs": [],
        "confidence": 0.8,
        "status": "ok",
    }


def test_agentic_order_returns_fixed_pipeline() -> None:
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


@pytest.mark.asyncio
async def test_select_next_agent_skips_client_init_without_coordinator(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTIC_COORDINATOR_MODEL", raising=False)

    def _boom():
        raise AssertionError("get_openai_client should not be called when coordinator model is disabled")

    monkeypatch.setattr(agentic, "get_openai_client", _boom)
    selected = await agentic._select_next_agent({"messages": [], "trace": []}, ["job_requirement"], log_id=None)
    assert selected == "job_requirement"


@pytest.mark.asyncio
async def test_initial_agents_run_in_parallel_with_deterministic_trace_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTIC_COORDINATOR_MODEL", "")

    job_req_started = asyncio.Event()
    resume_started = asyncio.Event()

    async def _fake_post_json(url: str, payload):
        if url.endswith(":8001/run"):
            job_req_started.set()
            await asyncio.wait_for(resume_started.wait(), timeout=0.25)
            return {
                "structured_job_requirements": {
                    "mandatory_skills": ["python"],
                    "preferred_skills": [],
                    "nice_to_have": [],
                    "experience_level": "mid",
                },
                "review": _review("Job Requirement"),
                "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "xhigh", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
            }
        if url.endswith(":8002/run"):
            resume_started.set()
            await asyncio.wait_for(job_req_started.wait(), timeout=0.25)
            return {
                "candidate_profile": {
                    "candidate_id": payload.get("candidate_id", "cand_001"),
                    "skills": ["python"],
                    "experience_summary": "Backend engineer",
                    "proficiency_levels": {"python": "senior"},
                },
                "review": _review("Resume Analysis"),
                "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "xhigh", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
            }
        if url.endswith(":8003/run"):
            return {
                "matching_score": {
                    "score": 90.0,
                    "merit_score": 90.0,
                    "reasoning": "Strong fit",
                    "evidence": ["Python"],
                    "matched_skills": {"python": "mandatory"},
                    "matched_evidence": ["python: primary"],
                    "score_components": {"merit_score": 90.0, "confidence_score": 0.9},
                },
                "review": _review("Matching"),
                "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "xhigh", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
            }
        if url.endswith(":8004/run"):
            return {
                "fairness_audit": {
                    "is_fair": True,
                    "flags": [],
                    "bias_detected": False,
                    "recommendation": "ACCEPT",
                    "fairness_risk": "LOW",
                    "fairness_penalty_points": 0,
                    "needs_review": False,
                },
                "review": _review("Fairness"),
                "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "xhigh", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
            }
        if url.endswith(":8005/run"):
            return {
                "explanation": {"summary": "Clear fit", "detailed_explanation": "Clear fit", "key_points": [], "evidence_citations": []},
                "review": _review("Explanation"),
                "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "xhigh", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
            }
        if url.endswith(":8006/run"):
            return {
                "escalation_decision": {
                    "action": "ACCEPT",
                    "confidence": 0.9,
                    "reason": "Strong fit confirmed by evidence.",
                    "reason_code": "SPEC_POLICY_ACCEPT",
                    "decision_path": ["gpt_arbitration", "spec_auto_accept"],
                },
                "review": _review("Escalation"),
                "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "none", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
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
        log_id=None,
    )
    trace = result["screening_result"]["reasoning_trace"]["agentic_trace"]
    assert [step["agent_id"] for step in trace[:2]] == ["job_requirement", "resume_analysis"]
    assert result["screening_result"]["reasoning_trace"]["analysis_engine"] == "gpt-5.4"
    envelopes = result["screening_result"]["reasoning_trace"]["agent_output_envelopes"]
    assert envelopes["matching"]["workflow_id"] == "trace-parallel"
    assert envelopes["matching"]["persona_version"] == "matching_v1"
    assert result["screening_result"]["reasoning_trace"]["matching_review"]["agent_output_envelope"]["stage_name"] == "matching"


def test_update_data_tracks_resume_analysis_as_degraded_when_openai_fails() -> None:
    data: dict[str, object] = {}

    normalized = agentic._update_data(
        "resume_analysis",
        {
            "candidate_profile": {
                "candidate_id": "cand-fallback",
                "skills": ["python"],
                "experience_summary": "Recovered from deterministic parsing.",
                "experience_years": 3.0,
                "education_level": "bachelor",
                "school": "",
                "proficiency_levels": {"python": "intermediate"},
            },
            "review": _review("Resume Analysis") | {"status": "degraded"},
            "analysis_runtime": {
                "model": "gpt-5.4-2026-03-05",
                "reasoning_effort": "none",
                "provider": "openai",
                "latency_ms": 10,
                "status": "degraded",
                "error_code": "MODEL_RUNTIME_MISCONFIG",
                "output_source": "degraded_payload",
                "fallback_used": False,
                "provider_status": "failed",
                "error_detail": "Model response was incomplete because max_output_tokens was exhausted",
                "response_status": "incomplete",
                "incomplete_reason": "max_output_tokens",
            },
        },
        data,
    )

    assert normalized["analysis_runtime"]["status"] == "degraded"
    assert data["analysis_runtime"]["resume_analysis"]["fallback_used"] is False
    assert "max_output_tokens" in data["analysis_runtime"]["resume_analysis"]["error_detail"]
    assert data["analysis_degraded"] == [
        {
            "agent": "resume_analysis",
            "error_code": "MODEL_RUNTIME_MISCONFIG",
        }
    ]
    assert data.get("analysis_fallbacks") in (None, [])
    assert "Degraded stages=1" in agentic._agentic_summary(data)


def test_update_data_forces_provider_failures_out_of_success_shaped_fallbacks() -> None:
    data: dict[str, object] = {}

    normalized = agentic._update_data(
        "resume_analysis",
        {
            "candidate_profile": {
                "candidate_id": "cand-provider-failure",
                "skills": ["python"],
                "experience_summary": "Recovered profile.",
                "experience_years": 3.0,
                "education_level": "bachelor",
                "school": "",
                "proficiency_levels": {"python": "intermediate"},
            },
            "review": _review("Resume Analysis"),
            "analysis_runtime": {
                "model": "gpt-5.4-2026-03-05",
                "reasoning_effort": "none",
                "provider": "openai",
                "latency_ms": 10,
                "status": "ok",
                "error_code": "MODEL_UNAVAILABLE",
                "fallback_used": True,
                "provider_status": "failed",
                "error_detail": "Provider request failed before a reliable response was produced",
            },
        },
        data,
    )

    assert normalized["analysis_runtime"]["status"] == "degraded"
    assert normalized["agent_output_envelope"]["canonical_status"] == "degraded"
    assert data["analysis_degraded"] == [
        {
            "agent": "resume_analysis",
            "error_code": "MODEL_UNAVAILABLE",
        }
    ]
    assert data.get("analysis_fallbacks") in (None, [])
