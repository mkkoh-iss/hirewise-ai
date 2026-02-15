"""Performance-focused regression tests for orchestrator data access patterns."""
from __future__ import annotations

import sqlite3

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


def _seed_screening(tmp_path, candidate_id: str) -> dict[str, object]:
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
    return orchestrator_db.create_screening_job(job["id"], candidate_id)


def test_screening_result_default_mode_uses_compact_payload(monkeypatch, tmp_path):
    monkeypatch.delenv("SCREENING_COMPACT_RESULT_MODE", raising=False)
    screening = _seed_screening(tmp_path, "cand_trace_default")

    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": {"action": "ACCEPT"}, "trace": "x" * 12000},
        trace_id="trace-default",
    )
    loaded = orchestrator_db.get_screening_job(screening["id"], include_result=True)

    assert loaded is not None
    assert loaded["result"]["screening_result"]["action"] == "ACCEPT"
    assert "trace" not in loaded["result"]
    assert loaded["result"]["trace_stored_in_audit"] is True


def test_screening_result_compact_mode_omits_trace_payload(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREENING_COMPACT_RESULT_MODE", "true")
    screening = _seed_screening(tmp_path, "cand_trace_compact")

    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": {"action": "ACCEPT"}, "trace": "x" * 12000},
        trace_id="trace-compact",
    )
    loaded = orchestrator_db.get_screening_job(screening["id"], include_result=True)

    assert loaded is not None
    assert loaded["result"]["screening_result"]["action"] == "ACCEPT"
    assert "trace" not in loaded["result"]
    assert loaded["result"]["trace_stored_in_audit"] is True
    assert loaded["result"]["trace_id"] == "trace-compact"


def test_screening_result_compact_mode_invalid_value_defaults_to_enabled(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREENING_COMPACT_RESULT_MODE", "invalid-value")
    screening = _seed_screening(tmp_path, "cand_trace_invalid_compact")

    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": {"action": "ACCEPT"}, "trace": "x" * 1000},
        trace_id="trace-invalid",
    )
    loaded = orchestrator_db.get_screening_job(screening["id"], include_result=True)

    assert loaded is not None
    assert "trace" not in loaded["result"]
    assert loaded["result"]["trace_stored_in_audit"] is True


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


def _patch_connect_to_raise_on_row_value(monkeypatch, db_path):
    class _ProxyConnection:
        def __init__(self):
            self._conn = sqlite3.connect(db_path)
            self._conn.row_factory = sqlite3.Row
            self._raised = False

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self._conn.close()
            return False

        def execute(self, query, params=()):
            if "(created_at, id) < (?, ?)" in query and not self._raised:
                self._raised = True
                raise sqlite3.OperationalError("row value misused")
            return self._conn.execute(query, params)

    monkeypatch.setattr(orchestrator_db, "_connect", _ProxyConnection)


def test_match_keyset_fallbacks_when_row_value_is_unsupported(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"
    orchestrator_db.DB_PATH = db_path
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Perf Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_match_fallback_1", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_match_fallback_2", "text", "Resume 2")
    first = orchestrator_db.create_match(
        job_id=job["id"],
        candidate_id="cand_match_fallback_1",
        screening_result={"action": "ACCEPT"},
    )
    second = orchestrator_db.create_match(
        job_id=job["id"],
        candidate_id="cand_match_fallback_2",
        screening_result={"action": "ACCEPT"},
    )

    monkeypatch.setattr(orchestrator_db, "_ROW_VALUE_KEYSET_SUPPORTED", None)
    _patch_connect_to_raise_on_row_value(monkeypatch, db_path)

    rows = orchestrator_db.list_matches_keyset(
        page_size=1,
        cursor_created_at=second["created_at"],
        cursor_id=int(second["id"]),
        include_result=False,
    )
    assert len(rows) == 1
    assert rows[0]["id"] == first["id"]
    assert orchestrator_db._ROW_VALUE_KEYSET_SUPPORTED is False


def test_screening_keyset_fallbacks_when_row_value_is_unsupported(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"
    orchestrator_db.DB_PATH = db_path
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Perf Screening Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_screening_fallback_1", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_screening_fallback_2", "text", "Resume 2")
    first = orchestrator_db.create_screening_job(job["id"], "cand_screening_fallback_1")
    second = orchestrator_db.create_screening_job(job["id"], "cand_screening_fallback_2")

    monkeypatch.setattr(orchestrator_db, "_ROW_VALUE_KEYSET_SUPPORTED", None)
    _patch_connect_to_raise_on_row_value(monkeypatch, db_path)

    rows = orchestrator_db.list_screening_jobs_keyset(
        page_size=1,
        cursor_created_at=second["created_at"],
        cursor_id=int(second["id"]),
        include_result=False,
    )
    assert len(rows) == 1
    assert rows[0]["id"] == first["id"]
    assert orchestrator_db._ROW_VALUE_KEYSET_SUPPORTED is False


def test_review_keyset_fallbacks_when_row_value_is_unsupported(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"
    orchestrator_db.DB_PATH = db_path
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Perf Review Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_review_fallback_1", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_review_fallback_2", "text", "Resume 2")

    screening_1 = orchestrator_db.create_screening_job(job["id"], "cand_review_fallback_1")
    result_1 = {
        "candidate_id": "cand_review_fallback_1",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 60.0,
        "explanation": "Manual review",
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(screening_1["id"], {"screening_result": result_1}, "trace-1")
    review_1 = orchestrator_db.create_review_case_if_needed(screening_1["id"], result_1)
    assert review_1 is not None

    screening_2 = orchestrator_db.create_screening_job(job["id"], "cand_review_fallback_2")
    result_2 = {
        "candidate_id": "cand_review_fallback_2",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 61.0,
        "explanation": "Manual review",
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(screening_2["id"], {"screening_result": result_2}, "trace-2")
    review_2 = orchestrator_db.create_review_case_if_needed(screening_2["id"], result_2)
    assert review_2 is not None

    monkeypatch.setattr(orchestrator_db, "_ROW_VALUE_KEYSET_SUPPORTED", None)
    _patch_connect_to_raise_on_row_value(monkeypatch, db_path)

    rows = orchestrator_db.list_reviews_keyset(
        page_size=1,
        status="OPEN",
        cursor_created_at=str(review_2["created_at"]),
        cursor_id=int(review_2["id"]),
    )
    assert len(rows) == 1
    assert rows[0]["id"] == review_1["id"]
    assert orchestrator_db._ROW_VALUE_KEYSET_SUPPORTED is False
