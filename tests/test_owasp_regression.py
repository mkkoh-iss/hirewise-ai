"""Security regression tests aligned to OWASP-focused hardening."""
from __future__ import annotations

from urllib.parse import quote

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


def test_destructive_endpoints_require_auth_and_ui_requires_csrf(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Auth Guard Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )

    api_key = "a" * 24
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", api_key)

    client = TestClient(orchestrator_app.app)

    denied = client.delete(f"/api/jobs/{job['id']}")
    assert denied.status_code == 401

    allowed = client.delete(
        f"/api/jobs/{job['id']}",
        headers={"X-API-Key": api_key},
    )
    assert allowed.status_code == 204

    # CSRF guard for UI mutating actions remains enforced.
    job_ui = orchestrator_db.create_job(
        title="CSRF Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    load = client.get("/ui", headers={"X-API-Key": api_key})
    assert load.status_code == 200

    csrf_fail = client.post(
        "/ui/jobs/archive",
        headers={"X-API-Key": api_key},
        data={"csrf_token": "invalid-token", "job_id": str(job_ui["id"])},
    )
    assert csrf_fail.status_code == 200
    assert "Invalid CSRF token" in csrf_fail.text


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
