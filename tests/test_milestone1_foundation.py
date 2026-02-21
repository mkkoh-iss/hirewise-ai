"""Milestone 1 (R0-R2) foundation tests for loginless mode."""
from __future__ import annotations

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _configure_loginless_foundation(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "local-dev-internal-token-0123456789")
    orchestrator_db.init_db()


def test_loginless_startup_seeds_admin_and_candidate_users(monkeypatch, tmp_path):
    _configure_loginless_foundation(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    health = client.get("/api/admin/health")
    assert health.status_code == 200

    admins = orchestrator_db.list_users_by_role(orchestrator_app.ADMIN_ROLE, active_only=True)
    candidates = orchestrator_db.list_users_by_role(orchestrator_app.CANDIDATE_ROLE, active_only=True)
    assert admins
    assert candidates
    assert any(user["email"] == orchestrator_app.LOGINLESS_ADMIN_EMAIL for user in admins)
    assert any(user["email"] == orchestrator_app.LOGINLESS_CANDIDATE_EMAIL for user in candidates)


def test_ui_login_redirects_and_split_portals_are_reachable(monkeypatch, tmp_path):
    _configure_loginless_foundation(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    login_page = client.get("/ui/login", follow_redirects=False)
    assert login_page.status_code == 303
    assert login_page.headers["location"] == "/ui/admin"

    login_submit = client.post(
        "/ui/login",
        data={
            "csrf_token": "ignored",
            "email": "candidate.ui@example.com",
            "password": "StrongPass!123",
        },
        follow_redirects=False,
    )
    assert login_submit.status_code == 303
    assert login_submit.headers["location"] == "/ui/admin"

    admin_page = client.get("/ui/admin")
    assert admin_page.status_code == 200
    assert "Recruitment Screening Console" in admin_page.text

    admin_jobs_page = client.get("/ui/admin/jobs")
    assert admin_jobs_page.status_code == 200
    assert "Jobs Management" in admin_jobs_page.text

    admin_candidates_page = client.get("/ui/admin/candidates")
    assert admin_candidates_page.status_code == 200
    assert "Candidates Management" in admin_candidates_page.text

    candidate_page = client.get("/ui/candidate")
    assert candidate_page.status_code == 200
    assert "Candidate Portal" in candidate_page.text


def test_auth_endpoints_are_deprecated_with_410(monkeypatch, tmp_path):
    _configure_loginless_foundation(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    endpoints = (
        ("post", "/api/auth/register", {"json": {"email": "a@b.com", "password": "StrongPass!123", "role": "CANDIDATE"}}),
        ("post", "/api/auth/login", {"json": {"email": "a@b.com", "password": "StrongPass!123"}}),
        ("post", "/api/auth/refresh", {"json": {"refresh_token": "t" * 40}}),
        ("post", "/api/auth/logout", {"json": {"refresh_token": "t" * 40}}),
        ("get", "/api/auth/me", {}),
        ("get", "/api/auth/sessions", {}),
        ("post", "/api/auth/sessions/demo/revoke", {}),
        (
            "post",
            "/api/auth/password/update",
            {"json": {"current_password": "old-password", "new_password": "NewPassword!123"}},
        ),
    )
    for method, path, kwargs in endpoints:
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 410
        detail = response.json()["detail"]
        assert detail["error_code"] == "AUTH_REMOVED"


def test_role_scoped_health_routes_use_loginless_principals(monkeypatch, tmp_path):
    _configure_loginless_foundation(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    admin_health = client.get("/api/admin/health")
    assert admin_health.status_code == 200
    assert admin_health.json()["role"] == "ADMIN"
    assert admin_health.json()["auth_source"] == "loginless"

    candidate_health = client.get("/api/candidate/health")
    assert candidate_health.status_code == 200
    assert candidate_health.json()["role"] == "CANDIDATE"
    assert candidate_health.json()["auth_source"] == "loginless"


def test_candidate_me_returns_seeded_candidate_identity(monkeypatch, tmp_path):
    _configure_loginless_foundation(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    response = client.get("/api/candidate/me")
    assert response.status_code == 200
    payload = response.json()["user"]
    assert payload["role"] == "CANDIDATE"
    assert payload["email"] == orchestrator_app.LOGINLESS_CANDIDATE_EMAIL


def test_milestone_1_parity_gate_passes_for_registered_routes(monkeypatch, tmp_path):
    _configure_loginless_foundation(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    parity_response = client.get("/api/admin/parity/milestone-1")
    assert parity_response.status_code == 200
    payload = parity_response.json()
    assert payload["status"] == "pass"
    assert payload["missing_total"] == 0
