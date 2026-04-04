"""Security regression tests aligned to OWASP-focused hardening."""
from __future__ import annotations

import base64
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def test_injection_style_candidate_ids_are_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    orchestrator_db.create_candidate("cand_safe", "text", "Resume")

    client = TestClient(orchestrator_app.app)
    injected_candidate_id = quote("cand_safe' OR 1=1 --", safe="")

    response = client.delete(f"/api/candidates/{injected_candidate_id}/purge")
    assert response.status_code == 400
    assert response.json()["detail"]["error_code"] == "CANDIDATE_ID_INVALID"

    safe_lookup = client.get("/api/candidates/cand_safe")
    assert safe_lookup.status_code == 200


def test_unknown_json_fields_rejected_on_mutating_endpoints(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Strict Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_strict_owasp", "text", "Resume")

    client = TestClient(orchestrator_app.app)

    bad_job = client.post(
        "/api/jobs",
        json={
            "title": "Backend Engineer",
            "description": "Desc",
            "mandatory_skills": [],
            "preferred_skills": [],
            "unexpected": "field",
        },
    )
    assert bad_job.status_code == 422

    bad_batch = client.post(
        "/api/screenings/batch",
        json={
            "job_id": job["id"],
            "candidate_ids": ["cand_strict_owasp"],
            "unexpected": True,
        },
    )
    assert bad_batch.status_code == 422


def test_local_loginless_mode_allows_destructive_api_access_and_ui_requires_csrf(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app, "LOGINLESS_MODE_ENABLED", True)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Auth Guard Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )

    client = TestClient(orchestrator_app.app)
    allowed = client.delete(f"/api/jobs/{job['id']}")
    assert allowed.status_code == 204

    # CSRF guard for UI mutating actions remains enforced.
    job_ui = orchestrator_db.create_job(
        title="CSRF Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    load = client.get("/ui")
    assert load.status_code == 200

    csrf_fail = client.post(
        "/ui/jobs/archive",
        data={"csrf_token": "invalid-token", "job_id": str(job_ui["id"])},
    )
    assert csrf_fail.status_code == 200
    assert "Invalid CSRF token" in csrf_fail.text


def test_destructive_api_access_requires_auth_when_loginless_and_account_auth_are_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "LOGINLESS_MODE_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Denied Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )

    client = TestClient(orchestrator_app.app)
    denied = client.delete(f"/api/jobs/{job['id']}")
    assert denied.status_code == 401
    assert denied.json()["detail"]["error_code"] == "UNAUTHORIZED"


def test_break_glass_api_key_is_scoped_to_admin_routes(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "LOGINLESS_MODE_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "local-break-glass-key-0123456789")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    headers = {"X-API-Key": "local-break-glass-key-0123456789"}

    admin_health = client.get("/api/admin/health", headers=headers)
    assert admin_health.status_code == 200

    candidate_health = client.get("/api/candidate/health", headers=headers)
    assert candidate_health.status_code == 401
    assert candidate_health.json()["detail"]["error_code"] == "UNAUTHORIZED"


def test_break_glass_basic_auth_is_scoped_to_admin_ui(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "LOGINLESS_MODE_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_USERNAME", "admin")
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_PASSWORD", "local-ui-break-glass-pass")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    token = base64.b64encode(b"admin:local-ui-break-glass-pass").decode("ascii")
    headers = {"Authorization": f"Basic {token}"}
    client = TestClient(orchestrator_app.app)

    admin_page = client.get("/ui/admin", headers=headers, follow_redirects=False)
    assert admin_page.status_code == 200

    candidate_page = client.get("/ui/candidate", headers=headers, follow_redirects=False)
    assert candidate_page.status_code in {303, 401}
    if candidate_page.status_code == 303:
        assert candidate_page.headers["location"] == "/ui/login"


def test_loginless_mode_is_rejected_outside_local_and_test(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "APP_ENV", "production")
    monkeypatch.setattr(orchestrator_app, "LOGINLESS_MODE_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", True)
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "local-dev-internal-token-0123456789")

    with pytest.raises(RuntimeError, match="LOGINLESS_MODE_ENABLED is only allowed for local/test environments"):
        orchestrator_app._validate_security_config()


def test_oversized_batch_payload_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Oversized Batch Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )

    candidate_ids = [f"cand_oversized_{idx}" for idx in range(26)]

    client = TestClient(orchestrator_app.app)
    response = client.post(
        "/api/screenings/batch",
        json={"job_id": job["id"], "candidate_ids": candidate_ids},
    )
    assert response.status_code == 422
