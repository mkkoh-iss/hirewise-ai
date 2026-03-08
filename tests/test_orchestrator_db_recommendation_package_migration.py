"""Migration coverage for unsigned recommendation package persistence."""
from __future__ import annotations

import sqlite3

from services.orchestrator import db as orchestrator_db


def test_recommendation_package_migration_drops_legacy_unsigned_columns(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "orchestrator.db"
    monkeypatch.setattr(orchestrator_db, "DB_PATH", db_path)

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE recommendation_packages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                package_id TEXT NOT NULL UNIQUE,
                review_id INTEGER NOT NULL,
                screening_id INTEGER NOT NULL,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                constitution_version TEXT NOT NULL,
                constitution_hash TEXT NOT NULL,
                sse_version TEXT NOT NULL,
                key_id TEXT NOT NULL,
                digest TEXT NOT NULL,
                signature TEXT NOT NULL,
                package_json TEXT NOT NULL,
                envelope_json TEXT NOT NULL,
                verification_status TEXT NOT NULL,
                verification_errors_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO recommendation_packages (
                package_id,
                review_id,
                screening_id,
                job_id,
                candidate_id,
                constitution_version,
                constitution_hash,
                sse_version,
                key_id,
                digest,
                signature,
                package_json,
                envelope_json,
                verification_status,
                verification_errors_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "pkg-legacy",
                10,
                20,
                30,
                "candidate-1",
                "0.9.0",
                "f" * 64,
                "2.0.0",
                "legacy-key",
                "legacy-digest",
                "legacy-signature",
                '{"package_id":"pkg-legacy","decision":"ESCALATE"}',
                "{}",
                "TRUSTED",
                "[]",
                "2026-03-01T00:00:00+00:00",
            ),
        )
        conn.commit()

    orchestrator_db.init_db()

    with sqlite3.connect(db_path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(recommendation_packages)").fetchall()}

    assert "constitution_version" not in columns
    assert "constitution_hash" not in columns
    assert "key_id" not in columns
    assert "digest" not in columns
    assert "signature" not in columns
    assert "envelope_json" not in columns
    assert {"package_id", "review_id", "screening_id", "job_id", "candidate_id", "sse_version", "package_json"}.issubset(
        columns
    )

    legacy_record = orchestrator_db.get_recommendation_package("pkg-legacy")
    assert legacy_record is not None
    assert "signature" not in legacy_record
    assert "envelope" not in legacy_record

    new_record = orchestrator_db.create_recommendation_package(
        package_id="pkg-new",
        review_id=11,
        screening_id=21,
        job_id=31,
        candidate_id="candidate-2",
        sse_version="2.0.0",
        package={"package_id": "pkg-new", "decision": "ACCEPT"},
        verification_status="TRUSTED",
        verification_errors=[],
    )
    assert new_record["package_id"] == "pkg-new"
    assert "signature" not in new_record
    assert "envelope" not in new_record


def test_recommendation_package_persists_stage_provenance_timeline(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "orchestrator.db"
    monkeypatch.setattr(orchestrator_db, "DB_PATH", db_path)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Provenance Job",
        description="Role with persisted provenance.",
        mandatory_skills=["python"],
        preferred_skills=["fastapi"],
        structured_requirements={"mandatory_skills": ["python"], "preferred_skills": ["fastapi"]},
    )
    orchestrator_db.create_candidate("candidate-provenance", "text", "Python FastAPI")
    screening = orchestrator_db.create_screening_job(job["id"], "candidate-provenance")
    screening_result = {
        "candidate_id": "candidate-provenance",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 72.0,
        "explanation": "Manual review required.",
        "reasoning_trace": {
            "agent_output_envelopes": {
                "matching": {
                    "workflow_id": screening["workflow_id"],
                    "candidate_id": "candidate-provenance",
                    "stage_name": "matching",
                    "agent_name": "Matching",
                    "canonical_status": "completed",
                    "score": 72.0,
                    "confidence": 0.84,
                    "reason_codes": ["MATCH_STRONG"],
                    "flags": [],
                    "structured_output": {"score": 72.0},
                    "detailed_remarks": "Matching looks strong.",
                    "model_version": "gpt-5.4-2026-03-05",
                    "persona_version": "matching_v1",
                    "started_at": "2026-03-01T00:00:00+00:00",
                    "completed_at": "2026-03-01T00:00:01+00:00",
                }
            },
            "analysis_runtime": {
                "matching": {
                    "model": "gpt-5.4-2026-03-05",
                    "model_version": "gpt-5.4-2026-03-05",
                    "status": "ok",
                    "started_at": "2026-03-01T00:00:00+00:00",
                    "completed_at": "2026-03-01T00:00:01+00:00",
                }
            },
            "recommendation_trust": {
                "status": "UNTRUSTED",
                "trusted": False,
                "errors": ["MODEL_SCHEMA_INVALID"],
                "package_id": "pkg-provenance",
                "sse_version": "2.0.0",
            },
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-provenance",
    )

    record = orchestrator_db.create_recommendation_package(
        package_id="pkg-provenance",
        review_id=7,
        screening_id=int(screening["id"]),
        job_id=int(job["id"]),
        candidate_id="candidate-provenance",
        sse_version="2.0.0",
        package={
            "package_id": "pkg-provenance",
            "job_id": int(job["id"]),
            "candidate_id": "candidate-provenance",
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "score_components": {},
            "evidence_ledger": [],
            "unknowns": [],
            "counterfactuals": {},
            "fairness_flags": [],
            "override_hints": [],
            "timeline_events": [],
            "created_at": "2026-03-01T00:00:02+00:00",
        },
        verification_status="UNTRUSTED",
        verification_errors=["MODEL_SCHEMA_INVALID"],
    )

    timeline_events = record["package"]["timeline_events"]
    matching_event = next(
        event
        for event in timeline_events
        if event["event_type"] == "agent_output_envelope" and event["stage_name"] == "matching"
    )
    assert matching_event["workflow_id"] == screening["workflow_id"]
    assert matching_event["reason_codes"] == ["MATCH_STRONG"]
    assert matching_event["model_version"] == "gpt-5.4-2026-03-05"
    assert matching_event["persona_version"] == "matching_v1"

    verifier_event = next(event for event in timeline_events if event["event_type"] == "verifier_summary")
    assert verifier_event["verification_status"] == "UNTRUSTED"
    assert verifier_event["package_id"] == "pkg-provenance"
