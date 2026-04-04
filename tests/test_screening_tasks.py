"""Tests for screening job execution with unsigned verifier flow."""
from __future__ import annotations

from typing import Any, Dict

import pytest

from services.orchestrator import db as orchestrator_db
import services.orchestrator.tasks as tasks
from services.orchestrator.recommendation_trust import (
    RECOMMENDATION_STATUS_TRUSTED,
    RECOMMENDATION_STATUS_UNTRUSTED,
    RecommendationVerification,
)


def _review(role: str) -> dict[str, Any]:
    return {
        "persona_role": role,
        "domain_lens": f"{role} lens",
        "summary": f"{role} summary",
        "detailed_remarks": f"{role} remarks",
        "strengths": [],
        "weaknesses": [],
        "risks": [],
        "tradeoffs": [],
        "ambiguities": [],
        "evidence_refs": [],
        "confidence": 0.8,
        "recommendation": "ACCEPT",
        "rationale": f"{role} rationale",
        "unresolved_concerns": [],
        "status": "ok",
    }


@pytest.mark.asyncio
async def _dummy_post_json(url: str, payload: Dict[str, Any], **_kwargs: Any) -> Dict[str, Any]:
    runtime = {
        "model": "gpt-5.4-2026-03-05",
        "model_version": "gpt-5.4-2026-03-05",
        "reasoning_effort": "none",
        "provider": "openai",
        "latency_ms": 10,
        "status": "ok",
        "error_code": "",
        "started_at": "2026-03-01T00:00:00+00:00",
        "completed_at": "2026-03-01T00:00:01+00:00",
    }
    if url.endswith(":8001/run"):
        return {
            "structured_job_requirements": {"mandatory_skills": [], "preferred_skills": [], "nice_to_have": [], "experience_level": "mid"},
            "review": _review("Job Requirement"),
            "analysis_runtime": runtime,
        }
    if url.endswith(":8002/run"):
        return {
            "candidate_profile": {"candidate_id": payload.get("candidate_id", "c1"), "skills": ["python"], "experience_summary": "Builder", "proficiency_levels": {"python": "senior"}},
            "review": _review("Resume Analysis"),
            "analysis_runtime": runtime,
        }
    if url.endswith(":8003/run"):
        return {
            "matching_score": {
                "score": 80.0,
                "merit_score": 80.0,
                "reasoning": "Candidate aligns with required skills.",
                "evidence": ["Required skills present in candidate profile."],
                "matched_skills": {},
                "matched_evidence": [],
                "score_components": {"merit_score": 80.0, "confidence_score": 0.8},
            },
            "review": _review("Matching"),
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
            "review": _review("Fairness"),
            "analysis_runtime": runtime,
        }
    if url.endswith(":8005/run"):
        return {
            "explanation": {"summary": "ok", "detailed_explanation": "ok", "key_points": [], "evidence_citations": []},
            "review": _review("Explanation"),
            "analysis_runtime": runtime,
        }
    if url.endswith(":8006/run"):
        return {
            "escalation_decision": {"action": "ACCEPT", "confidence": 0.91, "reason": "Strong fit.", "reason_code": "READY", "decision_path": ["council_accept"]},
            "review": _review("Escalation"),
            "analysis_runtime": runtime,
        }
    return {}


def _verified_package(job_id: int, candidate_id: str, *, action: str = "ACCEPT", confidence: float = 0.83) -> dict[str, Any]:
    deliberation_v3 = {
        "model_version": "gpt-5.4-2026-03-05",
        "reasoning_effort": "xhigh",
        "rounds": [
            {"round_index": 1, "phase": "initial_analysis", "started_at": "2026-03-01T00:00:00+00:00", "ended_at": "2026-03-01T00:00:01+00:00", "status": "COMPLETED"},
            {"round_index": 2, "phase": "challenge_round_1", "started_at": "2026-03-01T00:00:01+00:00", "ended_at": "2026-03-01T00:00:02+00:00", "status": "COMPLETED"},
            {"round_index": 3, "phase": "rebuttal_and_revision", "started_at": "2026-03-01T00:00:02+00:00", "ended_at": "2026-03-01T00:00:03+00:00", "status": "COMPLETED"},
            {"round_index": 4, "phase": "conflict_resolution", "started_at": "2026-03-01T00:00:03+00:00", "ended_at": "2026-03-01T00:00:04+00:00", "status": "COMPLETED"},
            {"round_index": 5, "phase": "consensus", "started_at": "2026-03-01T00:00:04+00:00", "ended_at": "2026-03-01T00:00:05+00:00", "status": "COMPLETED"},
        ],
        "council_assessments": [
            {"assessment_id": "a1", "agent": "job_requirement", "role": "Job Requirement", "phase": "initial_analysis", "domain_lens": "requirements", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-1"], "recommendation": action, "score_snapshot": 80.0, "confidence_snapshot": confidence, "remarks_summary": "Requirements review.", "rationale": "Requirements support the package.", "unresolved_concerns": []},
            {"assessment_id": "a2", "agent": "resume_analysis", "role": "Resume Analysis", "phase": "initial_analysis", "domain_lens": "resume", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-2"], "recommendation": action, "score_snapshot": 80.0, "confidence_snapshot": confidence, "remarks_summary": "Resume review.", "rationale": "Resume supports the package.", "unresolved_concerns": []},
            {"assessment_id": "a3", "agent": "matching", "role": "Matching", "phase": "initial_analysis", "domain_lens": "matching", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-3"], "recommendation": action, "score_snapshot": 80.0, "confidence_snapshot": confidence, "remarks_summary": "Matching review.", "rationale": "Matching supports the package.", "unresolved_concerns": []},
            {"assessment_id": "a4", "agent": "fairness", "role": "Fairness", "phase": "initial_analysis", "domain_lens": "fairness", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-4"], "recommendation": action, "score_snapshot": 80.0, "confidence_snapshot": confidence, "remarks_summary": "Fairness review.", "rationale": "Fairness supports the package.", "unresolved_concerns": []},
            {"assessment_id": "a5", "agent": "explanation", "role": "Explanation", "phase": "initial_analysis", "domain_lens": "explanation", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-5"], "recommendation": action, "score_snapshot": 80.0, "confidence_snapshot": confidence, "remarks_summary": "Explanation review.", "rationale": "Explanation supports the package.", "unresolved_concerns": []},
            {"assessment_id": "a6", "agent": "escalation", "role": "Escalation", "phase": "initial_analysis", "domain_lens": "routing", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-6"], "recommendation": action, "score_snapshot": 80.0, "confidence_snapshot": confidence, "remarks_summary": "Escalation review.", "rationale": "Routing supports the package.", "unresolved_concerns": []},
        ],
        "challenges": [],
        "rebuttals": [],
        "recommendation_revisions": [],
        "conflicts": [],
        "consensus": {"decision": action, "confidence": confidence, "consensus_summary": "Consensus reached.", "agreement_points": [], "supporting_assessment_ids": ["a1", "a2", "a3", "a4", "a5", "a6"], "unresolved_conflict_ids": [], "justification_refs": [], "accept_justification": None, "reject_justification": None, "escalate_justification": None, "persistent_tensions": [], "next_step": "Proceed."},
        "timeline_cursor": None,
        "shadow_comparison": {},
    }
    return {
        "package_id": "pkg-test",
        "job_id": job_id,
        "candidate_id": candidate_id,
        "stage": "APPLICATION",
        "decision": action,
        "final_action": action,
        "council_recommendation": action,
        "council_confidence": confidence,
        "score_components": {"merit_score": 80.0, "fairness_penalty_points": 0.0, "adjusted_score": 80.0, "confidence_score": confidence},
        "evidence_ledger": [],
        "unknowns": [],
        "counterfactuals": {
            "requirement_removal": "none",
            "learnability_assumption": "none",
            "role_emphasis_shift": "none",
        },
        "fairness_flags": [],
        "override_hints": [],
        "decision_summary": {
            "paragraph": f"Decision {action} is supported by deliberation.",
            "claim_refs": [],
            "unknown_refs": [],
            "fairness_refs": [],
            "policy_ref": "verifier-audit",
            "summary_source": "derived_model",
            "generated_at": "2026-02-23T00:00:00+00:00",
        },
        "deliberation_v2": {
            "model_version": "gpt-5.4-2026-03-05",
            "reasoning_effort": "xhigh",
            "rounds": [
                {"round_index": 1, "phase": "initial_analysis", "started_at": "2026-03-01T00:00:00+00:00", "ended_at": "2026-03-01T00:00:01+00:00", "status": "COMPLETED"},
                {"round_index": 2, "phase": "challenge_rebuttal", "started_at": "2026-03-01T00:00:01+00:00", "ended_at": "2026-03-01T00:00:02+00:00", "status": "COMPLETED"},
                {"round_index": 3, "phase": "recommendation_revision", "started_at": "2026-03-01T00:00:02+00:00", "ended_at": "2026-03-01T00:00:03+00:00", "status": "COMPLETED"},
            ],
            "agent_assessments": [],
            "challenges": [],
            "rebuttals": [],
            "recommendation_revisions": [],
            "disagreements": [],
            "consensus": {"decision": action, "confidence": confidence, "consensus_summary": "Consensus reached.", "supporting_assessment_ids": [], "unresolved_disagreement_ids": [], "justification_refs": []},
            "timeline_cursor": None,
            "shadow_comparison": {},
        },
        "deliberation_v3": deliberation_v3,
        "escalation_decision": {"action": action, "confidence": confidence, "reason": "Strong fit.", "reason_code": "READY", "decision_path": ["council_accept"]},
        "verifier_refs": ["evt-audit-1"],
        "timeline_events": [],
        "created_at": "2026-02-23T00:00:00+00:00",
    }


@pytest.mark.asyncio
async def _dummy_trusted_verification(**kwargs):
    job = kwargs["job"]
    candidate = kwargs["candidate"]
    return RecommendationVerification(
        trusted=True,
        verification_status=RECOMMENDATION_STATUS_TRUSTED,
        errors=[],
        package=_verified_package(int(job["id"]), str(candidate["candidate_id"]), action="ACCEPT"),
        package_id="pkg-test",
        sse_version="2.0.0",
    )


@pytest.mark.asyncio
async def _dummy_untrusted_verification(**kwargs):
    job = kwargs["job"]
    candidate = kwargs["candidate"]
    return RecommendationVerification(
        trusted=False,
        verification_status=RECOMMENDATION_STATUS_UNTRUSTED,
        errors=["MODEL_SCHEMA_INVALID"],
        package=_verified_package(int(job["id"]), str(candidate["candidate_id"]), action="REJECT", confidence=0.0),
        package_id="pkg-untrusted-test",
        sse_version="2.0.0",
    )


def test_run_screening_job_success(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_task", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_task")

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_trusted_verification)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["workflow_state"] == "completed"
    assert updated["workflow_id"]
    assert updated["public_workflow_id"] == updated["public_id"]
    result = updated["result"]["screening_result"]
    assert result["action"] == "ACCEPT"
    assert result["reasoning_trace"]["verifier_audit"]["status"] == RECOMMENDATION_STATUS_TRUSTED
    envelopes = result["reasoning_trace"]["agent_output_envelopes"]
    assert envelopes["matching"]["workflow_id"] == updated["workflow_id"]
    assert envelopes["matching"]["candidate_id"] == "cand_task"
    assert envelopes["matching"]["model_version"] == "gpt-5.4-2026-03-05"

    timeline = orchestrator_db.list_screening_timeline_events(screening_id=screening["id"])
    runtime_events = [event for event in timeline if event["event_type"] == "analysis_runtime_summary"]
    assert runtime_events
    runtime_payload = runtime_events[-1]["payload"]
    assert runtime_payload["agent_output_envelopes"]["matching"]["persona_version"] == "matching_v1"
    assert runtime_payload["agent_output_envelopes"]["matching"]["reason_codes"] == []
    assert runtime_payload["agent_output_envelopes"]["matching"]["started_at"] == "2026-03-01T00:00:00+00:00"
    assert runtime_payload["agent_output_envelopes"]["matching"]["completed_at"] == "2026-03-01T00:00:01+00:00"


def test_run_screening_job_forces_manual_review_when_verifier_rejects(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Trust Gate Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_untrusted", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_untrusted")

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_untrusted_verification)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])
    review = orchestrator_db.get_review_by_screening_id(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["workflow_state"] == "escalated"
    assert updated["result"]["screening_result"]["action"] == "ESCALATE"
    assert review is not None

    package = orchestrator_db.get_recommendation_package_by_review_id(int(review["id"]))
    assert package is not None
    assert package["verification_status"] == RECOMMENDATION_STATUS_UNTRUSTED
    assert "MODEL_SCHEMA_INVALID" in package["verification_errors"]
    assert "screening-verify-pkg-untrusted-test" in package["package"]["verifier_refs"]
    timeline_events = package["package"]["timeline_events"]
    matching_event = next(
        event
        for event in timeline_events
        if event["event_type"] == "agent_output_envelope" and event["stage_name"] == "matching"
    )
    assert matching_event["workflow_id"] == updated["workflow_id"]
    assert matching_event["model_version"] == "gpt-5.4-2026-03-05"
    assert matching_event["started_at"] == "2026-03-01T00:00:00+00:00"
    verifier_event = next(event for event in timeline_events if event["event_type"] == "verifier_summary")
    assert verifier_event["verification_status"] == RECOMMENDATION_STATUS_UNTRUSTED

    audit_events = orchestrator_db.list_audit_chain_events(event_types=["RECOMMENDATION_VERIFIED"], limit=5)
    assert audit_events
    assert audit_events[0]["payload"]["package_id"] == "pkg-untrusted-test"
    assert audit_events[0]["payload"]["workflow_id"] == updated["workflow_id"]
    assert audit_events[0]["payload"]["stage_event_count"] >= 1


def test_apply_recommendation_verification_prefers_escalation_policy_action() -> None:
    result = {
        "screening_result": {
            "action": "ACCEPT",
            "score": 80.0,
            "confidence": 0.83,
            "explanation": "Consensus supported acceptance.",
            "reasoning_trace": {},
            "should_escalate": False,
        },
        "trace": {},
    }
    package = _verified_package(job_id=1, candidate_id="cand-policy", action="ACCEPT")
    package["final_action"] = "ACCEPT"
    package["decision"] = "ACCEPT"
    package["council_recommendation"] = "ACCEPT"
    package["escalation_decision"] = {
        "action": "ESCALATE",
        "confidence": 0.58,
        "reason": "Spec policy routed the case to manual review.",
        "reason_code": "MANUAL_REVIEW_BAND",
        "decision_path": ["spec_policy_v1", "manual_review_band"],
    }
    verification = RecommendationVerification(
        trusted=True,
        verification_status=RECOMMENDATION_STATUS_TRUSTED,
        errors=[],
        package=package,
        package_id="pkg-policy",
        sse_version="2.0.0",
    )

    tasks.apply_recommendation_verification_result(result=result, verification=verification)

    screening_result = result["screening_result"]
    assert screening_result["action"] == "ESCALATE"
    assert screening_result["should_escalate"] is True
    assert screening_result["reasoning_trace"]["escalation_decision"]["escalation_decision"]["action"] == "ESCALATE"


def test_run_screening_job_persists_streamed_timeline_events(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-test-key")

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_stream", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_stream")

    async def _streaming_verification(**kwargs):  # noqa: ANN001
        stream_callback = kwargs.get("stream_event_callback")
        if stream_callback is not None:
            await stream_callback(
                {
                    "event_type": "round_started",
                    "phase": "initial_analysis",
                    "payload": {"round_index": 1, "status": "COMPLETED"},
                    "created_at": "2026-03-01T00:00:00+00:00",
                }
            )
            await stream_callback(
                {
                    "event_type": "agent_assessment",
                    "phase": "initial_analysis",
                    "agent_id": "matching",
                    "payload": {
                        "assessment_id": "a1",
                        "agent": "matching",
                        "role": "Matching Specialist",
                        "strengths": ["s1"],
                        "weaknesses": ["w1"],
                        "risks": ["r1"],
                        "tradeoffs": ["t1"],
                        "ambiguities": ["u1"],
                        "evidence_refs": ["claim-1"],
                        "score_snapshot": 70.0,
                        "confidence_snapshot": 0.8,
                        "recommendation": "ACCEPT",
                        "rationale": "raw rationale text",
                    },
                    "created_at": "2026-03-01T00:00:01+00:00",
                }
            )
            await stream_callback(
                {
                    "event_type": "conflict_recorded",
                    "phase": "conflict_resolution",
                    "agent_id": "fairness",
                    "payload": {
                        "conflict_id": "f1",
                        "summary": "Reviewer should note a temporary evidence disagreement.",
                        "severity": "NORMAL",
                        "unresolved": True,
                    },
                    "created_at": "2026-03-01T00:00:02+00:00",
                }
            )
            await stream_callback(
                {
                    "event_type": "verifier_persisted",
                    "phase": "consensus",
                    "payload": {"package_id": "pkg-test", "summary": "Verifier log stored."},
                    "created_at": "2026-03-01T00:00:03+00:00",
                }
            )
            await stream_callback(
                {
                    "event_type": "package_ready",
                    "phase": "consensus",
                    "payload": {"package_id": "pkg-test", "decision": "ACCEPT"},
                    "created_at": "2026-03-01T00:00:04+00:00",
                }
            )
        verified = await _dummy_trusted_verification(**kwargs)
        return verified

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _streaming_verification)

    tasks.run_screening_job(screening["id"])

    updated = orchestrator_db.get_screening_job(screening["id"], include_result=True)
    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["workflow_state"] == "completed"
    result = updated["result"]["screening_result"]

    timeline = orchestrator_db.list_screening_timeline_events(screening_id=screening["id"], after_seq=0, limit=100)
    event_types = {item["event_type"] for item in timeline}
    assert "round_started" in event_types
    assert "agent_assessment" in event_types
    assert "conflict_recorded" in event_types
    assert "verifier_persisted" in event_types
    assert "package_ready" in event_types


def test_run_screening_job_forces_manual_review_when_upstream_stage_degrades(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_degraded", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_degraded")

    async def _degraded_post_json(url: str, payload: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        response = await _dummy_post_json(url, payload, **kwargs)
        if url.endswith(":8001/run"):
            response["analysis_runtime"] = {
                **response["analysis_runtime"],
                "status": "degraded",
                "error_code": "MODEL_SCHEMA_INVALID",
                "failure_bucket": "accepted_unparseable_output",
                "provider_status": "failed",
                "response_status": "completed",
                "output_source": "degraded_payload",
            }
            response["review"] = {**response["review"], "status": "degraded"}
        return response

    monkeypatch.setattr(tasks, "post_json", _degraded_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_trusted_verification)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    # job_requirement is NOT a scoring-critical stage, so its degradation
    # marks manual_review_required but does NOT force the action to ESCALATE.
    assert updated["workflow_state"] == "completed"
    assert updated["result"]["screening_result"]["action"] == "ACCEPT"

    governance = updated["result"]["screening_result"]["reasoning_trace"]["workflow_governance"]
    assert governance["manual_review_required"] is True
    assert governance["degraded_stages"][0]["stage_name"] == "job_requirement"
    assert governance["degraded_stages"][0]["failure_bucket"] == "accepted_unparseable_output"

    timeline = orchestrator_db.list_screening_timeline_events(screening_id=screening["id"])
    degraded_events = [event for event in timeline if event["event_type"] == "stage_degraded"]
    assert degraded_events
    assert degraded_events[0]["payload"]["stage"] == "job_requirement"
    assert degraded_events[0]["payload"]["manual_review_required"] is True


def test_run_screening_job_persists_retry_events(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_retry", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_retry")
    attempts = {"job_requirement": 0}

    async def _retrying_post_json(url: str, payload: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        if url.endswith(":8001/run"):
            attempts["job_requirement"] += 1
            if attempts["job_requirement"] == 1:
                on_retry = kwargs.get("on_retry")
                if on_retry is not None:
                    await on_retry(
                        {
                            "attempt_number": 1,
                            "next_attempt_number": 2,
                            "max_attempts": 3,
                            "backoff_seconds": 0.5,
                            "reason_code": "DOWNSTREAM_TIMEOUT",
                            "retryable": True,
                            "boundary": "downstream_http",
                            "http_status": None,
                        }
                    )
        return await _dummy_post_json(url, payload, **kwargs)

    monkeypatch.setattr(tasks, "post_json", _retrying_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_trusted_verification)

    tasks.run_screening_job(screening["id"])

    updated = orchestrator_db.get_screening_job(screening["id"])
    assert updated is not None
    assert updated["workflow_state"] == "completed"

    governance = updated["result"]["screening_result"]["reasoning_trace"]["workflow_governance"]
    assert governance["retry_events"][0]["stage_name"] == "job_requirement"
    assert governance["retry_recoveries"][0]["retry_attempts"] == 1

    timeline = orchestrator_db.list_screening_timeline_events(screening_id=screening["id"])
    event_types = [event["event_type"] for event in timeline]
    assert "stage_retrying" in event_types
    assert "stage_retry_recovered" in event_types


def test_run_screening_job_enforces_stage_dependency_order(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_dependency", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_dependency")

    stage_ready = {
        "job_requirement": False,
        "resume_analysis": False,
        "matching": False,
        "fairness": False,
        "explanation": False,
    }

    async def _ordered_post_json(url: str, payload: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        if url.endswith(":8001/run"):
            response = await _dummy_post_json(url, payload, **kwargs)
            stage_ready["job_requirement"] = True
            return response
        if url.endswith(":8002/run"):
            response = await _dummy_post_json(url, payload, **kwargs)
            stage_ready["resume_analysis"] = True
            return response
        if url.endswith(":8003/run"):
            assert stage_ready["job_requirement"] is True
            assert stage_ready["resume_analysis"] is True
            assert payload["structured_job_requirements"]["experience_level"] == "mid"
            assert payload["candidate_profile"]["candidate_id"] == "cand_dependency"
            response = await _dummy_post_json(url, payload, **kwargs)
            stage_ready["matching"] = True
            return response
        if url.endswith(":8004/run"):
            assert stage_ready["matching"] is True
            assert payload["matching_score"]["score"] == 80.0
            response = await _dummy_post_json(url, payload, **kwargs)
            stage_ready["fairness"] = True
            return response
        if url.endswith(":8005/run"):
            assert stage_ready["fairness"] is True
            assert payload["fairness_audit"]["fairness_risk"] == "LOW"
            response = await _dummy_post_json(url, payload, **kwargs)
            stage_ready["explanation"] = True
            return response
        if url.endswith(":8006/run"):
            assert stage_ready["explanation"] is True
            assert payload["explanation"]["summary"] == "ok"
        return await _dummy_post_json(url, payload, **kwargs)

    monkeypatch.setattr(tasks, "post_json", _ordered_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_trusted_verification)

    tasks.run_screening_job(screening["id"])

    updated = orchestrator_db.get_screening_job(screening["id"])
    assert updated is not None
    assert updated["workflow_state"] == "completed"
    assert all(stage_ready.values())


def test_run_screening_job_marks_blocked_stage_before_manual_review_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_blocked", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_blocked")

    async def _failing_post_json(url: str, payload: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        if url.endswith(":8003/run"):
            raise tasks.DownstreamServiceError(
                "matching unavailable",
                url=url,
                reason_code="DOWNSTREAM_TIMEOUT",
                retryable=True,
                boundary="downstream_http",
            )
        return await _dummy_post_json(url, payload, **kwargs)

    monkeypatch.setattr(tasks, "post_json", _failing_post_json)

    tasks.run_screening_job(screening["id"])

    updated = orchestrator_db.get_screening_job(screening["id"])
    review = orchestrator_db.get_review_by_screening_id(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["workflow_state"] == "escalated"
    assert updated["result"]["screening_result"]["action"] == "ESCALATE"
    assert review is not None

    governance = updated["result"]["screening_result"]["reasoning_trace"]["workflow_governance"]
    assert governance["manual_review_required"] is True
    assert governance["blocked_stages"][0]["stage_name"] == "matching"
    assert governance["blocked_stages"][0]["reason_code"] == "DOWNSTREAM_TIMEOUT"

    timeline = orchestrator_db.list_screening_timeline_events(screening_id=screening["id"])
    event_types = [event["event_type"] for event in timeline]
    assert "stage_failed" in event_types
    assert "stage_blocked" in event_types
