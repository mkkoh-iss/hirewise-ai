"""Admin operations contract tests in loginless mode."""
from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from services.orchestrator.auth import hash_password, normalize_email, validate_password_strength


class _NoopQueue:
    def enqueue(self, *_args, **_kwargs) -> None:
        return None


def _configure_admin_workflows(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: _NoopQueue())
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "local-dev-internal-token-0123456789")
    orchestrator_db.init_db()


def _seed_active_user(*, email: str, password: str, role: str) -> dict:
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
        user = orchestrator_db.get_user_by_email(normalized_email)
        assert user is not None
        return user


def _seed_open_review(*, suffix: str) -> dict:
    job = orchestrator_db.create_job(
        title=f"Admin Operations Job {suffix}",
        description="Role requiring fairness-aware review.",
        mandatory_skills=["Python"],
        preferred_skills=["FastAPI"],
        structured_requirements={
            "mandatory_skills": ["Python"],
            "preferred_skills": ["FastAPI"],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )
    candidate_id = f"cand_m3_{suffix}"
    orchestrator_db.create_candidate(candidate_id, "text", f"Resume {suffix}")
    screening = orchestrator_db.create_screening_job(job["id"], candidate_id)
    review = orchestrator_db.create_review_case_if_needed(
        screening["id"],
        {
            "action": "ESCALATE",
            "should_escalate": True,
            "score": 0.62,
            "candidate_id": candidate_id,
            "explanation": "Escalation required for human review calibration.",
            "reasoning_trace": {
                "fairness_review": {
                    "fairness_audit": {
                        "flags": ["requires_manual_review"],
                    }
                }
            },
        },
    )
    assert review is not None
    return review


def _seeded_admin_user() -> dict:
    admins = orchestrator_db.list_users_by_role(orchestrator_app.ADMIN_ROLE, active_only=True)
    assert admins
    by_email = {str(item["email"]): item for item in admins}
    return by_email[orchestrator_app.LOGINLESS_ADMIN_EMAIL]


def test_admin_assignment_and_finalize_flow_with_seeded_actor(monkeypatch, tmp_path):
    _configure_admin_workflows(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    seeded_admin = _seeded_admin_user()
    delegate_admin = _seed_active_user(
        email="admin.delegate@example.com",
        password="StrongPass!123",
        role=orchestrator_app.ADMIN_ROLE,
    )
    review = _seed_open_review(suffix="assign_finalize")
    review_id = int(review["id"])

    assign_response = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": int(delegate_admin["id"]), "note": "Delegate review to owner admin"},
    )
    assert assign_response.status_code == 200
    assigned_payload = assign_response.json()
    assert assigned_payload["assignment"]["assignee_user_id"] == int(delegate_admin["id"])
    assert assigned_payload["assignment"]["assigned_by_user_id"] == int(seeded_admin["id"])

    forbidden_finalize = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={"action": "ACCEPT", "reason": "Signals are sufficient for acceptance.", "summary": ""},
    )
    assert forbidden_finalize.status_code == 403
    assert forbidden_finalize.json()["detail"]["error_code"] == "REVIEW_ASSIGNMENT_FORBIDDEN"

    reassigned = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={
            "assignee_user_id": int(seeded_admin["id"]),
            "note": "Take ownership for final sign-off",
            "expected_assignment_updated_at": assigned_payload["assignment"]["updated_at"],
        },
    )
    assert reassigned.status_code == 200

    finalize_response = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={
            "action": "ACCEPT",
            "reason": "Signals are sufficient for acceptance after manual calibration.",
            "summary": "",
        },
    )
    assert finalize_response.status_code == 200
    finalized_payload = finalize_response.json()
    assert finalized_payload["status"] == "RESOLVED"
    assert finalized_payload["final_decision"]["final_action"] == "ACCEPT"
    assert finalized_payload["final_decision"]["final_reason"].startswith("Signals are sufficient")

    final_decisions = client.get(
        f"/api/admin/final-decisions?candidate_id={review['candidate_id']}&final_action=ACCEPT",
    )
    assert final_decisions.status_code == 200
    final_payload = final_decisions.json()
    assert final_payload["total"] == 1
    assert final_payload["items"][0]["review_id"] == review_id
    assert final_payload["items"][0]["final_action"] == "ACCEPT"


def test_admin_reassign_requires_assignment_version_token(monkeypatch, tmp_path):
    _configure_admin_workflows(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    seeded_admin = _seeded_admin_user()
    admin_two = _seed_active_user(
        email="admin.version.two@example.com",
        password="StrongPass!123",
        role=orchestrator_app.ADMIN_ROLE,
    )
    admin_three = _seed_active_user(
        email="admin.version.three@example.com",
        password="StrongPass!123",
        role=orchestrator_app.ADMIN_ROLE,
    )

    review = _seed_open_review(suffix="assignment_version")
    review_id = int(review["id"])

    initial_assign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": int(admin_two["id"]), "note": "Initial assignment"},
    )
    assert initial_assign.status_code == 200
    first_token = initial_assign.json()["assignment"]["updated_at"]

    missing_token_reassign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": int(admin_three["id"]), "note": "Missing version token"},
    )
    assert missing_token_reassign.status_code == 409
    assert missing_token_reassign.json()["detail"]["error_code"] == "ASSIGNMENT_VERSION_REQUIRED"

    valid_reassign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={
            "assignee_user_id": int(seeded_admin["id"]),
            "note": "Reassign with matching token",
            "expected_assignment_updated_at": first_token,
        },
    )
    assert valid_reassign.status_code == 200

    stale_token_reassign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={
            "assignee_user_id": int(admin_three["id"]),
            "note": "Reassign with stale token should fail",
            "expected_assignment_updated_at": first_token,
        },
    )
    assert stale_token_reassign.status_code == 409
    assert stale_token_reassign.json()["detail"]["error_code"] == "ASSIGNMENT_CONFLICT"


def test_admin_batch_screening_and_bulk_assignment(monkeypatch, tmp_path):
    _configure_admin_workflows(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    seeded_admin = _seeded_admin_user()
    secondary_admin = _seed_active_user(
        email="admin.bulk.owner@example.com",
        password="StrongPass!123",
        role=orchestrator_app.ADMIN_ROLE,
    )
    job = orchestrator_db.create_job(
        title="Batch Screening Job",
        description="Batch screening validation",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": []},
    )
    candidate_ids = ["cand_bulk_1", "cand_bulk_2"]
    for candidate_id in candidate_ids:
        orchestrator_db.create_candidate(candidate_id, "text", f"Resume {candidate_id}")

    by_job = client.post(
        f"/api/admin/jobs/{job['id']}/screenings/batch",
        json={"candidate_ids": candidate_ids},
    )
    assert by_job.status_code == 200
    assert by_job.json()["count"] == len(candidate_ids)

    by_candidate = client.post(
        f"/api/admin/candidates/{candidate_ids[0]}/screenings/batch",
        json={"job_ids": [job["id"]]},
    )
    assert by_candidate.status_code == 200
    assert by_candidate.json()["count"] == 1

    review_a = _seed_open_review(suffix="bulk_assign_a")
    review_b = _seed_open_review(suffix="bulk_assign_b")
    bulk_assign = client.post(
        "/api/admin/reviews/assign-bulk",
        json={
            "review_ids": [int(review_a["id"]), int(review_b["id"])],
            "assignee_user_id": int(secondary_admin["id"]),
            "note": "Bulk assign",
        },
    )
    assert bulk_assign.status_code == 200
    assert bulk_assign.json()["count"] == 2
    for item in bulk_assign.json()["items"]:
        assert item["assignment"]["assigned_by_user_id"] == int(seeded_admin["id"])
        assert item["assignment"]["assignee_user_id"] == int(secondary_admin["id"])


def test_admin_operations_contract_gate_passes(monkeypatch, tmp_path):
    _configure_admin_workflows(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    response = client.get("/api/admin/contracts/admin-operations")
    assert response.status_code == 200
    payload = response.json()
    assert payload["contract_group"] == "admin-operations"
    assert payload["status"] == "pass"
    assert payload["missing_total"] == 0

    alias_response = client.get("/api/admin/parity/milestone-3")
    assert alias_response.status_code == 200
    alias_payload = alias_response.json()
    assert alias_payload["deprecated"] is True
    assert alias_payload["canonical_path"] == "/api/admin/contracts/admin-operations"
