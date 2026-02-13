"""Regression guards for large payload handling on list endpoints."""
from __future__ import annotations

from fastapi.testclient import TestClient

import main as root_app
from services.orchestrator import db as orchestrator_db


def _seed_large_screening_payload(db_path, count: int = 12) -> None:
    orchestrator_db.DB_PATH = db_path
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title="Payload Perf Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    for idx in range(count):
        candidate_id = f"cand_payload_{idx}"
        orchestrator_db.create_candidate(candidate_id, "text", "Resume")
        screening = orchestrator_db.create_screening_job(job["id"], candidate_id)
        orchestrator_db.set_screening_job_result(
            screening["id"],
            {
                "screening_result": {"action": "ACCEPT", "score": 95.0},
                "trace": "x" * 12000,
            },
            trace_id=f"trace-payload-{idx}",
        )


def test_screenings_list_gzip_reduces_large_payload_size(monkeypatch, tmp_path):
    monkeypatch.delenv("SCREENING_COMPACT_RESULT_MODE", raising=False)
    _seed_large_screening_payload(tmp_path / "test.db")

    client = TestClient(root_app.app)

    plain = client.get(
        "/api/screenings?page=1&page_size=12&include_result=true",
        headers={"Accept-Encoding": "identity"},
    )
    compressed = client.get(
        "/api/screenings?page=1&page_size=12&include_result=true",
        headers={"Accept-Encoding": "gzip"},
    )

    assert plain.status_code == 200
    assert compressed.status_code == 200
    assert compressed.headers.get("content-encoding") == "gzip"
    assert len(compressed.json()["items"]) == 12

    plain_len = int(plain.headers.get("content-length", "0"))
    compressed_len = int(compressed.headers.get("content-length", "0"))
    if plain_len > 0 and compressed_len > 0:
        assert compressed_len < plain_len
