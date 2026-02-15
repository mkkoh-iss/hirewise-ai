"""Tests for LangGraph orchestration behavior."""
from __future__ import annotations

import asyncio
from typing import Any, Dict

import pytest

from services.orchestrator import agentic
from services.orchestrator.langgraph_engine import run_langgraph_pipeline


async def _fake_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if url.endswith(":8001/run"):
        return {
            "structured_job_requirements": {
                "mandatory_skills": ["python"],
                "preferred_skills": ["docker"],
                "nice_to_have": [],
                "experience_level": "senior",
            }
        }
    if url.endswith(":8007/run"):
        return {
            "localization_result": {
                "candidate_id": payload.get("candidate_id", "cand_001"),
                "detected_language": "en",
                "confidence": 0.99,
                "normalized_text": payload.get("content", ""),
                "translation_applied": False,
                "translation_provider": "none",
                "notes": [],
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
    if url.endswith(":8008/run"):
        return {
            "skill_normalization": {
                "normalized_candidate_profile": payload.get("candidate_profile", {}),
                "normalized_job_requirements": payload.get("structured_job_requirements", {}),
                "alias_mappings": {},
                "unknown_skills": [],
                "taxonomy_version": "v1",
            }
        }
    if url.endswith(":8003/run"):
        return {
            "matching_score": {
                "score": 88.0,
                "reasoning": "strong fit",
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
        return {
            "explanation": {
                "summary": "Clear fit",
                "key_points": [],
                "evidence_citations": [],
            }
        }
    if url.endswith(":8006/run"):
        return {
            "escalation_decision": {
                "action": "ACCEPT",
                "confidence": 0.95,
                "reason": "No fairness concerns",
            }
        }
    raise AssertionError(f"Unexpected URL: {url}")


@pytest.mark.asyncio
async def test_langgraph_pipeline_happy_path(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_DB_PATH", str(tmp_path / "checkpoints.db"))
    monkeypatch.setenv("LANGGRAPH_DURABILITY_MODE", "async")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("AGENTIC_COORDINATOR_MODEL", "")
    monkeypatch.setenv("AGENTIC_ENABLE_TERMINAL_PARALLELISM", "true")
    monkeypatch.setenv("ENABLE_LOCALIZATION", "true")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "true")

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
    assert trace["trace_id"] == "trace-happy"
    assert len(trace["agentic_trace"]) == len(agentic.build_agent_order())
    assert trace["orchestration"]["engine"] == "langgraph"
    assert trace["orchestration"]["thread_id"] == "screening:11"
    assert trace["orchestration"]["resumed_from_checkpoint"] is False


@pytest.mark.asyncio
async def test_langgraph_terminal_parallel_trace_order(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_DB_PATH", str(tmp_path / "parallel.db"))
    monkeypatch.setenv("LANGGRAPH_DURABILITY_MODE", "async")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("AGENTIC_COORDINATOR_MODEL", "")
    monkeypatch.setenv("AGENTIC_ENABLE_TERMINAL_PARALLELISM", "true")
    monkeypatch.setenv("ENABLE_LOCALIZATION", "false")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "false")

    explanation_started = asyncio.Event()
    escalation_started = asyncio.Event()

    async def _parallel_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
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
    assert [step["agent_id"] for step in trace[-2:]] == ["explanation", "escalation"]


@pytest.mark.asyncio
async def test_langgraph_resumes_from_checkpoint_after_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_DB_PATH", str(tmp_path / "resume.db"))
    monkeypatch.setenv("LANGGRAPH_DURABILITY_MODE", "sync")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("AGENTIC_COORDINATOR_MODEL", "")
    monkeypatch.setenv("AGENTIC_ENABLE_TERMINAL_PARALLELISM", "true")
    monkeypatch.setenv("ENABLE_LOCALIZATION", "false")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "false")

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
                }
            }
        if url.endswith(":8002/run"):
            return {
                "candidate_profile": {
                    "candidate_id": payload.get("candidate_id", "cand_resume"),
                    "skills": ["python"],
                    "experience_summary": "Backend engineer",
                    "proficiency_levels": {"python": "senior"},
                }
            }
        if url.endswith(":8003/run"):
            state["matching_calls"] += 1
            return {
                "matching_score": {
                    "score": 90.0,
                    "reasoning": "Strong fit",
                    "evidence": ["Python"],
                    "matched_skills": {"python": "mandatory"},
                }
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
            return {"explanation": {"summary": "Clear fit", "key_points": [], "evidence_citations": []}}
        if url.endswith(":8006/run"):
            return {
                "escalation_decision": {
                    "action": "ACCEPT",
                    "confidence": 0.95,
                    "reason": "No fairness concerns",
                }
            }
        raise AssertionError(f"Unexpected URL: {url}")

    with pytest.raises(RuntimeError):
        await run_langgraph_pipeline(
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

    assert recovered["screening_result"]["action"] == "ACCEPT"
    assert recovered["orchestration"]["resumed_from_checkpoint"] is True
    assert state["matching_calls"] == 1
