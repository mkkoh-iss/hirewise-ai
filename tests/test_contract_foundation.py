"""Foundation contract tests for loginless mode."""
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
    assert login_page.status_code == 200
    assert "Account Login" in login_page.text

    register = client.post(
        "/api/auth/register",
        json={
            "email": "candidate.ui@example.com",
            "password": "StrongPass!123",
            "role": "CANDIDATE",
        },
    )
    assert register.status_code == 200

    csrf_cookie = client.cookies.get(orchestrator_app.CSRF_COOKIE_NAME)
    assert csrf_cookie

    login_submit = client.post(
        "/ui/login",
        data={
            "csrf_token": csrf_cookie,
            "email": "candidate.ui@example.com",
            "password": "StrongPass!123",
        },
        follow_redirects=False,
    )
    assert login_submit.status_code == 303
    assert login_submit.headers["location"] == "/ui/candidate/jobs"

    admin_page = client.get("/ui/admin")
    assert admin_page.status_code == 200
    assert "Decision Operations Dashboard" in admin_page.text

    admin_jobs_page = client.get("/ui/admin/jobs")
    assert admin_jobs_page.status_code == 200
    assert "Jobs Management" in admin_jobs_page.text

    admin_candidates_page = client.get("/ui/admin/candidates")
    assert admin_candidates_page.status_code == 200
    assert "Candidates Management" in admin_candidates_page.text

    candidate_page = client.get("/ui/candidate")
    assert candidate_page.status_code == 200
    assert "Candidate Portal" in candidate_page.text


def test_auth_endpoints_support_account_lifecycle(monkeypatch, tmp_path):
    _configure_loginless_foundation(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    register = client.post(
        "/api/auth/register",
        json={
            "email": "candidate.auth.lifecycle@example.com",
            "password": "StrongPass!123",
            "role": "CANDIDATE",
        },
    )
    assert register.status_code == 200
    assert register.json()["user"]["role"] == "CANDIDATE"

    login = client.post(
        "/api/auth/login",
        json={"email": "candidate.auth.lifecycle@example.com", "password": "StrongPass!123"},
    )
    assert login.status_code == 200
    session = login.json()["session"]
    access_token = session["access_token"]
    refresh_token = session["refresh_token"]
    assert access_token
    assert refresh_token

    auth_headers = {"Authorization": f"Bearer {access_token}"}
    me = client.get("/api/auth/me", headers=auth_headers)
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "candidate.auth.lifecycle@example.com"

    sessions = client.get("/api/auth/sessions", headers=auth_headers)
    assert sessions.status_code == 200
    assert sessions.json()["count"] >= 1

    refreshed = client.post("/api/auth/refresh", json={"refresh_token": refresh_token})
    assert refreshed.status_code == 200
    refreshed_session = refreshed.json()["session"]
    refreshed_headers = {"Authorization": f"Bearer {refreshed_session['access_token']}"}

    password_update = client.post(
        "/api/auth/password/update",
        headers=refreshed_headers,
        json={"current_password": "StrongPass!123", "new_password": "NewPassword!123"},
    )
    assert password_update.status_code == 200
    updated_session = password_update.json()["session"]
    assert updated_session["access_token"]

    logout = client.post(
        "/api/auth/logout",
        json={"refresh_token": updated_session["refresh_token"]},
    )
    assert logout.status_code == 200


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
    assert candidate_health.json()["candidate_id"].startswith("cand_")
    assert not candidate_health.json()["candidate_id"].startswith("cand_user_")


def test_candidate_me_returns_seeded_candidate_identity(monkeypatch, tmp_path):
    _configure_loginless_foundation(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    response = client.get("/api/candidate/me")
    assert response.status_code == 200
    payload = response.json()["user"]
    assert payload["role"] == "CANDIDATE"
    assert payload["email"] == orchestrator_app.LOGINLESS_CANDIDATE_EMAIL


def test_foundation_contract_gate_passes_for_registered_routes(monkeypatch, tmp_path):
    _configure_loginless_foundation(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    response = client.get("/api/admin/contracts/foundation")
    assert response.status_code == 200
    payload = response.json()
    assert payload["contract_group"] == "foundation"
    assert payload["status"] == "pass"
    assert payload["missing_total"] == 0

    alias_response = client.get("/api/admin/parity/milestone-1")
    assert alias_response.status_code == 200
    alias_payload = alias_response.json()
    assert alias_payload["deprecated"] is True
    assert alias_payload["canonical_path"] == "/api/admin/contracts/foundation"
