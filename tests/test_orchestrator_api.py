"""Integration-style tests for orchestrator API endpoints."""
from __future__ import annotations

from io import BytesIO
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


async def _fake_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if url.endswith(":8001/run"):
        return {
            "structured_job_requirements": {
                "mandatory_skills": ["python"],
                "preferred_skills": ["docker"],
                "nice_to_have": [],
                "experience_level": "senior",
            }
        }
    if url.endswith(":8002/run"):
        return {
            "candidate_profile": {
                "candidate_id": payload.get("candidate_id", "c1"),
                "skills": ["python"],
                "experience_summary": "summary",
                "proficiency_levels": {"python": "senior"},
            }
        }
    if url.endswith(":8003/run"):
        return {
            "matching_score": {
                "score": 88.0,
                "reasoning": "reason",
                "evidence": [],
                "matched_skills": {"python": "mandatory"},
            }
        }
    if url.endswith(":8004/run"):
        return {
            "fairness_audit": {
                "is_fair": True,
                "flags": [],
                "bias_detected": False,
                "recommendation": "ACCEPT",
            }
        }
    if url.endswith(":8005/run"):
        return {"explanation": {"summary": "ok", "key_points": [], "evidence_citations": []}}
    if url.endswith(":8006/run"):
        return {"escalation_decision": {"action": "ACCEPT"}, "should_escalate": False}
    return {}


class _DummyQueue:
    def __init__(self) -> None:
        self.enqueued: list[tuple[Any, tuple[Any, ...]]] = []

    def enqueue(self, func: Any, *args: Any, **kwargs: Any) -> None:
        self.enqueued.append((func, args))


def test_api_job_candidate_match(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)

    client = TestClient(orchestrator_app.app)

    job_resp = client.post(
        "/api/jobs",
        json={
            "title": "Senior Python Developer",
            "description": "Must have Python",
            "mandatory_skills": [],
            "preferred_skills": [],
        },
    )
    assert job_resp.status_code == 200
    job_id = job_resp.json()["id"]

    cand_resp = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_001", "resume_text": "Python developer"},
    )
    assert cand_resp.status_code == 200

    match_resp = client.post(
        "/api/matches",
        json={"job_id": job_id, "candidate_id": "cand_001"},
    )
    assert match_resp.status_code == 200
    assert match_resp.json()["screening_result"]["action"] == "ACCEPT"


def test_api_job_validation_error(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/jobs",
        json={
            "title": " ",
            "description": "",
            "mandatory_skills": [],
            "preferred_skills": [],
        },
    )
    assert resp.status_code == 400


def test_api_candidate_missing_id(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.post("/api/candidates", data={"resume_text": "Python dev"})
    assert resp.status_code == 422


def test_api_candidate_duplicate(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    first = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_001", "resume_text": "Python dev"},
    )
    assert first.status_code == 200
    second = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_001", "resume_text": "Python dev"},
    )
    assert second.status_code == 409


def test_api_candidate_text_and_file(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_002", "resume_text": "Python dev"},
        files={"resume_file": ("resume.pdf", BytesIO(b"%PDF-1.4"), "application/pdf")},
    )
    assert resp.status_code == 400


def test_api_match_missing_job(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    cand = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_003", "resume_text": "Python dev"},
    )
    assert cand.status_code == 200

    resp = client.post("/api/matches", json={"job_id": 999, "candidate_id": "cand_003"})
    assert resp.status_code == 404


def test_api_match_missing_candidate(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)

    client = TestClient(orchestrator_app.app)
    job = client.post(
        "/api/jobs",
        json={
            "title": "Senior Python Developer",
            "description": "Must have Python",
            "mandatory_skills": [],
            "preferred_skills": [],
        },
    )
    assert job.status_code == 200
    job_id = job.json()["id"]

    resp = client.post("/api/matches", json={"job_id": job_id, "candidate_id": "nope"})
    assert resp.status_code == 404


def test_api_job_downstream_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _boom(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise RuntimeError("downstream")

    monkeypatch.setattr(orchestrator_app, "post_json", _boom)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/jobs",
        json={
            "title": "Senior Python Developer",
            "description": "Must have Python",
            "mandatory_skills": [],
            "preferred_skills": [],
        },
    )
    assert resp.status_code == 502


def test_api_match_downstream_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_004", "text", "Python dev")

    async def _boom(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise RuntimeError("downstream")

    monkeypatch.setattr(orchestrator_app, "post_json", _boom)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/matches",
        json={"job_id": job["id"], "candidate_id": "cand_004"},
    )
    assert resp.status_code == 502


def test_api_screening_queue(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_005", "text", "Python dev")

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: dummy_queue)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_005"},
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "QUEUED"
    assert dummy_queue.enqueued


def test_api_screening_idempotency(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_006", "text", "Python dev")

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: dummy_queue)

    client = TestClient(orchestrator_app.app)
    headers = {"Idempotency-Key": "idem-123"}
    first = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_006"},
        headers=headers,
    )
    assert first.status_code == 200

    second = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_006"},
        headers=headers,
    )
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]


def test_api_queue_status(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "get_queue_length", lambda: 4)
    monkeypatch.setattr(orchestrator_app, "get_queue_name", lambda: "screenings")

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/queue")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["queue_name"] == "screenings"
    assert payload["backlog"] == 4
    assert payload["available"] is True
