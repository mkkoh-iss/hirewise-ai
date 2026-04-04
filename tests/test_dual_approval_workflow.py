"""Dual-approval governance workflow tests."""
from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from services.orchestrator.auth import hash_password, normalize_email, validate_password_strength


def _configure(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    orchestrator_db.init_db()


def _seed_user(*, email: str, password: str, role: str) -> dict:
    normalized_email = normalize_email(email)
    normalized_password = validate_password_strength(
        password,
        min_length=orchestrator_app.AUTH_PASSWORD_MIN_LENGTH,
    )
    digest = hash_password(
        normalized_password,
        iterations=orchestrator_app.AUTH_PASSWORD_HASH_ITERATIONS,
    )
    try:
        return orchestrator_db.create_user(
            email=normalized_email,
            role=role,
            password_hash=digest.digest,
            password_salt=digest.salt,
        )
    except sqlite3.IntegrityError:
        existing = orchestrator_db.get_user_by_email(normalized_email)
        assert existing is not None
        return existing


def _login(client: TestClient, *, email: str, password: str) -> str:
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200
    return str(response.json()["session"]["access_token"])


def _seed_open_review_with_trusted_package(*, creator_user_id: int) -> dict:
    job = orchestrator_db.create_job(
        title="Dual Approval Job",
        description="Dual approval closure test role.",
        mandatory_skills=["Python"],
        preferred_skills=["SQL"],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": ["SQL"]},
        created_by_user_id=creator_user_id,
    )
    selected_candidate_id = "cand_dual_selected"
    other_candidate_id = "cand_dual_other"
    orchestrator_db.create_candidate(selected_candidate_id, "text", "Selected candidate resume")
    orchestrator_db.create_candidate(other_candidate_id, "text", "Other candidate resume")
    orchestrator_db.create_application(
        candidate_id=selected_candidate_id,
        job_id=int(job["id"]),
        mode="MANUAL",
        status="SUBMITTED",
    )
    orchestrator_db.create_application(
        candidate_id=other_candidate_id,
        job_id=int(job["id"]),
        mode="MANUAL",
        status="SUBMITTED",
    )

    screening = orchestrator_db.create_screening_job(int(job["id"]), selected_candidate_id)
    review = orchestrator_db.create_review_case_if_needed(
        int(screening["id"]),
        {
            "action": "ESCALATE",
            "should_escalate": True,
            "score": 0.7,
            "candidate_id": selected_candidate_id,
            "explanation": "Escalated for human approval.",
            "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        },
    )
    assert review is not None

    orchestrator_db.create_recommendation_package(
        package_id="pkg-dual-approval",
        review_id=int(review["id"]),
        screening_id=int(review["screening_id"]),
        job_id=int(review["job_id"]),
        candidate_id=str(review["candidate_id"]),
        sse_version="2.0.0",
        package={
            "package_id": "pkg-dual-approval",
            "job_id": int(review["job_id"]),
            "candidate_id": str(review["candidate_id"]),
            "stage": "APPLICATION",
            "decision": "ACCEPT",
            "final_action": "ACCEPT",
            "score_components": {},
            "evidence_ledger": [
                {
                    "claim_id": "claim-dual-1",
                    "claim_text": "Candidate satisfies mandatory requirements.",
                    "claim_type": "MATCHING",
                    "confidence": 0.9,
                    "citations": ["resume.text"],
                    "supporting_notes": "Deterministic fixture",
                    "counter_evidence": [],
                }
            ],
            "unknowns": [],
            "counterfactuals": {},
            "fairness_flags": [],
            "override_hints": [],
            "deliberation_v2": {
                "model_version": "gpt-5.4-2026-03-05",
                "reasoning_effort": "xhigh",
                "rounds": [
                    {"round_index": 1, "phase": "initial_analysis", "started_at": "t1", "ended_at": "t2", "status": "COMPLETED"},
                    {"round_index": 2, "phase": "challenge_rebuttal", "started_at": "t3", "ended_at": "t4", "status": "COMPLETED"},
                    {"round_index": 3, "phase": "recommendation_revision", "started_at": "t5", "ended_at": "t6", "status": "COMPLETED"},
                ],
                "agent_assessments": [],
                "challenges": [],
                "rebuttals": [],
                "recommendation_revisions": [],
                "disagreements": [],
                "consensus": {"decision": "ACCEPT", "confidence": 0.9, "consensus_summary": "Consensus reached.", "supporting_assessment_ids": [], "unresolved_disagreement_ids": [], "justification_refs": []},
                "timeline_cursor": None,
                "shadow_comparison": {},
            },
            "decision_summary": {
                "paragraph": "Decision ACCEPT is supported by claim-dual-1.",
                "claim_refs": ["claim-dual-1"],
                "unknown_refs": [],
                "fairness_refs": [],
                "policy_ref": "verifier-audit",
                "summary_source": "derived_model",
                "generated_at": "2026-02-22T00:00:00+00:00",
            },
            "created_at": "2026-02-22T00:00:00+00:00",
        },
        verification_status="TRUSTED",
        verification_errors=[],
    )
    return review


def test_dual_approval_requires_distinct_admins_and_closes_job(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    admin_a = _seed_user(
        email="admin.dual.a@example.com",
        password="StrongPass!123",
        role=orchestrator_app.ADMIN_ROLE,
    )
    admin_b = _seed_user(
        email="admin.dual.b@example.com",
        password="StrongPass!123",
        role=orchestrator_app.ADMIN_ROLE,
    )

    review = _seed_open_review_with_trusted_package(creator_user_id=int(admin_a["id"]))
    review_id = int(review["id"])
    job_id = int(review["job_id"])

    token_a = _login(client, email="admin.dual.a@example.com", password="StrongPass!123")
    token_b = _login(client, email="admin.dual.b@example.com", password="StrongPass!123")

    level_1 = client.post(
        f"/api/admin/reviews/{review_id}/approve-level-1",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"notes": "Level-1 approval complete."},
    )
    assert level_1.status_code == 200
    assert level_1.json()["approval_state"] == "PENDING_APPROVAL_2"

    same_admin_level_2 = client.post(
        f"/api/admin/reviews/{review_id}/approve-level-2",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"action": "ACCEPT", "reason": "Chosen candidate approved.", "summary": ""},
    )
    assert same_admin_level_2.status_code == 409
    assert same_admin_level_2.json()["detail"]["error_code"] == "SEPARATION_OF_DUTIES_VIOLATION"

    level_2 = client.post(
        f"/api/admin/reviews/{review_id}/approve-level-2",
        headers={"Authorization": f"Bearer {token_b}"},
        json={"action": "ACCEPT", "reason": "Chosen candidate approved.", "summary": ""},
    )
    assert level_2.status_code == 200
    payload = level_2.json()
    assert payload["approval_state"] == "APPROVED_FINAL"
    assert payload["job"]["id"] == job_id
    assert payload["job"]["closed_at"]
    provenance = payload["final_decision"]["provenance"]
    assert provenance["decision_delta"]["original_action"] == "ESCALATE"
    assert provenance["decision_delta"]["final_action"] == "ACCEPT"
    assert provenance["decision_delta"]["changed"] is True
    assert [item["level"] for item in provenance["review_approvals"]] == [1, 2]
    assert {item["action_type"] for item in provenance["reviewer_actions"]} >= {
        "APPROVAL_LEVEL_1",
        "APPROVAL_LEVEL_2",
        "FINALIZE",
    }
    dual_approval = next(item for item in provenance["reviewer_obligations"] if item["code"] == "DUAL_APPROVAL_CHECK")
    assert dual_approval["status"] == "completed"

    applications = client.get(
        f"/api/admin/jobs/{job_id}/applications",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert applications.status_code == 200
    statuses = {item["candidate_id"]: item["status"] for item in applications.json()["items"]}
    assert statuses["cand_dual_selected"] == "ADVANCED"
    assert statuses["cand_dual_other"] == "REJECTED"
