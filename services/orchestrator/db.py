"""SQLite audit logging and storage for orchestrator."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Dict, Any, Optional
from datetime import datetime, timezone


DB_PATH = Path(os.getenv("ORCHESTRATOR_DB_PATH", "orchestrator.db"))


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trace_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                candidate_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                mandatory_skills_json TEXT NOT NULL,
                preferred_skills_json TEXT NOT NULL,
                structured_requirements_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id TEXT NOT NULL UNIQUE,
                source_type TEXT NOT NULL,
                extracted_text TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS matches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                screening_result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS screening_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                error TEXT,
                trace_id TEXT,
                result_json TEXT,
                idempotency_key TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT
            )
            """
        )
        _ensure_column(conn, "screening_jobs", "idempotency_key", "TEXT")
        _ensure_column(conn, "screening_jobs", "stage", "TEXT")
        conn.commit()


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    cursor = conn.execute(f"PRAGMA table_info({table})")
    return any(row[1] == column for row in cursor.fetchall())


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, col_def: str) -> None:
    if _column_exists(conn, table, column):
        return
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def log_audit(trace_id: str, job_id: str, candidate_id: str, payload: Dict[str, Any]) -> None:
    created_at = datetime.now(timezone.utc).isoformat()
    payload_json = json.dumps(payload, ensure_ascii=True)
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (trace_id, job_id, candidate_id, payload, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (trace_id, job_id, candidate_id, payload_json, created_at),
        )
        conn.commit()


def create_job(
    title: str,
    description: str,
    mandatory_skills: list[str],
    preferred_skills: list[str],
    structured_requirements: Dict[str, Any],
) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO jobs (title, description, mandatory_skills_json, preferred_skills_json,
                              structured_requirements_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                description,
                json.dumps(mandatory_skills, ensure_ascii=True),
                json.dumps(preferred_skills, ensure_ascii=True),
                json.dumps(structured_requirements, ensure_ascii=True),
                created_at,
            ),
        )
        conn.commit()
        job_id = cursor.lastrowid

    return {
        "id": job_id,
        "title": title,
        "description": description,
        "mandatory_skills": mandatory_skills,
        "preferred_skills": preferred_skills,
        "structured_requirements": structured_requirements,
        "created_at": created_at,
    }


def list_jobs() -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC").fetchall()
    return [_row_to_job(row) for row in rows]


def get_job(job_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return _row_to_job(row) if row else None


def create_candidate(candidate_id: str, source_type: str, extracted_text: str) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO candidates (candidate_id, source_type, extracted_text, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (candidate_id, source_type, extracted_text, created_at),
        )
        conn.commit()
        row_id = cursor.lastrowid

    return {
        "id": row_id,
        "candidate_id": candidate_id,
        "source_type": source_type,
        "extracted_text": extracted_text,
        "created_at": created_at,
    }


def list_candidates() -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM candidates ORDER BY created_at DESC").fetchall()
    return [_row_to_candidate(row) for row in rows]


def get_candidate(candidate_id: str) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
    return _row_to_candidate(row) if row else None


def create_match(
    job_id: int,
    candidate_id: str,
    screening_result: Dict[str, Any],
) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO matches (job_id, candidate_id, screening_result_json, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (job_id, candidate_id, json.dumps(screening_result, ensure_ascii=True), created_at),
        )
        conn.commit()
        match_id = cursor.lastrowid

    return {
        "id": match_id,
        "job_id": job_id,
        "candidate_id": candidate_id,
        "screening_result": screening_result,
        "created_at": created_at,
    }


def get_match(match_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
    return _row_to_match(row) if row else None


def list_matches() -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM matches ORDER BY created_at DESC").fetchall()
    return [_row_to_match(row) for row in rows]


def create_screening_job(
    job_id: int,
    candidate_id: str,
    idempotency_key: Optional[str] = None,
) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO screening_jobs (
                job_id,
                candidate_id,
                status,
                stage,
                error,
                trace_id,
                result_json,
                idempotency_key,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                candidate_id,
                "QUEUED",
                "queued",
                None,
                None,
                None,
                idempotency_key,
                created_at,
            ),
        )
        conn.commit()
        screening_id = cursor.lastrowid

    return {
        "id": screening_id,
        "job_id": job_id,
        "candidate_id": candidate_id,
        "status": "QUEUED",
        "stage": "queued",
        "error": None,
        "trace_id": None,
        "result": None,
        "created_at": created_at,
        "started_at": None,
        "finished_at": None,
        "idempotency_key": idempotency_key,
    }


def get_screening_job(screening_id: int) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM screening_jobs WHERE id = ?", (screening_id,)).fetchone()
    return _row_to_screening(row) if row else None


def list_screening_jobs(limit: int = 50) -> list[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM screening_jobs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_row_to_screening(row) for row in rows]


def find_screening_by_idempotency_key(key: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM screening_jobs WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
    return _row_to_screening(row) if row else None


def set_screening_job_running(screening_id: int, trace_id: str) -> None:
    started_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            UPDATE screening_jobs
            SET status = ?, stage = ?, trace_id = ?, started_at = ?
            WHERE id = ?
            """,
            ("RUNNING", "running", trace_id, started_at, screening_id),
        )
        conn.commit()


def update_screening_job_stage(screening_id: int, stage: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE screening_jobs SET stage = ? WHERE id = ?",
            (stage, screening_id),
        )
        conn.commit()


def set_screening_job_result(screening_id: int, result: Dict[str, Any], trace_id: str) -> None:
    finished_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            UPDATE screening_jobs
            SET status = ?, stage = ?, result_json = ?, trace_id = ?, finished_at = ?, error = NULL
            WHERE id = ?
            """,
            (
                "SUCCEEDED",
                "completed",
                json.dumps(result, ensure_ascii=True),
                trace_id,
                finished_at,
                screening_id,
            ),
        )
        conn.commit()


def set_screening_job_failed(screening_id: int, error: str) -> None:
    finished_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            UPDATE screening_jobs
            SET status = ?, stage = ?, error = ?, finished_at = ?
            WHERE id = ?
            """,
            ("FAILED", "failed", error, finished_at, screening_id),
        )
        conn.commit()


def _row_to_job(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "mandatory_skills": json.loads(row["mandatory_skills_json"]),
        "preferred_skills": json.loads(row["preferred_skills_json"]),
        "structured_requirements": json.loads(row["structured_requirements_json"]),
        "created_at": row["created_at"],
    }


def _row_to_candidate(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "candidate_id": row["candidate_id"],
        "source_type": row["source_type"],
        "extracted_text": row["extracted_text"],
        "created_at": row["created_at"],
    }


def _row_to_match(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "candidate_id": row["candidate_id"],
        "screening_result": json.loads(row["screening_result_json"]),
        "created_at": row["created_at"],
    }


def _row_to_screening(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "candidate_id": row["candidate_id"],
        "status": row["status"],
        "stage": row["stage"],
        "error": row["error"],
        "trace_id": row["trace_id"],
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
        "idempotency_key": row["idempotency_key"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
