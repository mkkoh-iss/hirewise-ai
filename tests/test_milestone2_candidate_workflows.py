"""Milestone 2 (R3, R4, R6) candidate workflow tests."""
from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from services.orchestrator.auth import hash_password, normalize_email, validate_password_strength


def _configure_candidate_workflow_auth(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "m" * 32)
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "AUTH_REGISTER_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "AUTH_TOKEN_PEPPER", "")
    monkeypatch.setattr(orchestrator_app, "AUTO_REVIEW_MAX_OPEN_JOBS", 50)
    monkeypatch.setattr(orchestrator_app, "AUTO_REVIEW_MIN_MANDATORY_RATIO", 0.5)
    monkeypatch.setattr(orchestrator_app, "AUTO_REVIEW_MIN_SCORE", 0.35)
    orchestrator_db.init_db()


def _register_user(client: TestClient, *, email: str, password: str, role: str) -> None:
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


def _seed_job(title: str, mandatory: list[str], preferred: list[str]) -> dict:
    return orchestrator_db.create_job(
        title=title,
        description=f"{title} description",
        mandatory_skills=mandatory,
        preferred_skills=preferred,
        structured_requirements={
            "mandatory_skills": mandatory,
            "preferred_skills": preferred,
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )


def test_candidate_jobs_and_duplicate_apply_rejection(monkeypatch, tmp_path):
    _configure_candidate_workflow_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _register_user(client, email="admin.m2@example.com", password="StrongPass!123", role="ADMIN")
    _register_user(client, email="candidate.m2@example.com", password="StrongPass!123", role="CANDIDATE")
    candidate_token = _login_user(
        client,
        email="candidate.m2@example.com",
        password="StrongPass!123",
    )["access_token"]

    first_job = _seed_job("Backend Engineer", ["Python"], ["FastAPI"])
    second_job = _seed_job("Data Engineer", ["SQL"], ["dbt"])

    open_jobs = client.get(
        "/api/candidate/jobs?page=1&page_size=10",
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert open_jobs.status_code == 200
    assert open_jobs.json()["total"] == 2

    first_apply = client.post(
        "/api/candidate/applications",
        json={"job_id": first_job["id"]},
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert first_apply.status_code == 200
    assert first_apply.json()["application"]["mode"] == "MANUAL"

    duplicate_apply = client.post(
        "/api/candidate/applications",
        json={"job_id": first_job["id"]},
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert duplicate_apply.status_code == 409
    assert duplicate_apply.json()["detail"]["error_code"] == "APPLICATION_EXISTS"

    second_apply = client.post(
        "/api/candidate/applications",
        json={"job_id": second_job["id"]},
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert second_apply.status_code == 200

    refreshed_jobs = client.get(
        "/api/candidate/jobs?page=1&page_size=10",
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert refreshed_jobs.status_code == 200
    by_id = {item["id"]: item for item in refreshed_jobs.json()["items"]}
    assert by_id[first_job["id"]]["has_applied"] is True
    assert by_id[second_job["id"]]["has_applied"] is True


def test_candidate_auto_review_accept_all_and_single_decision(monkeypatch, tmp_path):
    _configure_candidate_workflow_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _register_user(client, email="candidate.auto.accept@example.com", password="StrongPass!123", role="CANDIDATE")
    login_payload = _login_user(
        client,
        email="candidate.auto.accept@example.com",
        password="StrongPass!123",
    )
    candidate_token = login_payload["access_token"]
    me_payload = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {candidate_token}"},
    ).json()
    candidate_id = f"cand_user_{me_payload['user']['id']}"

    _seed_job("Python Platform Engineer", ["Python"], ["FastAPI"])
    _seed_job("Go Platform Engineer", ["Go"], ["Kubernetes"])

    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Senior Python engineer building FastAPI services"},
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert auto_run.status_code == 200
    auto_payload = auto_run.json()
    assert auto_payload["status"] == "PENDING_DECISION"
    assert auto_payload["suggestion_count"] == 2
    assert auto_payload["apply_suggestion_count"] >= 1

    run_id = int(auto_payload["run_id"])
    decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision",
        json={"decision": "ACCEPT_ALL"},
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert decision.status_code == 200
    decision_payload = decision.json()
    assert decision_payload["status"] == "ACCEPTED_ALL"
    assert decision_payload["created_application_count"] >= 1

    duplicate_decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision",
        json={"decision": "REJECT_ALL"},
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert duplicate_decision.status_code == 409
    assert duplicate_decision.json()["detail"]["error_code"] == "AUTO_REVIEW_ALREADY_DECIDED"

    auto_apps = client.get(
        "/api/candidate/applications?mode=AUTO",
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert auto_apps.status_code == 200
    assert auto_apps.json()["total"] == decision_payload["created_application_count"]

    resume_entry = orchestrator_db.get_resume_pool_entry(candidate_id)
    assert resume_entry is not None
    assert resume_entry["status"] == "CONSUMED"


def test_candidate_auto_review_reject_returns_resume_to_pool(monkeypatch, tmp_path):
    _configure_candidate_workflow_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _register_user(client, email="candidate.auto.reject@example.com", password="StrongPass!123", role="CANDIDATE")
    login_payload = _login_user(
        client,
        email="candidate.auto.reject@example.com",
        password="StrongPass!123",
    )
    candidate_token = login_payload["access_token"]
    me_payload = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {candidate_token}"},
    ).json()
    candidate_id = f"cand_user_{me_payload['user']['id']}"

    _seed_job("Analytics Engineer", ["SQL"], ["Python"])

    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Analyst with SQL and Python"},
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert auto_run.status_code == 200
    run_id = int(auto_run.json()["run_id"])

    decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision",
        json={"decision": "REJECT_ALL"},
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert decision.status_code == 200
    decision_payload = decision.json()
    assert decision_payload["status"] == "REJECTED_ALL"
    assert decision_payload["created_application_count"] == 0

    applications = client.get(
        "/api/candidate/applications",
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert applications.status_code == 200
    assert applications.json()["total"] == 0

    resume_entry = orchestrator_db.get_resume_pool_entry(candidate_id)
    assert resume_entry is not None
    assert resume_entry["status"] == "RETURNED_TO_POOL"


def test_candidate_application_filters_and_parity_gate(monkeypatch, tmp_path):
    _configure_candidate_workflow_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _register_user(client, email="admin.m2.parity@example.com", password="StrongPass!123", role="ADMIN")
    _register_user(client, email="candidate.a@example.com", password="StrongPass!123", role="CANDIDATE")
    _register_user(client, email="candidate.b@example.com", password="StrongPass!123", role="CANDIDATE")

    admin_token = _login_user(
        client,
        email="admin.m2.parity@example.com",
        password="StrongPass!123",
    )["access_token"]
    candidate_a_token = _login_user(client, email="candidate.a@example.com", password="StrongPass!123")["access_token"]
    candidate_b_token = _login_user(client, email="candidate.b@example.com", password="StrongPass!123")["access_token"]

    first_job = _seed_job("Platform Engineer", ["Python"], [])
    second_job = _seed_job("Data Analyst", ["SQL"], [])

    apply_a = client.post(
        "/api/candidate/applications",
        json={"job_id": first_job["id"]},
        headers={"Authorization": f"Bearer {candidate_a_token}"},
    )
    assert apply_a.status_code == 200

    auto_run_a = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "SQL analyst with Python"},
        headers={"Authorization": f"Bearer {candidate_a_token}"},
    )
    assert auto_run_a.status_code == 200
    run_id_a = int(auto_run_a.json()["run_id"])
    auto_decision_a = client.post(
        f"/api/candidate/auto-review/{run_id_a}/decision",
        json={"decision": "ACCEPT_ALL"},
        headers={"Authorization": f"Bearer {candidate_a_token}"},
    )
    assert auto_decision_a.status_code == 200

    apply_b = client.post(
        "/api/candidate/applications",
        json={"job_id": second_job["id"]},
        headers={"Authorization": f"Bearer {candidate_b_token}"},
    )
    assert apply_b.status_code == 200

    candidate_a_manual = client.get(
        "/api/candidate/applications?mode=MANUAL",
        headers={"Authorization": f"Bearer {candidate_a_token}"},
    )
    assert candidate_a_manual.status_code == 200
    assert candidate_a_manual.json()["total"] == 1

    candidate_a_auto = client.get(
        "/api/candidate/applications?mode=AUTO",
        headers={"Authorization": f"Bearer {candidate_a_token}"},
    )
    assert candidate_a_auto.status_code == 200
    assert candidate_a_auto.json()["total"] >= 1

    candidate_b_apps = client.get(
        "/api/candidate/applications",
        headers={"Authorization": f"Bearer {candidate_b_token}"},
    )
    assert candidate_b_apps.status_code == 200
    assert candidate_b_apps.json()["total"] == 1
    assert candidate_b_apps.json()["items"][0]["job_id"] == second_job["id"]

    invalid_filter = client.get(
        "/api/candidate/applications?mode=NOT_A_MODE",
        headers={"Authorization": f"Bearer {candidate_a_token}"},
    )
    assert invalid_filter.status_code == 400
    assert invalid_filter.json()["detail"]["error_code"] == "APPLICATION_MODE_INVALID"

    parity_response = client.get(
        "/api/admin/parity/milestone-2",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert parity_response.status_code == 200
    parity_payload = parity_response.json()
    assert parity_payload["status"] == "pass"
    assert parity_payload["missing_total"] == 0
