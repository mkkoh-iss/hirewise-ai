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
