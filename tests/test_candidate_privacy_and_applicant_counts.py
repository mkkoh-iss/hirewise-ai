"""Candidate privacy and applicant-count behavior tests."""
from __future__ import annotations

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _configure(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    orchestrator_db.init_db()


def test_candidate_jobs_include_applicant_counts_without_identity_leak(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    job = orchestrator_db.create_job(
        title="Privacy Applicant Count Job",
        description="Job for applicant count checks.",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": []},
    )

    candidate_me = client.get("/api/candidate/me")
    assert candidate_me.status_code == 200
    candidate_health = client.get("/api/candidate/health")
    assert candidate_health.status_code == 200
    own_candidate_id = candidate_health.json()["candidate_id"]

    apply_response = client.post("/api/candidate/applications", json={"job_id": int(job["id"])})
    assert apply_response.status_code == 200

    other_candidate_id = "cand_privacy_other"
    orchestrator_db.create_candidate(other_candidate_id, "text", "Other candidate")
    orchestrator_db.create_application(
        candidate_id=other_candidate_id,
        job_id=int(job["id"]),
        mode="MANUAL",
        status="SUBMITTED",
    )

    candidate_jobs = client.get("/api/candidate/jobs?page=1&page_size=10")
    assert candidate_jobs.status_code == 200
    by_id = {item["id"]: item for item in candidate_jobs.json()["items"]}
    assert by_id[int(job["id"])]["applicant_count"] == 2

    candidate_apps = client.get("/api/candidate/applications?page=1&page_size=10")
    assert candidate_apps.status_code == 200
    assert candidate_apps.json()["total"] == 1
    assert candidate_apps.json()["items"][0]["candidate_id"] == own_candidate_id

    admin_apps = client.get(f"/api/admin/jobs/{int(job['id'])}/applications?page=1&page_size=10")
    assert admin_apps.status_code == 200
    assert admin_apps.json()["total"] == 2
    visible_candidate_ids = {item["candidate_id"] for item in admin_apps.json()["items"]}
    assert own_candidate_id in visible_candidate_ids
    assert other_candidate_id in visible_candidate_ids
