"""SQLite audit logging and storage for orchestrator."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Dict, Any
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
        conn.commit()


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
