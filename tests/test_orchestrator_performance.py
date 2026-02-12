"""Performance-focused regression tests for orchestrator data access patterns."""
from __future__ import annotations

from services.orchestrator import db as orchestrator_db
import services.orchestrator.app as orchestrator_app
from fastapi.testclient import TestClient


def _seed_review_case(tmp_path, candidate_id: str, trace_id: str) -> None:
    orchestrator_db.DB_PATH = tmp_path / "test.db"
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title="Perf Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate(candidate_id, "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], candidate_id)
    screening_result = {
        "candidate_id": candidate_id,
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 67.0,
        "explanation": "Manual review",
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result, "trace": "x" * 12000},
        trace_id=trace_id,
    )
    orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)


def test_screening_list_skips_json_deserialize_when_result_not_requested(monkeypatch, tmp_path):
    orchestrator_db.DB_PATH = tmp_path / "test.db"
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title="Perf Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_perf_screening", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_perf_screening")
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": {"action": "ACCEPT"}, "trace": "x" * 12000},
        trace_id="trace-screening",
    )

    def _boom(_: str):
        raise AssertionError("json.loads should not run")

    monkeypatch.setattr(orchestrator_db.json, "loads", _boom)
    rows = orchestrator_db.list_screening_jobs_paginated(1, 10, include_result=False)
    assert rows[0]["has_result"] is True
    assert rows[0]["result"] is None


def test_match_list_skips_json_deserialize_when_result_not_requested(monkeypatch, tmp_path):
    orchestrator_db.DB_PATH = tmp_path / "test.db"
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title="Perf Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_perf_match", "text", "Resume")
    orchestrator_db.create_match(
        job_id=job["id"],
        candidate_id="cand_perf_match",
        screening_result={"trace": "x" * 8000, "action": "ACCEPT"},
    )

    def _boom(_: str):
        raise AssertionError("json.loads should not run")

    monkeypatch.setattr(orchestrator_db.json, "loads", _boom)
    rows = orchestrator_db.list_matches_paginated(1, 10, include_result=False)
    assert rows[0]["has_result"] is True
    assert "screening_result" not in rows[0]


def test_review_list_include_result_avoids_per_row_screening_query(monkeypatch, tmp_path):
    _seed_review_case(tmp_path, "cand_perf_review_1", "trace-review-1")
    _seed_review_case(tmp_path, "cand_perf_review_2", "trace-review-2")

    def _fail_on_n_plus_one(*args, **kwargs):
        raise AssertionError("N+1 get_screening_job call should not happen")

    monkeypatch.setattr(orchestrator_app, "get_screening_job", _fail_on_n_plus_one)

    client = TestClient(orchestrator_app.app)
    response = client.get("/api/reviews?include_result=true")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert all("screening_result" in item for item in payload["items"])
