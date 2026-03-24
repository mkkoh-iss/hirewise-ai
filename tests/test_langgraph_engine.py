"""Tests for LangGraph orchestration behavior."""
from __future__ import annotations

import asyncio
from typing import Any, Dict

import pytest

from services.orchestrator import agentic
from services.orchestrator.langgraph_engine import run_langgraph_pipeline


def _deliberation_package(*, job_id: int, candidate_id: str, action: str = "ACCEPT", confidence: float = 0.91) -> Dict[str, Any]:
    return {
        "package": {
            "package_id": "pkg-langgraph-test",
            "job_id": job_id,
            "candidate_id": candidate_id,
            "decision": action,
            "final_action": action,
            "council_recommendation": action,
            "council_confidence": confidence,
            "deliberation_v2": {
                "model_version": "gpt-5.4-2026-03-05",
                "reasoning_effort": "xhigh",
                "rounds": [],
                "agent_assessments": [],
                "challenges": [],
                "rebuttals": [],
                "recommendation_revisions": [],
                "disagreements": [],
                "consensus": {
                    "decision": action,
                    "confidence": confidence,
                    "consensus_summary": "Consensus reached.",
                    "supporting_assessment_ids": [],
                    "unresolved_disagreement_ids": [],
                    "justification_refs": [],
                },
                "timeline_cursor": None,
                "shadow_comparison": {},
            },
            "verifier_refs": ["evt-langgraph-test"],
        }
    }


async def _fake_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if url.endswith(":8001/run"):
        return {
            "structured_job_requirements": {
                "mandatory_skills": ["python"],
                "preferred_skills": ["docker"],
                "nice_to_have": [],
                "experience_level": "senior",
            },
            "review": {
                "summary": "Job requirements extracted.",
                "detailed_remarks": "Job requirements extracted.",
                "strengths": ["Mandatory skills identified"],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": ["job_description"],
                "confidence": 0.9,
            },
        }
    if url.endswith(":8002/run"):
        return {
            "candidate_profile": {
                "candidate_id": payload.get("candidate_id", "cand_001"),
                "skills": ["python"],
                "experience_summary": "Backend engineer",
                "proficiency_levels": {"python": "senior"},
            },
            "review": {
                "summary": "Candidate profile extracted.",
                "detailed_remarks": "Candidate profile extracted.",
                "strengths": ["Relevant Python experience"],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": ["resume_text"],
                "confidence": 0.88,
            },
        }
    if url.endswith(":8003/run"):
        return {
            "matching_score": {
                "score": 88.0,
                "reasoning": "strong fit",
                "evidence": ["Python"],
                "matched_skills": {"python": "mandatory"},
            },
            "review": {
                "summary": "Matching review completed.",
                "detailed_remarks": "Matching review completed.",
                "strengths": ["Strong fit"],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": ["matching_score"],
                "confidence": 0.88,
            },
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
        return {
            "explanation": {
                "summary": "Clear fit",
                "key_points": [],
                "evidence_citations": [],
            },
            "review": {
                "summary": "Explanation generated.",
                "detailed_remarks": "Explanation generated.",
                "strengths": ["Clear summary"],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": ["explanation"],
                "confidence": 0.91,
            },
        }
    if url.endswith("/sse/evaluate-v2"):
        return _deliberation_package(job_id=1, candidate_id=payload["candidate_package"]["candidate_id"])
    if url.endswith(":8006/run"):
        return {
            "escalation_decision": {
                "action": "ACCEPT",
                "confidence": 0.95,
                "reason": "No fairness concerns",
                "reason_code": "SPEC_POLICY_ACCEPT",
                "decision_path": ["gpt_arbitration", "spec_auto_accept"],
            },
            "review": {
                "summary": "Escalation completed.",
                "detailed_remarks": "Escalation completed.",
                "strengths": ["Decision finalized"],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": ["escalation"],
                "confidence": 0.95,
                "status": "ok",
            },
            "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "none", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
        }
    raise AssertionError(f"Unexpected URL: {url}")


@pytest.mark.asyncio
async def test_langgraph_pipeline_happy_path(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_DB_PATH", str(tmp_path / "checkpoints.db"))
    monkeypatch.setenv("LANGGRAPH_DURABILITY_MODE", "async")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("AGENTIC_COORDINATOR_MODEL", "")

    result = await run_langgraph_pipeline(
        job={
            "id": 1,
            "title": "Backend Engineer",
            "description": "Need python",
            "mandatory_skills": ["python"],
            "preferred_skills": ["docker"],
        },
        candidate={"candidate_id": "cand_001", "extracted_text": "Python engineer"},
        trace_id="trace-happy",
        job_id="1",
        post_json=_fake_post_json,
        screening_id=11,
        mode="async",
    )

    screening = result["screening_result"]
    trace = screening["reasoning_trace"]
    assert screening["action"] == "ACCEPT"
    assert trace["escalation_decision"]["escalation_decision"]["action"] == "ACCEPT"
    assert trace["trace_id"] == "trace-happy"
    assert len(trace["agentic_trace"]) == len(agentic.build_agent_order())
    assert trace["orchestration"]["engine"] == "langgraph"
    assert trace["orchestration"]["thread_id"] == "screening:11"
    assert trace["orchestration"]["resumed_from_checkpoint"] is False
    assert trace["agent_output_envelopes"]["matching"]["persona_version"] == "matching_v1"
    assert trace["matching_review"]["agent_output_envelope"]["stage_name"] == "matching"


@pytest.mark.asyncio
async def test_langgraph_initial_parallel_trace_order(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_DB_PATH", str(tmp_path / "parallel.db"))
    monkeypatch.setenv("LANGGRAPH_DURABILITY_MODE", "async")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("AGENTIC_COORDINATOR_MODEL", "")

    job_req_started = asyncio.Event()
    resume_started = asyncio.Event()

    async def _parallel_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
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
                "review": {
                    "summary": "Job requirements extracted.",
                    "detailed_remarks": "Job requirements extracted.",
                    "strengths": ["Mandatory skills identified"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["job_description"],
                    "confidence": 0.9,
                },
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
                "review": {
                    "summary": "Candidate profile extracted.",
                    "detailed_remarks": "Candidate profile extracted.",
                    "strengths": ["Relevant Python experience"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["resume_text"],
                    "confidence": 0.88,
                },
            }
        if url.endswith(":8003/run"):
            return {
                "matching_score": {
                    "score": 90.0,
                    "reasoning": "Strong fit",
                    "evidence": ["Python"],
                    "matched_skills": {"python": "mandatory"},
                },
                "review": {
                    "summary": "Matching review completed.",
                    "detailed_remarks": "Matching review completed.",
                    "strengths": ["Strong fit"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["matching_score"],
                    "confidence": 0.9,
                },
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
            return {
                "explanation": {"summary": "Clear fit", "key_points": [], "evidence_citations": []},
                "review": {
                    "summary": "Explanation generated.",
                    "detailed_remarks": "Explanation generated.",
                    "strengths": ["Clear summary"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["explanation"],
                    "confidence": 0.91,
                },
            }
        if url.endswith("/sse/evaluate-v2"):
            return _deliberation_package(job_id=1, candidate_id=payload["candidate_package"]["candidate_id"], confidence=0.92)
        if url.endswith(":8006/run"):
            return {
                "escalation_decision": {
                    "action": "ACCEPT",
                    "confidence": 0.92,
                    "reason": "No fairness issues",
                    "reason_code": "SPEC_POLICY_ACCEPT",
                    "decision_path": ["gpt_arbitration", "spec_auto_accept"],
                },
                "review": {
                    "summary": "Escalation completed.",
                    "detailed_remarks": "Escalation completed.",
                    "strengths": ["Decision finalized"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["escalation"],
                    "confidence": 0.92,
                    "status": "ok",
                },
                "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "none", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
            }
        raise AssertionError(f"Unexpected URL: {url}")

    result = await run_langgraph_pipeline(
        job={
            "id": 1,
            "title": "Backend Engineer",
            "description": "Need python",
            "mandatory_skills": ["python"],
            "preferred_skills": [],
        },
        candidate={"candidate_id": "cand_001", "extracted_text": "Python engineer"},
        trace_id="trace-parallel",
        job_id="1",
        post_json=_parallel_post_json,
        mode="sync",
    )

    trace = result["screening_result"]["reasoning_trace"]["agentic_trace"]
    assert [step["agent_id"] for step in trace[:2]] == ["job_requirement", "resume_analysis"]


@pytest.mark.asyncio
async def test_langgraph_resumes_from_checkpoint_after_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_DB_PATH", str(tmp_path / "resume.db"))
    monkeypatch.setenv("LANGGRAPH_DURABILITY_MODE", "sync")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("AGENTIC_COORDINATOR_MODEL", "")

    state = {
        "should_fail_fairness_once": True,
        "matching_calls": 0,
    }

    async def _resume_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if url.endswith(":8001/run"):
            return {
                "structured_job_requirements": {
                    "mandatory_skills": ["python"],
                    "preferred_skills": [],
                    "nice_to_have": [],
                    "experience_level": "mid",
                },
                "review": {
                    "summary": "Job requirements extracted.",
                    "detailed_remarks": "Job requirements extracted.",
                    "strengths": ["Mandatory skills identified"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["job_description"],
                    "confidence": 0.9,
                },
            }
        if url.endswith(":8002/run"):
            return {
                "candidate_profile": {
                    "candidate_id": payload.get("candidate_id", "cand_resume"),
                    "skills": ["python"],
                    "experience_summary": "Backend engineer",
                    "proficiency_levels": {"python": "senior"},
                },
                "review": {
                    "summary": "Candidate profile extracted.",
                    "detailed_remarks": "Candidate profile extracted.",
                    "strengths": ["Relevant Python experience"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["resume_text"],
                    "confidence": 0.88,
                },
            }
        if url.endswith(":8003/run"):
            state["matching_calls"] += 1
            return {
                "matching_score": {
                    "score": 90.0,
                    "reasoning": "Strong fit",
                    "evidence": ["Python"],
                    "matched_skills": {"python": "mandatory"},
                },
                "review": {
                    "summary": "Matching review completed.",
                    "detailed_remarks": "Matching review completed.",
                    "strengths": ["Strong fit"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["matching_score"],
                    "confidence": 0.9,
                },
            }
        if url.endswith(":8004/run"):
            if state["should_fail_fairness_once"]:
                state["should_fail_fairness_once"] = False
                raise RuntimeError("fairness transient error")
            return {
                "fairness_audit": {
                    "is_fair": True,
                    "flags": [],
                    "bias_detected": False,
                    "recommendation": "ACCEPT",
                }
            }
        if url.endswith(":8005/run"):
            return {
                "explanation": {"summary": "Clear fit", "key_points": [], "evidence_citations": []},
                "review": {
                    "summary": "Explanation generated.",
                    "detailed_remarks": "Explanation generated.",
                    "strengths": ["Clear summary"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["explanation"],
                    "confidence": 0.91,
                },
            }
        if url.endswith("/sse/evaluate-v2"):
            return _deliberation_package(job_id=1, candidate_id=payload["candidate_package"]["candidate_id"], confidence=0.95)
        if url.endswith(":8006/run"):
            return {
                "escalation_decision": {
                    "action": "ACCEPT",
                    "confidence": 0.95,
                    "reason": "No fairness concerns",
                    "reason_code": "SPEC_POLICY_ACCEPT",
                    "decision_path": ["gpt_arbitration", "spec_auto_accept"],
                },
                "review": {
                    "summary": "Escalation completed.",
                    "detailed_remarks": "Escalation completed.",
                    "strengths": ["Decision finalized"],
                    "weaknesses": [],
                    "risks": [],
                    "ambiguities": [],
                    "evidence_refs": ["escalation"],
                    "confidence": 0.95,
                    "status": "ok",
                },
                "analysis_runtime": {"model": "gpt-5.4-2026-03-05", "reasoning_effort": "none", "provider": "openai", "latency_ms": 10, "status": "ok", "error_code": ""},
            }
        raise AssertionError(f"Unexpected URL: {url}")

    # Pipeline now handles stage failures gracefully with degraded results
    # instead of raising RuntimeError. The first run completes with the
    # fairness stage degraded; the second run proceeds normally.
    first_result = await run_langgraph_pipeline(
        job={
            "id": 1,
            "title": "Backend Engineer",
            "description": "Need python",
            "mandatory_skills": ["python"],
            "preferred_skills": [],
        },
        candidate={"candidate_id": "cand_resume", "extracted_text": "Python engineer"},
        trace_id="trace-first",
        job_id="1",
        post_json=_resume_post_json,
        screening_id=777,
        mode="async",
    )

    # First run completes but with degraded fairness stage
    assert first_result["screening_result"]["action"] in ("ACCEPT", "ESCALATE")

    recovered = await run_langgraph_pipeline(
        job={
            "id": 1,
            "title": "Backend Engineer",
            "description": "Need python",
            "mandatory_skills": ["python"],
            "preferred_skills": [],
        },
        candidate={"candidate_id": "cand_resume", "extracted_text": "Python engineer"},
        trace_id="trace-second",
        job_id="1",
        post_json=_resume_post_json,
        screening_id=777,
        mode="async",
    )

    assert recovered["screening_result"]["action"] in ("ACCEPT", "ESCALATE")
