"""Regression guards for worker and agentic latency behavior."""
from __future__ import annotations

import asyncio
import time

import pytest

from services.orchestrator import agentic
from services.orchestrator import tasks
from services.orchestrator.recommendation_trust import (
    RECOMMENDATION_STATUS_TRUSTED,
    RecommendationVerification,
)


def _fake_agent_output(url: str, payload: dict[str, object]) -> dict[str, object]:
    runtime = {
        "model": "gpt-5.4-2026-03-05",
        "reasoning_effort": "xhigh",
        "provider": "openai",
        "latency_ms": 10,
        "status": "ok",
        "error_code": "",
    }
    if url.endswith(":8001/run"):
        return {
            "structured_job_requirements": {
                "mandatory_skills": ["python"],
                "preferred_skills": [],
                "nice_to_have": [],
                "experience_level": "mid",
            },
            "review": {"persona_role": "Job Requirement", "summary": "jr", "detailed_remarks": "jr", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
        }
    if url.endswith(":8002/run"):
        return {
            "candidate_profile": {
                "candidate_id": payload.get("candidate_id", "cand_perf"),
                "skills": ["python"],
                "experience_summary": "Backend engineer",
                "proficiency_levels": {"python": "senior"},
            },
            "review": {"persona_role": "Resume Analysis", "summary": "rr", "detailed_remarks": "rr", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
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
                "score_components": {
                    "skills_mandatory": {"score": 45.0, "weight": 45.0},
                    "skills_preferred": {"score": 15.0, "weight": 20.0},
                    "experience": {"score": 20.0, "weight": 20.0},
                    "education": {"score": 10.0, "weight": 15.0},
                },
            },
            "review": {"persona_role": "Matching", "summary": "mr", "detailed_remarks": "mr", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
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
            "review": {"persona_role": "Fairness", "summary": "fr", "detailed_remarks": "fr", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
        }
    if url.endswith(":8005/run"):
        return {
            "explanation": {"summary": "Clear fit", "detailed_explanation": "Clear fit", "key_points": [], "evidence_citations": []},
            "review": {"persona_role": "Explanation", "summary": "er", "detailed_remarks": "er", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
        }
    if url.endswith(":8006/run"):
        return {
            "escalation_decision": {
                "action": "ACCEPT",
                "confidence": 0.95,
                "reason": "No fairness concerns",
                "reason_code": "SPEC_POLICY_ACCEPT",
                "decision_path": ["gpt_arbitration", "spec_auto_accept"],
            },
            "review": {"summary": "Accepted.", "detailed_remarks": "Policy gates passed.", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.95, "status": "ok"},
            "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "none", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
        }
    raise AssertionError(f"Unexpected URL: {url}")


async def _measure_pipeline_duration(runs: int, per_call_delay_secs: float) -> float:
    durations: list[float] = []

    async def _fake_post_json(url: str, payload: dict[str, object]) -> dict[str, object]:
        await asyncio.sleep(per_call_delay_secs)
        return _fake_agent_output(url, payload)

    for idx in range(runs):
        started = time.perf_counter()
        await agentic.run_agentic_pipeline(
            job={
                "id": 1,
                "title": "Backend Engineer",
                "description": "Need python",
                "mandatory_skills": ["python"],
                "preferred_skills": [],
            },
            candidate={"candidate_id": "cand_perf", "extracted_text": "Python backend engineer"},
            trace_id=f"trace-perf-{idx}",
            job_id="1",
            post_json=_fake_post_json,
            log_id=None,
        )
        durations.append(time.perf_counter() - started)
    return sum(durations) / max(len(durations), 1)


@pytest.mark.asyncio
async def test_terminal_parallelism_reduces_pipeline_latency(monkeypatch):
    """Verify initial parallelism of job_requirement + resume_analysis reduces pipeline latency."""
    monkeypatch.setenv("AGENTIC_COORDINATOR_MODEL", "")

    initial_delay = 0.05
    other_delay = 0.005
    runs = 6

    async def _fake_post_json(url: str, payload: dict[str, object]) -> dict[str, object]:
        if url.endswith(":8001/run") or url.endswith(":8002/run"):
            await asyncio.sleep(initial_delay)
        else:
            await asyncio.sleep(other_delay)
        return _fake_agent_output(url, payload)

    durations: list[float] = []
    for idx in range(runs):
        started = time.perf_counter()
        await agentic.run_agentic_pipeline(
            job={
                "id": 1,
                "title": "Backend Engineer",
                "description": "Need python",
                "mandatory_skills": ["python"],
                "preferred_skills": [],
            },
            candidate={"candidate_id": "cand_perf", "extracted_text": "Python backend engineer"},
            trace_id=f"trace-perf-{idx}",
            job_id="1",
            post_json=_fake_post_json,
            log_id=None,
        )
        durations.append(time.perf_counter() - started)

    avg = sum(durations) / len(durations)
    # Sequential baseline: 2 * initial_delay + 4 * other_delay.
    # With initial parallelism: max(initial_delay, initial_delay) + 4 * other_delay.
    sequential_baseline = 2 * initial_delay + 4 * other_delay
    assert avg < sequential_baseline * 0.85


def test_stage_updates_are_not_on_worker_critical_path(monkeypatch):
    stage_delay = 0.03
    stages = ["job_requirement", "resume_analysis", "matching", "fairness", "explanation", "escalation"]
    stage_updates_seen: list[str] = []

    async def _fake_pipeline(**kwargs):
        stage_callback = kwargs.get("stage_callback")
        for stage in stages:
            if stage_callback:
                stage_callback(stage)
            await asyncio.sleep(stage_delay)
        return {
            "screening_result": {
                "action": "ACCEPT",
                "score": 0.8,
                "explanation": "Strong fit.",
                "reasoning_trace": {},
                "should_escalate": False,
            },
            "trace": {"agentic_trace": []},
        }

    async def _trusted_verification(**kwargs):
        job = kwargs["job"]
        candidate = kwargs["candidate"]
        return RecommendationVerification(
            trusted=True,
            verification_status=RECOMMENDATION_STATUS_TRUSTED,
            errors=[],
            package={
                "package_id": "pkg-worker-perf",
                "job_id": int(job["id"]),
                "candidate_id": str(candidate["candidate_id"]),
                "stage": "APPLICATION",
                "decision": "ACCEPT",
                "score_components": {"match_score": 0.8},
                "evidence_ledger": [
                    {
                        "claim_id": "claim-1",
                        "claim_text": "Worker perf test claim",
                        "claim_type": "SYSTEM",
                        "confidence": 1.0,
                        "citations": ["test"],
                        "supporting_notes": "",
                        "counter_evidence": [],
                    }
                ],
                "unknowns": [
                    {
                        "unknown_id": "none",
                        "description": "none",
                        "resolution_action": "none",
                        "decision_impact": "none",
                    }
                ],
                "counterfactuals": {
                    "requirement_removal": "none",
                    "learnability_assumption": "none",
                    "role_emphasis_shift": "none",
                },
                "fairness_flags": [],
                "override_hints": [],
                "decision_summary": {
                    "paragraph": "Decision ACCEPT is supported by claim-1, with unknown none noted.",
                    "claim_refs": ["claim-1"],
                    "unknown_refs": ["none"],
                    "fairness_refs": [],
                    "policy_ref": "verifier-audit",
                    "summary_source": "derived_model",
                    "generated_at": "2026-02-23T00:00:00+00:00",
                },
                "created_at": "2026-02-23T00:00:00+00:00",
            },
            package_id="pkg-worker-perf",
            sse_version="2.0.0",
        )

    def _slow_stage_update(_screening_id: int, stage: str) -> None:
        time.sleep(stage_delay)
        stage_updates_seen.append(stage)

    monkeypatch.setattr(tasks, "run_orchestration_pipeline", _fake_pipeline)
    monkeypatch.setattr(tasks, "update_screening_job_stage", _slow_stage_update)
    monkeypatch.setattr(tasks, "log_audit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _trusted_verification)

    started = time.perf_counter()
    result = asyncio.run(
        tasks._run_pipeline(
            screening_id=1,
            job={"id": 1, "title": "Backend Engineer", "description": "Need python"},
            candidate={"candidate_id": "cand_perf", "extracted_text": "Python backend engineer"},
            trace_id="trace-worker-perf",
            log_id=None,
        )
    )
    elapsed = time.perf_counter() - started

    assert result["screening_result"]["action"] == "ACCEPT"
    assert sorted(stage_updates_seen) == sorted(stages)

    blocking_baseline = len(stages) * stage_delay * 2
    assert elapsed < blocking_baseline * 0.9
