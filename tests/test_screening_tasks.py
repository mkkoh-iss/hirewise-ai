"""Tests for screening job task execution."""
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


@pytest.mark.asyncio
async def _dummy_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if url.endswith(":8001/run"):
        return {"structured_job_requirements": {"mandatory_skills": [], "preferred_skills": []}}
    if url.endswith(":8007/run"):
        return {
            "localization_result": {
                "candidate_id": payload.get("candidate_id", "c1"),
                "detected_language": "en",
                "confidence": 0.99,
                "normalized_text": payload.get("content", ""),
                "translation_applied": False,
                "translation_provider": "none",
                "notes": [],
            }
        }
    if url.endswith(":8002/run"):
        return {"candidate_profile": {"candidate_id": payload.get("candidate_id", "c1")}}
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
                "score": 80.0,
                "reasoning": "Candidate aligns with required skills.",
                "evidence": ["Required skills present in candidate profile."],
                "matched_skills": {},
            }
        }
    if url.endswith(":8004/run"):
        return {"fairness_audit": {"bias_detected": False, "recommendation": "ACCEPT"}}
    if url.endswith(":8005/run"):
        return {"explanation": {"summary": "ok", "key_points": [], "evidence_citations": []}}
    if url.endswith(":8006/run"):
        return {"escalation_decision": {"action": "ACCEPT", "confidence": 0.91, "reason": "Strong fit."}}
    return {}


@pytest.mark.asyncio
async def _dummy_post_json_escalate(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if url.endswith(":8001/run"):
        return {"structured_job_requirements": {"mandatory_skills": [], "preferred_skills": []}}
    if url.endswith(":8007/run"):
        return {
            "localization_result": {
                "candidate_id": payload.get("candidate_id", "c1"),
                "detected_language": "en",
                "confidence": 0.99,
                "normalized_text": payload.get("content", ""),
                "translation_applied": False,
                "translation_provider": "none",
                "notes": [],
            }
        }
    if url.endswith(":8002/run"):
        return {"candidate_profile": {"candidate_id": payload.get("candidate_id", "c1")}}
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
                "score": 65.0,
                "reasoning": "Candidate is borderline for role fit.",
                "evidence": ["Missing preferred capabilities for this role."],
                "matched_skills": {},
            }
        }
    if url.endswith(":8004/run"):
        return {"fairness_audit": {"bias_detected": False, "recommendation": "ESCALATE", "flags": []}}
    if url.endswith(":8005/run"):
        return {"explanation": {"summary": "borderline", "key_points": [], "evidence_citations": []}}
    if url.endswith(":8006/run"):
        return {"escalation_decision": {"action": "ESCALATE", "confidence": 0.55, "reason": "Needs review."}}
    return {}


@pytest.mark.asyncio
async def _dummy_trusted_verification(**kwargs):
    job = kwargs["job"]
    candidate = kwargs["candidate"]
    return RecommendationVerification(
        trusted=True,
        verification_status=RECOMMENDATION_STATUS_TRUSTED,
        errors=[],
        package={
            "package_id": "pkg-test",
            "job_id": int(job["id"]),
            "candidate_id": str(candidate["candidate_id"]),
            "stage": "APPLICATION",
            "decision": "ACCEPT",
            "score_components": {"match_score": 0.8},
            "evidence_ledger": [
                {
                    "claim_id": "claim-1",
                    "claim_text": "Test claim",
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
                "paragraph": "Decision ACCEPT is supported by claim-1, with unknown none still noted.",
                "claim_refs": ["claim-1"],
                "unknown_refs": ["none"],
                "fairness_refs": [],
                "policy_ref": "Constitution v1.0.0",
                "summary_source": "signed_deterministic",
                "generated_at": "2026-02-23T00:00:00+00:00",
            },
            "created_at": "2026-02-23T00:00:00+00:00",
        },
        envelope={},
        package_id="pkg-test",
        constitution_version="1.0.0",
        constitution_hash="abc",
        sse_version="1.0.0",
    )


@pytest.mark.asyncio
async def _dummy_untrusted_verification(**kwargs):
    job = kwargs["job"]
    candidate = kwargs["candidate"]
    return RecommendationVerification(
        trusted=False,
        verification_status=RECOMMENDATION_STATUS_UNTRUSTED,
        errors=["signature verification failed"],
        package={
            "package_id": "pkg-untrusted-test",
            "job_id": int(job["id"]),
            "candidate_id": str(candidate["candidate_id"]),
            "stage": "APPLICATION",
            "decision": "REJECT",
            "score_components": {"match_score": 0.3},
            "evidence_ledger": [
                {
                    "claim_id": "claim-1",
                    "claim_text": "Untrusted package",
                    "claim_type": "SYSTEM",
                    "confidence": 0.0,
                    "citations": ["test"],
                    "supporting_notes": "",
                    "counter_evidence": [],
                }
            ],
            "unknowns": [
                {
                    "unknown_id": "trust",
                    "description": "trust unavailable",
                    "resolution_action": "manual",
                    "decision_impact": "manual review",
                }
            ],
            "counterfactuals": {
                "requirement_removal": "n/a",
                "learnability_assumption": "n/a",
                "role_emphasis_shift": "n/a",
            },
            "fairness_flags": [],
            "override_hints": [],
            "decision_summary": {
                "paragraph": "Decision REJECT is unsupported because trust is unknown and requires manual review.",
                "claim_refs": ["claim-1"],
                "unknown_refs": ["trust"],
                "fairness_refs": [],
                "policy_ref": "Constitution v1.0.0",
                "summary_source": "signed_template",
                "generated_at": "2026-02-23T00:00:00+00:00",
            },
            "created_at": "2026-02-23T00:00:00+00:00",
        },
        envelope={},
        package_id="pkg-untrusted-test",
        constitution_version="1.0.0",
        constitution_hash="abc",
        sse_version="1.0.0",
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
    assert updated["result"]["screening_result"]["action"] == "ACCEPT"
    assert orchestrator_db.get_review_by_screening_id(screening["id"]) is None


def test_run_screening_job_creates_review_on_escalate(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_escalate", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_escalate")

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json_escalate)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_trusted_verification)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])
    review = orchestrator_db.get_review_by_screening_id(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["result"]["screening_result"]["action"] == "ESCALATE"
    assert review is not None
    assert review["status"] == "OPEN"
    assert review["ai_action"] == "ESCALATE"


def test_run_screening_job_stage_persistence_failures_do_not_fail_screening(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_stage_flaky", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_stage_flaky")

    stage_calls: list[str] = []

    def _flaky_stage_update(screening_id: int, stage: str) -> None:
        stage_calls.append(stage)
        if stage == "matching":
            raise RuntimeError("stage update failed")

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    monkeypatch.setattr(tasks, "update_screening_job_stage", _flaky_stage_update)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_trusted_verification)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert "matching" in stage_calls


def test_run_screening_job_fails_when_joined_context_has_missing_candidate(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_deleted", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_deleted")
    assert orchestrator_db.soft_delete_candidate("cand_deleted") is True

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_trusted_verification)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])

    assert updated is not None
    assert updated["status"] == "FAILED"
    assert updated["error"] == "Job or candidate not found."


def test_run_screening_job_skips_archived_screening(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Archived Screening Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_archived_screening", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_archived_screening")
    assert orchestrator_db.archive_screening_job(screening["id"]) is True

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_trusted_verification)
    tasks.run_screening_job(screening["id"])

    archived = orchestrator_db.get_screening_job(screening["id"], include_archived=True)
    assert archived is not None
    assert archived["status"] == "QUEUED"
    assert archived["result"] is None


def test_run_screening_job_fails_when_job_is_archived(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Archived Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_archived_job", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_archived_job")
    assert orchestrator_db.archive_job(job["id"]) is True

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    tasks.run_screening_job(screening["id"])

    updated = orchestrator_db.get_screening_job(screening["id"])
    assert updated is not None
    assert updated["status"] == "FAILED"
    assert updated["error"] == "Job or candidate not found."


def test_run_screening_job_forces_manual_review_when_trust_is_unverified(monkeypatch, tmp_path):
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
    assert updated["result"]["screening_result"]["action"] == "ESCALATE"
    assert review is not None

    package = orchestrator_db.get_recommendation_package_by_review_id(int(review["id"]))
    assert package is not None
    assert package["verification_status"] == RECOMMENDATION_STATUS_UNTRUSTED
    assert "signature verification failed" in package["verification_errors"]


def test_run_screening_job_pipeline_exception_uses_manual_review_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Fallback Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_fallback", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_fallback")

    async def _boom_pipeline(**kwargs):
        raise RuntimeError("downstream timeout")

    monkeypatch.setattr(tasks, "run_orchestration_pipeline", _boom_pipeline)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])
    review = orchestrator_db.get_review_by_screening_id(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["result"]["screening_result"]["action"] == "ESCALATE"
    assert review is not None


def test_run_screening_job_enforces_policy_guardrail_on_breach(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Guardrail Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_guardrail", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_guardrail")

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _dummy_trusted_verification)
    monkeypatch.setenv("SCORING_GUARDRAIL_ENABLED", "true")
    monkeypatch.setenv("SCORING_GUARDRAIL_MIN_SAMPLE_SIZE", "1")
    monkeypatch.setenv("SCORING_GUARDRAIL_MEDIAN_SCORE_FLOOR", "95")

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["result"]["screening_result"]["action"] == "ESCALATE"
    assert updated["result"]["screening_result"]["should_escalate"] is True
    assert "policy_guardrail" in updated["result"]["screening_result"]["reasoning_trace"]

    guardrail_state = orchestrator_db.get_policy_guardrail_state("GLOBAL")
    assert guardrail_state is not None
    assert guardrail_state["status"] == "BREACHED"
    assert "MEDIAN_SCORE_BELOW_FLOOR" in guardrail_state["triggered_rules"]

    incidents = orchestrator_db.list_policy_guardrail_incidents(scope_key="GLOBAL", status="OPEN", limit=10)
    assert incidents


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
                        "score": 0.7,
                        "confidence": 0.8,
                        "rationale": "raw rationale text",
                    },
                    "created_at": "2026-03-01T00:00:01+00:00",
                }
            )

        verified = await _dummy_trusted_verification(**kwargs)
        deliberation_v2 = {
            "model_version": "gpt-5.2-2025-12-11",
            "reasoning_effort": "xhigh",
            "rounds": [
                {
                    "round_index": 1,
                    "phase": "initial_analysis",
                    "started_at": "2026-03-01T00:00:00+00:00",
                    "ended_at": "2026-03-01T00:00:01+00:00",
                    "status": "COMPLETED",
                },
                {
                    "round_index": 2,
                    "phase": "challenge_rebuttal",
                    "started_at": "2026-03-01T00:00:01+00:00",
                    "ended_at": "2026-03-01T00:00:02+00:00",
                    "status": "COMPLETED",
                },
                {
                    "round_index": 3,
                    "phase": "score_revision",
                    "started_at": "2026-03-01T00:00:02+00:00",
                    "ended_at": "2026-03-01T00:00:03+00:00",
                    "status": "COMPLETED",
                },
            ],
            "agent_assessments": [
                {
                    "assessment_id": "a1",
                    "agent": "matching",
                    "role": "Matching Specialist",
                    "strengths": ["s1"],
                    "weaknesses": ["w1"],
                    "risks": ["r1"],
                    "tradeoffs": ["t1"],
                    "ambiguities": ["u1"],
                    "evidence_refs": ["claim-1"],
                    "score": 0.7,
                    "confidence": 0.8,
                    "rationale": "raw rationale text",
                }
            ],
            "challenges": [],
            "rebuttals": [],
            "score_revisions": [
                {
                    "revision_id": "rev1",
                    "round_index": 3,
                    "agent": "matching",
                    "previous_score": 0.7,
                    "new_score": 0.71,
                    "previous_confidence": 0.8,
                    "new_confidence": 0.81,
                    "revision_reason": "updated after discussion",
                    "evidence_refs": ["claim-1"],
                }
            ],
            "disagreements": [],
            "consensus": {
                "decision": "ACCEPT",
                "confidence": 0.81,
                "consensus_summary": "Consensus reached.",
                "supporting_assessment_ids": ["a1"],
                "unresolved_disagreement_ids": [],
                "justification_refs": ["claim-1"],
            },
            "timeline_cursor": None,
            "shadow_comparison": {},
        }
        verified.package["deliberation_v2"] = deliberation_v2
        return verified

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    monkeypatch.setattr(tasks, "evaluate_and_verify_screening_recommendation", _streaming_verification)

    tasks.run_screening_job(screening["id"])

    updated = orchestrator_db.get_screening_job(screening["id"], include_result=True)
    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    result = updated["result"]["screening_result"]
    assert result["reasoning_trace"]["deliberation_v2"]["timeline_cursor"] >= 1

    timeline = orchestrator_db.list_screening_timeline_events(screening_id=screening["id"], after_seq=0, limit=100)
    event_types = {item["event_type"] for item in timeline}
    assert "round_started" in event_types
    assert "agent_assessment" in event_types
