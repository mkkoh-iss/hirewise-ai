"""Milestone 3 (R5, R7, R8, R10) admin operation tests."""
from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from services.orchestrator.auth import hash_password, normalize_email, validate_password_strength


class _FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[object, tuple[object, ...]]] = []

    def enqueue(self, fn, *args):  # noqa: ANN001
        self.jobs.append((fn, args))
        return {"queued": True}


def _configure_admin_workflow_auth(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "m" * 32)
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "AUTH_REGISTER_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "AUTH_TOKEN_PEPPER", "")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()


def _create_user(*, email: str, password: str, role: str) -> None:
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
        orchestrator_db.create_user(
            email=normalized_email,
            role=role,
            password_hash=digest.digest,
            password_salt=digest.salt,
        )
    except sqlite3.IntegrityError:
        pass


def _login_user(client: TestClient, *, email: str, password: str) -> dict:
    response = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200
    return response.json()


def _seed_open_review(*, suffix: str) -> dict:
    job = orchestrator_db.create_job(
        title=f"Milestone 3 Job {suffix}",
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


def test_admin_review_assignment_and_finalize_require_assignment_owner(monkeypatch, tmp_path):
    _configure_admin_workflow_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.one@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.two@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="candidate.viewer@example.com", password="StrongPass!123", role="CANDIDATE")

    admin_one_login = _login_user(client, email="admin.one@example.com", password="StrongPass!123")
    admin_two_login = _login_user(client, email="admin.two@example.com", password="StrongPass!123")
    candidate_login = _login_user(client, email="candidate.viewer@example.com", password="StrongPass!123")

    admin_one_token = admin_one_login["access_token"]
    admin_two_token = admin_two_login["access_token"]
    candidate_token = candidate_login["access_token"]

    admin_one_user_id = int(client.get("/api/auth/me", headers={"Authorization": f"Bearer {admin_one_token}"}).json()["user"]["id"])
    admin_two_user_id = int(client.get("/api/auth/me", headers={"Authorization": f"Bearer {admin_two_token}"}).json()["user"]["id"])
    candidate_user_id = int(client.get("/api/auth/me", headers={"Authorization": f"Bearer {candidate_token}"}).json()["user"]["id"])

    review = _seed_open_review(suffix="assign_finalize")
    review_id = int(review["id"])

    forbidden_role_assign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": candidate_user_id, "note": "Should fail"},
        headers={"Authorization": f"Bearer {admin_one_token}"},
    )
    assert forbidden_role_assign.status_code == 403
    assert forbidden_role_assign.json()["detail"]["error_code"] == "ASSIGNEE_ROLE_INVALID"

    candidate_forbidden = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": admin_two_user_id, "note": "Unauthorized"},
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert candidate_forbidden.status_code == 403

    assign_response = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": admin_two_user_id, "note": "Delegate review to owner admin"},
        headers={"Authorization": f"Bearer {admin_one_token}"},
    )
    assert assign_response.status_code == 200
    assigned_payload = assign_response.json()
    assert assigned_payload["assignment"]["assignee_user_id"] == admin_two_user_id
    assert assigned_payload["assignment"]["assigned_by_user_id"] == admin_one_user_id
    assert assigned_payload["events"][0]["action"] in {"ASSIGNED", "REASSIGNED"}

    unassigned_finalize = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={"action": "ACCEPT", "reason": "   ", "summary": ""},
        headers={"Authorization": f"Bearer {admin_one_token}"},
    )
    assert unassigned_finalize.status_code == 403
    assert unassigned_finalize.json()["detail"]["error_code"] == "REVIEW_ASSIGNMENT_FORBIDDEN"

    empty_reason_finalize = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={"action": "ACCEPT", "reason": "   ", "summary": ""},
        headers={"Authorization": f"Bearer {admin_two_token}"},
    )
    assert empty_reason_finalize.status_code == 400
    assert empty_reason_finalize.json()["detail"]["error_code"] == "FINAL_REASON_REQUIRED"

    finalize_response = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={
            "action": "ACCEPT",
            "reason": "Signals are sufficient for acceptance after manual calibration.",
            "summary": "",
        },
        headers={"Authorization": f"Bearer {admin_two_token}"},
    )
    assert finalize_response.status_code == 200
    finalized_payload = finalize_response.json()
    assert finalized_payload["status"] == "RESOLVED"
    assert finalized_payload["final_decision"]["final_action"] == "ACCEPT"
    assert finalized_payload["final_decision"]["final_reason"].startswith("Signals are sufficient")
    assert finalized_payload["final_decision"]["final_summary"]

    final_decisions = client.get(
        f"/api/admin/final-decisions?candidate_id={review['candidate_id']}&final_action=ACCEPT",
        headers={"Authorization": f"Bearer {admin_two_token}"},
    )
    assert final_decisions.status_code == 200
    final_payload = final_decisions.json()
    assert final_payload["total"] == 1
    assert final_payload["items"][0]["review_id"] == review_id
    assert final_payload["items"][0]["final_action"] == "ACCEPT"

    duplicate_finalize = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={"action": "REJECT", "reason": "Retry should fail", "summary": "retry"},
        headers={"Authorization": f"Bearer {admin_two_token}"},
    )
    assert duplicate_finalize.status_code == 409
    assert duplicate_finalize.json()["detail"]["error_code"] == "REVIEW_ALREADY_RESOLVED"


def test_admin_reassign_requires_assignment_version_token(monkeypatch, tmp_path):
    _configure_admin_workflow_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.version.one@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.version.two@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.version.three@example.com", password="StrongPass!123", role="ADMIN")

    admin_one_token = _login_user(client, email="admin.version.one@example.com", password="StrongPass!123")["access_token"]
    admin_two_token = _login_user(client, email="admin.version.two@example.com", password="StrongPass!123")["access_token"]
    admin_three_token = _login_user(client, email="admin.version.three@example.com", password="StrongPass!123")["access_token"]

    admin_two_user_id = int(client.get("/api/auth/me", headers={"Authorization": f"Bearer {admin_two_token}"}).json()["user"]["id"])
    admin_three_user_id = int(client.get("/api/auth/me", headers={"Authorization": f"Bearer {admin_three_token}"}).json()["user"]["id"])

    review = _seed_open_review(suffix="assignment_version")
    review_id = int(review["id"])

    initial_assign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": admin_two_user_id, "note": "Initial assignment"},
        headers={"Authorization": f"Bearer {admin_one_token}"},
    )
    assert initial_assign.status_code == 200
    initial_assignment = initial_assign.json()["assignment"]
    first_token = initial_assignment["updated_at"]

    missing_token_reassign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": admin_three_user_id, "note": "Reassign without version"},
        headers={"Authorization": f"Bearer {admin_one_token}"},
    )
    assert missing_token_reassign.status_code == 409
    assert missing_token_reassign.json()["detail"]["error_code"] == "ASSIGNMENT_VERSION_REQUIRED"

    valid_reassign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={
            "assignee_user_id": admin_three_user_id,
            "note": "Reassign with matching token",
            "expected_assignment_updated_at": first_token,
        },
        headers={"Authorization": f"Bearer {admin_one_token}"},
    )
    assert valid_reassign.status_code == 200
    assert valid_reassign.json()["assignment"]["assignee_user_id"] == admin_three_user_id

    stale_token_reassign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={
            "assignee_user_id": admin_two_user_id,
            "note": "Reassign with stale token should fail",
            "expected_assignment_updated_at": first_token,
        },
        headers={"Authorization": f"Bearer {admin_one_token}"},
    )
    assert stale_token_reassign.status_code == 409
    assert stale_token_reassign.json()["detail"]["error_code"] == "ASSIGNMENT_CONFLICT"


def test_admin_batch_endpoints_for_job_and_candidate(monkeypatch, tmp_path):
    _configure_admin_workflow_auth(monkeypatch, tmp_path)
    fake_queue = _FakeQueue()
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: fake_queue)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.batch@example.com", password="StrongPass!123", role="ADMIN")
    admin_token = _login_user(client, email="admin.batch@example.com", password="StrongPass!123")["access_token"]

    job_one = orchestrator_db.create_job(
        title="Batch Job One",
        description="Job one",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={
            "mandatory_skills": ["Python"],
            "preferred_skills": [],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )
    job_two = orchestrator_db.create_job(
        title="Batch Job Two",
        description="Job two",
        mandatory_skills=["SQL"],
        preferred_skills=[],
        structured_requirements={
            "mandatory_skills": ["SQL"],
            "preferred_skills": [],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )
    orchestrator_db.create_candidate("cand_m3_batch_a", "text", "Resume A")
    orchestrator_db.create_candidate("cand_m3_batch_b", "text", "Resume B")

    job_batch = client.post(
        f"/api/admin/jobs/{job_one['id']}/screenings/batch",
        json={
            "candidate_ids": ["cand_m3_batch_a", "cand_m3_batch_b"],
            "idempotency_key_prefix": "m3-job-batch",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert job_batch.status_code == 200
    job_batch_payload = job_batch.json()
    assert job_batch_payload["count"] == 2
    assert [item["candidate_id"] for item in job_batch_payload["items"]] == ["cand_m3_batch_a", "cand_m3_batch_b"]

    candidate_batch = client.post(
        "/api/admin/candidates/cand_m3_batch_a/screenings/batch",
        json={
            "job_ids": [job_one["id"], job_two["id"]],
            "idempotency_key_prefix": "m3-candidate-batch",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert candidate_batch.status_code == 200
    candidate_payload = candidate_batch.json()
    assert candidate_payload["count"] == 2
    assert all(item["candidate_id"] == "cand_m3_batch_a" for item in candidate_payload["items"])
    first_ids = [int(item["id"]) for item in candidate_payload["items"]]

    candidate_batch_retry = client.post(
        "/api/admin/candidates/cand_m3_batch_a/screenings/batch",
        json={
            "job_ids": [job_one["id"], job_two["id"]],
            "idempotency_key_prefix": "m3-candidate-batch",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert candidate_batch_retry.status_code == 200
    retry_ids = [int(item["id"]) for item in candidate_batch_retry.json()["items"]]
    assert retry_ids == first_ids


def test_admin_assignment_bulk_and_milestone3_parity(monkeypatch, tmp_path):
    _configure_admin_workflow_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.bulk.assigner@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.bulk.owner@example.com", password="StrongPass!123", role="ADMIN")

    assigner_token = _login_user(client, email="admin.bulk.assigner@example.com", password="StrongPass!123")["access_token"]
    owner_token = _login_user(client, email="admin.bulk.owner@example.com", password="StrongPass!123")["access_token"]
    owner_user_id = int(client.get("/api/auth/me", headers={"Authorization": f"Bearer {owner_token}"}).json()["user"]["id"])

    review_a = _seed_open_review(suffix="bulk_a")
    review_b = _seed_open_review(suffix="bulk_b")

    bulk_assign = client.post(
        "/api/admin/reviews/assign-bulk",
        json={
            "review_ids": [int(review_a["id"]), int(review_b["id"])],
            "assignee_user_id": owner_user_id,
            "note": "Assign both reviews for delegated handling",
        },
        headers={"Authorization": f"Bearer {assigner_token}"},
    )
    assert bulk_assign.status_code == 200
    payload = bulk_assign.json()
    assert payload["count"] == 2
    for item in payload["items"]:
        assert item["assignment"]["assignee_user_id"] == owner_user_id
        assert item["events"]

    parity = client.get(
        "/api/admin/parity/milestone-3",
        headers={"Authorization": f"Bearer {assigner_token}"},
    )
    assert parity.status_code == 200
    parity_payload = parity.json()
    assert parity_payload["status"] == "pass"
    assert parity_payload["missing_total"] == 0


def test_admin_final_decisions_filters(monkeypatch, tmp_path):
    _configure_admin_workflow_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.final.filters.a@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.final.filters.b@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="candidate.final.filters@example.com", password="StrongPass!123", role="CANDIDATE")

    admin_a_token = _login_user(client, email="admin.final.filters.a@example.com", password="StrongPass!123")["access_token"]
    admin_b_token = _login_user(client, email="admin.final.filters.b@example.com", password="StrongPass!123")["access_token"]
    candidate_token = _login_user(client, email="candidate.final.filters@example.com", password="StrongPass!123")["access_token"]

    admin_b_user_id = int(client.get("/api/auth/me", headers={"Authorization": f"Bearer {admin_b_token}"}).json()["user"]["id"])
    admin_b_email = client.get("/api/auth/me", headers={"Authorization": f"Bearer {admin_b_token}"}).json()["user"]["email"]

    review = _seed_open_review(suffix="final_filters")
    review_id = int(review["id"])

    assign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": admin_b_user_id, "note": "Assign for filtering test"},
        headers={"Authorization": f"Bearer {admin_a_token}"},
    )
    assert assign.status_code == 200

    finalize = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={
            "action": "REJECT",
            "reason": "Risk profile exceeded acceptance threshold.",
            "summary": "Manual rejection for policy alignment.",
        },
        headers={"Authorization": f"Bearer {admin_b_token}"},
    )
    assert finalize.status_code == 200
    decision = finalize.json()["final_decision"]

    by_job = client.get(
        f"/api/admin/final-decisions?job_id={decision['job_id']}&final_action=REJECT&decided_by_user_id={admin_b_user_id}",
        headers={"Authorization": f"Bearer {admin_a_token}"},
    )
    assert by_job.status_code == 200
    by_job_payload = by_job.json()
    assert by_job_payload["total"] == 1
    assert by_job_payload["items"][0]["review_id"] == review_id
    assert by_job_payload["items"][0]["decided_by_email"] == admin_b_email

    bad_date_range = client.get(
        "/api/admin/final-decisions?date_from=2026-02-16&date_to=2026-02-15",
        headers={"Authorization": f"Bearer {admin_a_token}"},
    )
    assert bad_date_range.status_code == 400
    assert bad_date_range.json()["detail"]["error_code"] == "FINAL_DECISION_DATE_RANGE_INVALID"

    candidate_forbidden = client.get(
        "/api/admin/final-decisions",
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert candidate_forbidden.status_code == 403
