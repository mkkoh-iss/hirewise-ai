"""Tests for review queue persistence helpers."""
from __future__ import annotations

from services.orchestrator import db as orchestrator_db


def _seed_screening(tmp_path, candidate_id: str = "cand_review_db", job_title: str = "Review DB Job"):
    orchestrator_db.DB_PATH = tmp_path / "test.db"
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title=job_title,
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate(candidate_id, "text", "Resume text")
    screening = orchestrator_db.create_screening_job(job["id"], candidate_id)
    return job, screening


def _seed_open_review(tmp_path, candidate_id: str = "cand_review_label"):
    job, screening = _seed_screening(tmp_path, candidate_id=candidate_id, job_title="Review Label Job")
    result = {
        "candidate_id": candidate_id,
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 52.0,
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    review = orchestrator_db.create_review_case_if_needed(screening["id"], result)
    assert review is not None
    return job, screening, review


def test_create_review_case_only_for_escalate(tmp_path):
    job, screening = _seed_screening(tmp_path, candidate_id="cand_no_review")
    accept_result = {
        "candidate_id": "cand_no_review",
        "job_id": str(job["id"]),
        "action": "ACCEPT",
        "score": 90.0,
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": False,
    }
    no_review = orchestrator_db.create_review_case_if_needed(screening["id"], accept_result)
    assert no_review is None

    _, screening_escalate = _seed_screening(tmp_path, candidate_id="cand_with_review", job_title="Review DB Job 2")
    escalate_result = {
        "candidate_id": "cand_with_review",
        "job_id": "2",
        "action": "ESCALATE",
        "score": 68.5,
        "reasoning_trace": {
            "fairness_review": {
                "fairness_audit": {
                    "flags": ["Potential reference to protected criterion: age"],
                }
            }
        },
        "should_escalate": True,
    }
    review = orchestrator_db.create_review_case_if_needed(screening_escalate["id"], escalate_result)
    assert review is not None
    assert review["status"] == "OPEN"
    assert review["ai_action"] == "ESCALATE"
    assert review["fairness_flags"] == ["Potential reference to protected criterion: age"]
    assert orchestrator_db.count_reviews(status="OPEN") == 1


def test_review_case_persists_escalation_category_sla_and_original_decision(tmp_path):
    job, screening = _seed_screening(tmp_path, candidate_id="cand_ops_meta", job_title="Escalation Ops Job")
    screening_result = {
        "candidate_id": "cand_ops_meta",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 67.5,
        "explanation": "Fairness review requires human verification.",
        "reasoning_trace": {
            "fairness_review": {
                "fairness_audit": {
                    "flags": ["Potential age reference"],
                }
            },
            "escalation_decision": {
                "escalation_decision": {
                    "action": "ESCALATE",
                    "confidence": 0.67,
                    "confidence_pct": 67.0,
                    "reason": "Fairness review requires a human decision.",
                    "reason_code": "FAIRNESS_REVIEW_REQUIRED",
                    "decision_path": ["fairness_auto_escalate"],
                    "policy_version": "v2-strong-candidate",
                    "fairness_risk_score": 61.0,
                    "fairness_hard_gate_applied": True,
                    "auto_approve_eligible": False,
                    "auto_approve_blockers": ["FAIRNESS_SCORE_TOO_HIGH"],
                    "blocking_mandatory_gaps": ["SQL"],
                    "insufficient_evidence_reasons": ["MISSING_VERIFIED_WORK_EXAMPLES"],
                }
            },
        },
        "should_escalate": True,
    }

    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    assert review["escalation_category"] == "FAIRNESS"
    assert review["escalation_reason_code"] == "FAIRNESS_REVIEW_REQUIRED"
    assert review["escalation_decision_path"] == ["fairness_auto_escalate"]
    assert review["original_decision"]["action"] == "ESCALATE"
    assert review["original_decision"]["reason"] == "Fairness review requires a human decision."
    assert review["original_decision"]["confidence"] == 0.67
    assert review["original_decision"]["confidence_pct"] == 67.0
    assert review["original_decision"]["policy_version"] == "v2-strong-candidate"
    assert review["original_decision"]["fairness_risk_score"] == 61.0
    assert review["original_decision"]["fairness_hard_gate_applied"] is True
    assert review["original_decision"]["fairness_routing_reason"] == "FAIRNESS_REVIEW_REQUIRED"
    assert review["original_decision"]["evidence_status"] == "INSUFFICIENT"
    assert review["original_decision"]["auto_approve_eligible"] is False
    assert review["original_decision"]["auto_approve_blockers"] == ["FAIRNESS_SCORE_TOO_HIGH"]
    assert review["original_decision"]["blocking_mandatory_gaps"] == ["SQL"]
    assert review["original_decision"]["insufficient_evidence_reasons"] == [
        "MISSING_VERIFIED_WORK_EXAMPLES"
    ]
    assert review["escalation_sla"]["target_minutes"] == 120
    assert review["escalation_sla"]["queue_tier"] == "PRIORITY"
    assert review["escalation_sla"]["due_at"]


def test_resolve_review_case_atomic_transition(tmp_path):
    _, screening = _seed_screening(tmp_path, candidate_id="cand_atomic")
    escalate_result = {
        "candidate_id": "cand_atomic",
        "job_id": "1",
        "action": "ESCALATE",
        "score": 62.0,
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": escalate_result, "trace": {}},
        trace_id="trace-review-db",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], escalate_result)
    assert review is not None

    resolved = orchestrator_db.resolve_review_case(
        review_id=review["id"],
        reviewer_action="ACCEPT",
        reviewer_notes="Approved after manual review.",
        reviewer_id="reviewer_atomic",
    )
    assert resolved is not None
    assert resolved["status"] == "RESOLVED"
    assert resolved["reviewer_action"] == "ACCEPT"
    updated_screening = orchestrator_db.get_screening_job(screening["id"])
    assert updated_screening is not None
    assert updated_screening["workflow_state"] == "completed"

    second = orchestrator_db.resolve_review_case(
        review_id=review["id"],
        reviewer_action="REJECT",
        reviewer_notes="Second attempt",
        reviewer_id="reviewer_atomic_2",
    )
    assert second is None


def test_review_requirement_label_upsert_and_list(tmp_path):
    _, _, review = _seed_open_review(tmp_path, candidate_id="cand_label_upsert")

    first = orchestrator_db.upsert_review_requirement_label(
        review_id=int(review["id"]),
        requirement_skill="snowflake",
        label="TRAINABLE_GAP",
        note="Can be learned quickly with onboarding.",
        actor_user_id=1,
    )
    second = orchestrator_db.upsert_review_requirement_label(
        review_id=int(review["id"]),
        requirement_skill="snowflake",
        label="TRUE_BLOCKER",
        note="Required on day one for this role.",
        actor_user_id=2,
    )

    assert first["id"] == second["id"]
    assert second["label"] == "TRUE_BLOCKER"
    assert second["actor_user_id"] == 2

    items = orchestrator_db.list_review_requirement_labels(int(review["id"]))
    assert len(items) == 1
    assert items[0]["requirement_skill"] == "snowflake"
    assert items[0]["label"] == "TRUE_BLOCKER"

    grouped = orchestrator_db.list_review_requirement_labels_by_review_ids([int(review["id"])])
    assert int(review["id"]) in grouped
    assert len(grouped[int(review["id"])]) == 1


def test_purge_screening_job_removes_requirement_labels(tmp_path):
    _, screening, review = _seed_open_review(tmp_path, candidate_id="cand_label_purge")
    orchestrator_db.upsert_review_requirement_label(
        review_id=int(review["id"]),
        requirement_skill="python",
        label="NOISE",
        note="Parsing artifact, not a blocker.",
        actor_user_id=1,
    )

    assert orchestrator_db.list_review_requirement_labels(int(review["id"]))
    deleted = orchestrator_db.purge_screening_job(int(screening["id"]))
    assert deleted is True
    assert orchestrator_db.list_review_requirement_labels(int(review["id"])) == []


def test_final_decision_provenance_captures_workflow_package_and_override_history(tmp_path):
    job, screening = _seed_screening(tmp_path, candidate_id="cand_final_prov", job_title="Final Provenance Job")
    screening_result = {
        "candidate_id": "cand_final_prov",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 68.0,
        "explanation": "Needs human review.",
        "reasoning_trace": {
            "agent_output_envelopes": {
                "matching": {
                    "workflow_id": screening["workflow_id"],
                    "candidate_id": "cand_final_prov",
                    "stage_name": "matching",
                    "agent_name": "Matching",
                    "canonical_status": "completed",
                    "score": 68.0,
                    "confidence": 0.79,
                    "reason_codes": ["MATCH_BORDERLINE"],
                    "flags": ["manual_review_required"],
                    "structured_output": {"score": 68.0},
                    "detailed_remarks": "Borderline but promising.",
                    "model_version": "gpt-5.4-2026-03-05",
                    "persona_version": "matching_v1",
                    "started_at": "2026-03-01T00:00:00+00:00",
                    "completed_at": "2026-03-01T00:00:01+00:00",
                }
            },
            "analysis_runtime": {
                "matching": {
                    "model": "gpt-5.4-2026-03-05",
                    "model_version": "gpt-5.4-2026-03-05",
                    "status": "ok",
                    "started_at": "2026-03-01T00:00:00+00:00",
                    "completed_at": "2026-03-01T00:00:01+00:00",
                }
            },
            "recommendation_trust": {
                "status": "TRUSTED",
                "trusted": True,
                "errors": [],
                "package_id": "pkg-final-provenance",
                "sse_version": "2.0.0",
            },
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-final-provenance",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None

    admins = orchestrator_db.list_users_by_role("ADMIN", active_only=True)
    if not admins:
        admins = [
            orchestrator_db.create_user(
                email="admin@test.local",
                role="ADMIN",
                password_hash="hash",
                password_salt="salt",
            )
        ]
    actor = admins[0]

    assignment = orchestrator_db.assign_review(
        review_id=int(review["id"]),
        assignee_user_id=int(actor["id"]),
        actor_user_id=int(actor["id"]),
        note="Own the final provenance review.",
    )
    assert assignment is not None
    approval = orchestrator_db.create_review_approval(
        review_id=int(review["id"]),
        level=1,
        admin_user_id=int(actor["id"]),
        notes="Level-1 review complete.",
    )
    assert approval["level"] == 1
    override = orchestrator_db.create_review_override(
        review_id=int(review["id"]),
        override_type="HUMAN_OVERRIDE",
        override_notes="Interview signal justifies advancing the candidate.",
        evidence_refs=["claim-final-1"],
        actor_user_id=int(actor["id"]),
    )
    assert override["override_type"] == "HUMAN_OVERRIDE"
    package = orchestrator_db.create_recommendation_package(
        package_id="pkg-final-provenance",
        review_id=int(review["id"]),
        screening_id=int(screening["id"]),
        job_id=int(job["id"]),
        candidate_id="cand_final_prov",
        sse_version="2.0.0",
        package={
            "package_id": "pkg-final-provenance",
            "job_id": int(job["id"]),
            "candidate_id": "cand_final_prov",
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "score_components": {},
            "evidence_ledger": [],
            "unknowns": [],
            "counterfactuals": {},
            "fairness_flags": [],
            "override_hints": ["manual_review_required"],
            "verifier_refs": ["screening-verify-pkg-final-provenance"],
            "timeline_events": [],
            "created_at": "2026-03-01T00:00:02+00:00",
        },
        verification_status="TRUSTED",
        verification_errors=[],
    )
    assert package["package_id"] == "pkg-final-provenance"

    final = orchestrator_db.create_final_decision(
        review_id=int(review["id"]),
        screening_id=int(screening["id"]),
        job_id=int(job["id"]),
        candidate_id="cand_final_prov",
        final_action="ACCEPT",
        final_reason="Human reviewer verified sufficient evidence.",
        final_summary="Advance to interview.",
        provenance={"source": "test_review_db"},
        decided_by_user_id=int(actor["id"]),
    )

    workflow = final["provenance"]["workflow"]
    assert workflow["workflow_id"] == screening["workflow_id"]
    assert workflow["public_workflow_id"] == screening["public_workflow_id"]
    assert workflow["runtime_versions"]["matching"]["model_version"] == "gpt-5.4-2026-03-05"
    assert workflow["stage_provenance"][0]["reason_codes"] == ["MATCH_BORDERLINE"]

    recommendation_package = final["provenance"]["recommendation_package"]
    assert recommendation_package["package_id"] == "pkg-final-provenance"
    assert recommendation_package["verification_status"] == "TRUSTED"
    assert "screening-verify-pkg-final-provenance" in recommendation_package["verifier_refs"]

    review_assignment = final["provenance"]["review_assignment"]
    assert review_assignment["assignee_user_id"] == int(actor["id"])
    review_approvals = final["provenance"]["review_approvals"]
    assert len(review_approvals) == 1
    assert review_approvals[0]["level"] == 1

    review_overrides = final["provenance"]["review_overrides"]
    assert len(review_overrides) == 1
    assert review_overrides[0]["override_type"] == "HUMAN_OVERRIDE"
    original_decision = final["provenance"]["original_decision"]
    assert original_decision["action"] == "ESCALATE"
    assert original_decision["reason_code"] == "MANUAL_REVIEW_BAND"
    assert final["provenance"]["escalation"]["category"] == "EVIDENCE"
    assert final["provenance"]["decision_delta"]["changed"] is True
    reviewer_actions = {item["action_type"] for item in final["provenance"]["reviewer_actions"]}
    assert reviewer_actions >= {"ASSIGNED", "APPROVAL_LEVEL_1", "HUMAN_OVERRIDE", "FINALIZE"}
    obligations = {item["code"]: item["status"] for item in final["provenance"]["reviewer_obligations"]}
    assert obligations["DOCUMENT_FINAL_RATIONALE"] == "completed"
    assert obligations["RECORD_OVERRIDE_BASIS"] == "completed"
