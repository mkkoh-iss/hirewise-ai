"""Milestone 1 (R0-R2) foundation tests."""
from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from services.orchestrator.auth import hash_password, normalize_email, validate_password_strength


def _configure_foundation_auth(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "m" * 32)
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "AUTH_REGISTER_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "AUTH_TOKEN_PEPPER", "")
    orchestrator_db.init_db()


def _register_user(client: TestClient, *, email: str, password: str, role: str) -> None:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "role": role},
    )
    assert response.status_code == 200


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


def test_public_register_rejects_admin_role(monkeypatch, tmp_path):
    _configure_foundation_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    denied = client.post(
        "/api/auth/register",
        json={"email": "admin.denied@example.com", "password": "StrongPass!123", "role": "ADMIN"},
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["error_code"] == "ROLE_FORBIDDEN"

    allowed = client.post(
        "/api/auth/register",
        json={"email": "candidate.allowed@example.com", "password": "StrongPass!123", "role": "CANDIDATE"},
    )
    assert allowed.status_code == 200
    assert allowed.json()["user"]["role"] == "CANDIDATE"


def test_auth_lifecycle_register_login_refresh_logout(monkeypatch, tmp_path):
    _configure_foundation_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    email = "admin.foundation@example.com"
    password = "StrongPass!123"
    _create_user(email=email, password=password, role="ADMIN")

    login_payload = _login_user(client, email=email, password=password)
    access_token = login_payload["access_token"]
    refresh_token = login_payload["refresh_token"]

    me_response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert me_response.status_code == 200
    assert me_response.json()["user"]["role"] == "ADMIN"

    refresh_response = client.post(
        "/api/auth/refresh",
        json={"refresh_token": refresh_token},
    )
    assert refresh_response.status_code == 200
    refreshed = refresh_response.json()
    new_access_token = refreshed["access_token"]
    new_refresh_token = refreshed["refresh_token"]

    old_access_response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert old_access_response.status_code == 401

    new_access_response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {new_access_token}"},
    )
    assert new_access_response.status_code == 200

    old_refresh_response = client.post(
        "/api/auth/refresh",
        json={"refresh_token": refresh_token},
    )
    assert old_refresh_response.status_code == 401

    logout_response = client.post(
        "/api/auth/logout",
        json={"refresh_token": new_refresh_token},
    )
    assert logout_response.status_code == 200
    assert logout_response.json()["revoked_sessions"] == 1

    revoked_access_response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {new_access_token}"},
    )
    assert revoked_access_response.status_code == 401


def test_role_guard_blocks_cross_role_access(monkeypatch, tmp_path):
    _configure_foundation_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    admin_email = "admin.role@example.com"
    candidate_email = "candidate.role@example.com"
    password = "StrongPass!123"

    _create_user(email=admin_email, password=password, role="ADMIN")
    _register_user(client, email=candidate_email, password=password, role="CANDIDATE")

    admin_token = _login_user(client, email=admin_email, password=password)["access_token"]
    candidate_token = _login_user(client, email=candidate_email, password=password)["access_token"]

    admin_ok = client.get(
        "/api/admin/health",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_ok.status_code == 200

    candidate_denied_admin = client.get(
        "/api/admin/health",
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert candidate_denied_admin.status_code == 403

    candidate_ok = client.get(
        "/api/candidate/health",
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert candidate_ok.status_code == 200

    admin_denied_candidate = client.get(
        "/api/candidate/health",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_denied_candidate.status_code == 403


def test_ui_split_portals_require_role_specific_sessions(monkeypatch, tmp_path):
    _configure_foundation_auth(monkeypatch, tmp_path)
    monkeypatch.setattr(orchestrator_app, "UI_ACCOUNT_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)

    client = TestClient(orchestrator_app.app)

    _register_user(
        client,
        email="candidate.ui@example.com",
        password="StrongPass!123",
        role="CANDIDATE",
    )

    login_page = client.get("/ui/login")
    assert login_page.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    login_submit = client.post(
        "/ui/login",
        data={
            "csrf_token": csrf_token,
            "email": "candidate.ui@example.com",
            "password": "StrongPass!123",
        },
        follow_redirects=False,
    )
    assert login_submit.status_code == 303
    assert login_submit.headers["location"] == "/ui/candidate"

    candidate_page = client.get("/ui/candidate")
    assert candidate_page.status_code == 200
    assert "Candidate Portal" in candidate_page.text

    forbidden_admin = client.get("/ui/admin")
    assert forbidden_admin.status_code == 403


def test_ui_candidate_cannot_call_admin_mutation_routes(monkeypatch, tmp_path):
    _configure_foundation_auth(monkeypatch, tmp_path)
    monkeypatch.setattr(orchestrator_app, "UI_ACCOUNT_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)

    client = TestClient(orchestrator_app.app)
    _register_user(
        client,
        email="candidate.block@example.com",
        password="StrongPass!123",
        role="CANDIDATE",
    )

    login_page = client.get("/ui/login")
    assert login_page.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    login_submit = client.post(
        "/ui/login",
        data={
            "csrf_token": csrf_token,
            "email": "candidate.block@example.com",
            "password": "StrongPass!123",
        },
        follow_redirects=False,
    )
    assert login_submit.status_code == 303
    assert login_submit.headers["location"] == "/ui/candidate"

    blocked = client.post(
        "/ui/jobs",
        data={
            "csrf_token": csrf_token,
            "title": "Blocked Candidate Job",
            "description": "Should not create",
            "mandatory_skills": "",
            "preferred_skills": "",
        },
    )
    assert blocked.status_code == 403


def test_login_lockout_after_repeated_failures(monkeypatch, tmp_path):
    _configure_foundation_auth(monkeypatch, tmp_path)
    monkeypatch.setattr(orchestrator_app, "AUTH_MAX_FAILED_LOGINS", 2)
    monkeypatch.setattr(orchestrator_app, "AUTH_LOCKOUT_SECONDS", 300)
    client = TestClient(orchestrator_app.app)

    _create_user(email="lockout.user@example.com", password="StrongPass!123", role="ADMIN")

    wrong_1 = client.post(
        "/api/auth/login",
        json={"email": "lockout.user@example.com", "password": "WrongPass!123"},
    )
    assert wrong_1.status_code == 401

    wrong_2 = client.post(
        "/api/auth/login",
        json={"email": "lockout.user@example.com", "password": "WrongPass!123"},
    )
    assert wrong_2.status_code == 401

    locked = client.post(
        "/api/auth/login",
        json={"email": "lockout.user@example.com", "password": "StrongPass!123"},
    )
    assert locked.status_code == 429


def test_session_management_list_and_revoke(monkeypatch, tmp_path):
    _configure_foundation_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    email = "sessions.user@example.com"
    password = "StrongPass!123"
    _create_user(email=email, password=password, role="ADMIN")

    first_session = _login_user(client, email=email, password=password)
    second_session = _login_user(client, email=email, password=password)

    first_access_token = first_session["access_token"]
    second_access_token = second_session["access_token"]
    second_session_id = second_session["session_id"]

    list_response = client.get(
        "/api/auth/sessions",
        headers={"Authorization": f"Bearer {first_access_token}"},
    )
    assert list_response.status_code == 200
    listed = list_response.json()["items"]
    assert any(item["id"] == second_session_id for item in listed)

    revoke_response = client.post(
        f"/api/auth/sessions/{second_session_id}/revoke",
        headers={"Authorization": f"Bearer {first_access_token}"},
    )
    assert revoke_response.status_code == 200
    assert revoke_response.json()["session"]["revoked_at"] is not None

    revoked_session_access = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {second_access_token}"},
    )
    assert revoked_session_access.status_code == 401


def test_password_update_rotates_current_session(monkeypatch, tmp_path):
    _configure_foundation_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    email = "password.rotate@example.com"
    old_password = "StrongPass!123"
    new_password = "EvenStronger!456"
    _create_user(email=email, password=old_password, role="ADMIN")

    login_payload = _login_user(client, email=email, password=old_password)
    old_access_token = login_payload["access_token"]

    update_response = client.post(
        "/api/auth/password/update",
        json={
            "current_password": old_password,
            "new_password": new_password,
            "revoke_other_sessions": True,
        },
        headers={"Authorization": f"Bearer {old_access_token}"},
    )
    assert update_response.status_code == 200
    updated = update_response.json()
    assert updated["session"]["access_token"]

    old_access_me = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {old_access_token}"},
    )
    assert old_access_me.status_code == 401

    old_password_login = client.post(
        "/api/auth/login",
        json={"email": email, "password": old_password},
    )
    assert old_password_login.status_code == 401

    new_password_login = client.post(
        "/api/auth/login",
        json={"email": email, "password": new_password},
    )
    assert new_password_login.status_code == 200


def test_milestone_1_parity_gate_passes_for_registered_routes(monkeypatch, tmp_path):
    _configure_foundation_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.parity@example.com", password="StrongPass!123", role="ADMIN")
    admin_token = _login_user(
        client,
        email="admin.parity@example.com",
        password="StrongPass!123",
    )["access_token"]

    parity_response = client.get(
        "/api/admin/parity/milestone-1",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert parity_response.status_code == 200
    payload = parity_response.json()
    assert payload["status"] == "pass"
    assert payload["missing_total"] == 0
