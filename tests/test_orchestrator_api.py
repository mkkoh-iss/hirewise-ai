"""Integration-style tests for orchestrator API endpoints."""
from __future__ import annotations

from io import BytesIO
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator.agentic import build_agent_order
from services.orchestrator import db as orchestrator_db
from services.orchestrator import generation as generation_mod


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
    if url.endswith(":8007/run"):
        return {
            "localization_result": {
                "candidate_id": payload.get("candidate_id", "c1"),
                "detected_language": "en",
                "confidence": 0.99,
                "normalized_text": payload.get("content", ""),
                "translation_applied": False,
                "translation_provider": "none",
                "notes": [],
            }
        }
    if url.endswith(":8008/run"):
        return {
            "skill_normalization": {
                "normalized_candidate_profile": payload.get("candidate_profile", {}),
                "normalized_job_requirements": payload.get("structured_job_requirements", {}),
                "alias_mappings": {},
                "unknown_skills": [],
                "taxonomy_version": "v1",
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
    monkeypatch.setenv("ENABLE_LOCALIZATION", "true")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "true")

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
        "/api/matches?include_result=true",
        json={"job_id": job_id, "candidate_id": "cand_001"},
    )
    assert match_resp.status_code == 200
    payload = match_resp.json()
    assert payload["screening_result"]["action"] == "ACCEPT"
    trace = payload["screening_result"]["reasoning_trace"]
    assert "agentic_trace" in trace
    assert len(trace["agentic_trace"]) == len(build_agent_order())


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


def test_api_jobs_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/jobs?page=1&page_size=5")
    assert resp.status_code == 200
    payload = resp.json()
    assert "items" in payload
    assert payload["page"] == 1
    assert payload["page_size"] == 5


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


def test_api_candidate_get_update_delete(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    create = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_edit", "resume_text": "Python dev"},
    )
    assert create.status_code == 200

    fetched = client.get("/api/candidates/cand_edit")
    assert fetched.status_code == 200
    assert fetched.json()["candidate_id"] == "cand_edit"
    assert "extracted_text" not in fetched.json()

    updated = client.patch(
        "/api/candidates/cand_edit",
        data={"resume_text": "Updated resume"},
    )
    assert updated.status_code == 200
    assert "extracted_text" not in updated.json()

    updated_with_resume = client.patch(
        "/api/candidates/cand_edit?include_resume=true",
        data={"resume_text": "Updated resume with details"},
    )
    assert updated_with_resume.status_code == 200
    assert "Updated resume with details" in updated_with_resume.json()["extracted_text"]

    deleted = client.delete("/api/candidates/cand_edit")
    assert deleted.status_code == 204

    missing = client.get("/api/candidates/cand_edit")
    assert missing.status_code == 404


def test_api_candidates_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    client.post("/api/candidates", data={"candidate_id": "cand_a", "resume_text": "A"})
    client.post("/api/candidates", data={"candidate_id": "cand_b", "resume_text": "B"})

    resp = client.get("/api/candidates?page=1&page_size=1")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["total"] == 2
    assert payload["page"] == 1
    assert payload["page_size"] == 1
    assert len(payload["items"]) == 1


def test_api_generate_candidates(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _fake_generate(request, max_resume_chars):
        return [
            generation_mod.GeneratedCandidate(
                candidate_name="Test Person",
                role_target=request.role_target,
                location=request.location,
                experience_years=3.0,
                skills=["Python"],
                resume_text="Test resume text",
            )
        ]

    monkeypatch.setattr(orchestrator_app, "generate_candidates", _fake_generate)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/candidates/generate",
        json={
            "role_target": "Data Analyst",
            "seniority": "mid",
            "experience_years": 3,
            "skills": ["SQL"],
            "location": "Austin, TX",
            "count": 1,
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["count"] == 1
    assert payload["items"][0]["persona_name"] == "Test Person"


def test_api_generate_candidates_openai_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _boom(*args, **kwargs):
        raise generation_mod.GenerationError("OPENAI_NOT_CONFIGURED", "no key")

    monkeypatch.setattr(orchestrator_app, "generate_candidates", _boom)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/candidates/generate",
        json={
            "role_target": "Data Analyst",
            "seniority": "mid",
            "experience_years": 3,
            "skills": ["SQL"],
            "location": "Austin, TX",
            "count": 1,
        },
    )
    assert resp.status_code == 503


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


def test_api_matches_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/matches?page=1&page_size=5")
    assert resp.status_code == 200
    payload = resp.json()
    assert "items" in payload
    assert payload["page"] == 1
    assert payload["page_size"] == 5


def test_api_matches_redacted_without_include_result(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)
    monkeypatch.setenv("ENABLE_LOCALIZATION", "true")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "true")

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
    candidate = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_redacted", "resume_text": "Python developer"},
    )
    assert candidate.status_code == 200

    match_resp = client.post(
        "/api/matches",
        json={"job_id": job_id, "candidate_id": "cand_redacted"},
    )
    assert match_resp.status_code == 200
    payload = match_resp.json()
    assert payload["has_result"] is True
    assert "screening_result" not in payload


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


def test_api_screenings_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/screenings?page=1&page_size=5")
    assert resp.status_code == 200
    payload = resp.json()
    assert "items" in payload
    assert payload["page"] == 1
    assert payload["page_size"] == 5


def test_api_screening_detail_redacted_without_include_result(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_redacted_screening", "text", "Python dev")

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: dummy_queue)

    client = TestClient(orchestrator_app.app)
    create_resp = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_redacted_screening"},
    )
    assert create_resp.status_code == 200
    screening_id = create_resp.json()["id"]

    detail = client.get(f"/api/screenings/{screening_id}")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["has_result"] is False
    assert "result" not in payload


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


def test_api_screening_rejects_invalid_idempotency_key(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_007", "text", "Python dev")

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_007"},
        headers={"Idempotency-Key": "bad key with spaces"},
    )
    assert resp.status_code == 400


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


def test_legacy_api_match_hides_internal_error_details(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _boom(*args, **kwargs):
        raise RuntimeError("internal token=abc123")

    monkeypatch.setattr(orchestrator_app, "run_agentic_pipeline", _boom)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/match",
        json={
            "job_description": {
                "title": "Senior Python Developer",
                "description": "Must have Python",
                "mandatory_skills": ["Python"],
                "preferred_skills": [],
            },
            "resume": {
                "candidate_id": "cand_legacy",
                "content": "Python developer",
                "skills": [],
                "experience_years": 5,
            },
        },
    )
    assert resp.status_code == 502
    message = resp.json()["detail"]["message"]
    assert message == "Matching pipeline failed"
    assert "abc123" not in message


def test_validate_security_config_rejects_empty_ui_password(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_PASSWORD", "")
    with pytest.raises(RuntimeError):
        orchestrator_app._validate_security_config()


def test_validate_security_config_rejects_short_api_key(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "short-key")
    with pytest.raises(RuntimeError):
        orchestrator_app._validate_security_config()
