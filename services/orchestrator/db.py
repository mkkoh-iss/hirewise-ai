"""SQLite audit logging and storage for orchestrator."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Dict, Any, Optional
from datetime import datetime, timezone


DB_PATH = Path(os.getenv("ORCHESTRATOR_DB_PATH", "orchestrator.db"))
SCREENING_BASE_COLUMNS = (
    "id, job_id, candidate_id, status, stage, error, trace_id, idempotency_key, "
    "created_at, started_at, finished_at"
)
SCREENING_META_COLUMNS = (
    f"{SCREENING_BASE_COLUMNS}, CASE WHEN result_json IS NULL THEN 0 ELSE 1 END AS has_result"
)
SCREENING_FULL_COLUMNS = f"{SCREENING_BASE_COLUMNS}, result_json"
MATCH_BASE_COLUMNS = "id, job_id, candidate_id, created_at"
MATCH_META_COLUMNS = (
    f"{MATCH_BASE_COLUMNS}, CASE WHEN screening_result_json IS NULL THEN 0 ELSE 1 END AS has_result"
)
MATCH_FULL_COLUMNS = f"{MATCH_BASE_COLUMNS}, screening_result_json"
SQLITE_SYNC_MODES = {"OFF", "NORMAL", "FULL", "EXTRA"}
SQLITE_TEMP_STORE_MODES = {"DEFAULT", "FILE", "MEMORY"}


def _parse_sqlite_tuning_env() -> Dict[str, Any]:
    wal_enabled = os.getenv("ORCHESTRATOR_SQLITE_WAL_ENABLED", "false").strip().lower()
    if wal_enabled not in {"0", "1", "false", "true", "no", "yes"}:
        raise RuntimeError(
            "ORCHESTRATOR_SQLITE_WAL_ENABLED must be true/false."
        )

    raw_sync = os.getenv("ORCHESTRATOR_SQLITE_SYNCHRONOUS_MODE", "").strip().upper()
    if raw_sync and raw_sync not in SQLITE_SYNC_MODES:
        allowed = ", ".join(sorted(SQLITE_SYNC_MODES))
        raise RuntimeError(
            f"ORCHESTRATOR_SQLITE_SYNCHRONOUS_MODE must be one of: {allowed}."
        )

    raw_cache_kb = os.getenv("ORCHESTRATOR_SQLITE_CACHE_SIZE_KB", "").strip()
    cache_kb: int | None = None
    if raw_cache_kb:
        try:
            cache_kb = int(raw_cache_kb)
        except ValueError as exc:
            raise RuntimeError(
                "ORCHESTRATOR_SQLITE_CACHE_SIZE_KB must be a positive integer."
            ) from exc
        if cache_kb <= 0:
            raise RuntimeError(
                "ORCHESTRATOR_SQLITE_CACHE_SIZE_KB must be a positive integer."
            )

    raw_mmap_size = os.getenv("ORCHESTRATOR_SQLITE_MMAP_SIZE_BYTES", "").strip()
    mmap_size: int | None = None
    if raw_mmap_size:
        try:
            mmap_size = int(raw_mmap_size)
        except ValueError as exc:
            raise RuntimeError(
                "ORCHESTRATOR_SQLITE_MMAP_SIZE_BYTES must be a non-negative integer."
            ) from exc
        if mmap_size < 0:
            raise RuntimeError(
                "ORCHESTRATOR_SQLITE_MMAP_SIZE_BYTES must be a non-negative integer."
            )

    raw_temp_store = os.getenv("ORCHESTRATOR_SQLITE_TEMP_STORE", "").strip().upper()
    if raw_temp_store and raw_temp_store not in SQLITE_TEMP_STORE_MODES:
        allowed = ", ".join(sorted(SQLITE_TEMP_STORE_MODES))
        raise RuntimeError(
            f"ORCHESTRATOR_SQLITE_TEMP_STORE must be one of: {allowed}."
        )

    return {
        "wal_enabled": wal_enabled in {"1", "true", "yes"},
        "synchronous_mode": raw_sync or None,
        "cache_kb": cache_kb,
        "mmap_size": mmap_size,
        "temp_store": raw_temp_store or None,
    }


def validate_sqlite_tuning_config() -> None:
    _parse_sqlite_tuning_env()


def _apply_sqlite_pragmas(conn: sqlite3.Connection) -> None:
    cfg = _parse_sqlite_tuning_env()
    if cfg["wal_enabled"]:
        conn.execute("PRAGMA journal_mode = WAL")
    if cfg["synchronous_mode"]:
        conn.execute(f"PRAGMA synchronous = {cfg['synchronous_mode']}")
    if cfg["cache_kb"] is not None:
        # Negative values for cache_size are interpreted as KiB.
        conn.execute(f"PRAGMA cache_size = {-int(cfg['cache_kb'])}")
    if cfg["mmap_size"] is not None:
        conn.execute(f"PRAGMA mmap_size = {int(cfg['mmap_size'])}")
    if cfg["temp_store"]:
        conn.execute(f"PRAGMA temp_store = {cfg['temp_store']}")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    _apply_sqlite_pragmas(conn)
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
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                deleted_at TEXT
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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS screening_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                screening_id INTEGER NOT NULL UNIQUE,
                job_id INTEGER NOT NULL,
                candidate_id TEXT NOT NULL,
                ai_action TEXT NOT NULL,
                ai_score REAL,
                fairness_flags_json TEXT NOT NULL,
                status TEXT NOT NULL,
                reviewer_action TEXT,
                reviewer_notes TEXT,
                reviewer_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                resolved_at TEXT
            )
            """
        )
        _ensure_column(conn, "screening_jobs", "idempotency_key", "TEXT")
        _ensure_column(conn, "screening_jobs", "stage", "TEXT")
        _ensure_column(conn, "candidates", "updated_at", "TEXT")
        _ensure_column(conn, "candidates", "deleted_at", "TEXT")
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_screening_jobs_idempotency_key
            ON screening_jobs(idempotency_key)
            WHERE idempotency_key IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_status_created_at
            ON screening_reviews(status, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_job_status_created_at
            ON screening_reviews(job_id, status, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_candidate_status_created_at
            ON screening_reviews(candidate_id, status, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_created_at_id
            ON screening_reviews(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_status_created_at_id
            ON screening_reviews(status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_job_status_created_at_id
            ON screening_reviews(job_id, status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_candidate_status_created_at_id
            ON screening_reviews(candidate_id, status, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_job_created_at_id
            ON screening_reviews(job_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_reviews_candidate_created_at_id
            ON screening_reviews(candidate_id, created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_jobs_created_at
            ON jobs(created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_candidates_created_at
            ON candidates(created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_candidates_deleted_created_at
            ON candidates(deleted_at, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_matches_created_at
            ON matches(created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_matches_created_at_id
            ON matches(created_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_jobs_created_at
            ON screening_jobs(created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_screening_jobs_created_at_id
            ON screening_jobs(created_at DESC, id DESC)
            """
        )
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


def count_jobs() -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS total FROM jobs").fetchone()
    return int(row["total"]) if row else 0


def list_jobs_paginated(page: int, page_size: int) -> list[Dict[str, Any]]:
    offset = (page - 1) * page_size
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (page_size, offset),
        ).fetchall()
    return [_row_to_job(row) for row in rows]


def get_job(job_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return _row_to_job(row) if row else None


def create_candidate(candidate_id: str, source_type: str, extracted_text: str) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    updated_at = created_at
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO candidates (candidate_id, source_type, extracted_text, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (candidate_id, source_type, extracted_text, created_at, updated_at),
        )
        conn.commit()
        row_id = cursor.lastrowid

    return {
        "id": row_id,
        "candidate_id": candidate_id,
        "source_type": source_type,
        "extracted_text": extracted_text,
        "created_at": created_at,
        "updated_at": updated_at,
        "deleted_at": None,
    }


def list_candidates(include_deleted: bool = False) -> list[Dict[str, Any]]:
    with _connect() as conn:
        if include_deleted:
            rows = conn.execute("SELECT * FROM candidates ORDER BY created_at DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM candidates WHERE deleted_at IS NULL ORDER BY created_at DESC"
            ).fetchall()
    return [_row_to_candidate(row) for row in rows]


def get_candidate(candidate_id: str, include_deleted: bool = False) -> Dict[str, Any] | None:
    with _connect() as conn:
        if include_deleted:
            row = conn.execute(
                "SELECT * FROM candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM candidates WHERE candidate_id = ? AND deleted_at IS NULL",
                (candidate_id,),
            ).fetchone()
    return _row_to_candidate(row) if row else None


def count_candidates(include_deleted: bool = False) -> int:
    with _connect() as conn:
        if include_deleted:
            row = conn.execute("SELECT COUNT(*) AS total FROM candidates").fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM candidates WHERE deleted_at IS NULL"
            ).fetchone()
    return int(row["total"]) if row else 0


def list_candidates_paginated(
    page: int,
    page_size: int,
    include_deleted: bool = False,
) -> list[Dict[str, Any]]:
    offset = (page - 1) * page_size
    with _connect() as conn:
        if include_deleted:
            rows = conn.execute(
                "SELECT * FROM candidates ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM candidates
                WHERE deleted_at IS NULL
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (page_size, offset),
            ).fetchall()
    return [_row_to_candidate(row) for row in rows]


def update_candidate_resume(
    candidate_id: str,
    source_type: str,
    extracted_text: str,
) -> Dict[str, Any] | None:
    updated_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE candidates
            SET source_type = ?, extracted_text = ?, updated_at = ?
            WHERE candidate_id = ? AND deleted_at IS NULL
            """,
            (source_type, extracted_text, updated_at, candidate_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_candidate(candidate_id)


def soft_delete_candidate(candidate_id: str) -> bool:
    deleted_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE candidates
            SET deleted_at = ?, updated_at = ?
            WHERE candidate_id = ? AND deleted_at IS NULL
            """,
            (deleted_at, deleted_at, candidate_id),
        )
        conn.commit()
        return cursor.rowcount > 0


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


def get_match(match_id: int, include_result: bool = True) -> Dict[str, Any] | None:
    columns = MATCH_FULL_COLUMNS if include_result else MATCH_META_COLUMNS
    with _connect() as conn:
        row = conn.execute(f"SELECT {columns} FROM matches WHERE id = ?", (match_id,)).fetchone()
    return _row_to_match(row, include_result=include_result) if row else None


def list_matches(include_result: bool = True) -> list[Dict[str, Any]]:
    columns = MATCH_FULL_COLUMNS if include_result else MATCH_META_COLUMNS
    with _connect() as conn:
        rows = conn.execute(f"SELECT {columns} FROM matches ORDER BY created_at DESC").fetchall()
    return [_row_to_match(row, include_result=include_result) for row in rows]


def count_matches() -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS total FROM matches").fetchone()
    return int(row["total"]) if row else 0


def list_matches_paginated(
    page: int,
    page_size: int,
    include_result: bool = True,
) -> list[Dict[str, Any]]:
    offset = (page - 1) * page_size
    columns = MATCH_FULL_COLUMNS if include_result else MATCH_META_COLUMNS
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT {columns} FROM matches ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (page_size, offset),
        ).fetchall()
    return [_row_to_match(row, include_result=include_result) for row in rows]


def list_matches_keyset(
    page_size: int,
    cursor_created_at: str | None = None,
    cursor_id: int | None = None,
    include_result: bool = True,
) -> list[Dict[str, Any]]:
    columns = MATCH_FULL_COLUMNS if include_result else MATCH_META_COLUMNS
    query = f"SELECT {columns} FROM matches"
    params: list[Any] = []

    if cursor_created_at is not None and cursor_id is not None:
        query += " WHERE (created_at < ? OR (created_at = ? AND id < ?))"
        params.extend([cursor_created_at, cursor_created_at, cursor_id])

    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(page_size + 1)

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_match(row, include_result=include_result) for row in rows]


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


def get_screening_job(screening_id: int, include_result: bool = True) -> Optional[Dict[str, Any]]:
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    with _connect() as conn:
        row = conn.execute(
            f"SELECT {columns} FROM screening_jobs WHERE id = ?",
            (screening_id,),
        ).fetchone()
    return _row_to_screening(row, include_result=include_result) if row else None


def list_screening_jobs(limit: int = 50, include_result: bool = True) -> list[Dict[str, Any]]:
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT {columns} FROM screening_jobs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_row_to_screening(row, include_result=include_result) for row in rows]


def count_screening_jobs() -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS total FROM screening_jobs").fetchone()
    return int(row["total"]) if row else 0


def list_screening_jobs_paginated(
    page: int,
    page_size: int,
    include_result: bool = True,
) -> list[Dict[str, Any]]:
    offset = (page - 1) * page_size
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT {columns} FROM screening_jobs ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (page_size, offset),
        ).fetchall()
    return [_row_to_screening(row, include_result=include_result) for row in rows]


def list_screening_jobs_keyset(
    page_size: int,
    cursor_created_at: str | None = None,
    cursor_id: int | None = None,
    include_result: bool = True,
) -> list[Dict[str, Any]]:
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    query = f"SELECT {columns} FROM screening_jobs"
    params: list[Any] = []

    if cursor_created_at is not None and cursor_id is not None:
        query += " WHERE (created_at < ? OR (created_at = ? AND id < ?))"
        params.extend([cursor_created_at, cursor_created_at, cursor_id])

    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(page_size + 1)

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_screening(row, include_result=include_result) for row in rows]


def find_screening_by_idempotency_key(key: str, include_result: bool = True) -> Optional[Dict[str, Any]]:
    columns = SCREENING_FULL_COLUMNS if include_result else SCREENING_META_COLUMNS
    with _connect() as conn:
        row = conn.execute(
            f"SELECT {columns} FROM screening_jobs WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
    return _row_to_screening(row, include_result=include_result) if row else None


def list_screening_results_by_ids(screening_ids: list[int]) -> Dict[int, Dict[str, Any] | None]:
    if not screening_ids:
        return {}

    unique_ids = sorted({int(value) for value in screening_ids})
    placeholders = ",".join("?" for _ in unique_ids)
    query = (
        "SELECT id, result_json FROM screening_jobs "
        f"WHERE id IN ({placeholders})"
    )
    with _connect() as conn:
        rows = conn.execute(query, tuple(unique_ids)).fetchall()
    result: Dict[int, Dict[str, Any] | None] = {}
    for row in rows:
        payload = json.loads(row["result_json"]) if row["result_json"] else None
        result[int(row["id"])] = payload
    return result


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


def create_review_case_if_needed(screening_id: int, screening_result: Dict[str, Any]) -> Dict[str, Any] | None:
    # Keep this check centralized to avoid duplicate review-case creation logic.
    ai_action = str(screening_result.get("action", "")).upper()
    should_escalate = bool(screening_result.get("should_escalate", False))
    if ai_action != "ESCALATE" and not should_escalate:
        return None

    fairness_flags = (
        screening_result.get("reasoning_trace", {})
        .get("fairness_review", {})
        .get("fairness_audit", {})
        .get("flags", [])
    )
    if not isinstance(fairness_flags, list):
        fairness_flags = []

    ai_score_raw = screening_result.get("score")
    ai_score = None
    if isinstance(ai_score_raw, (int, float)):
        ai_score = float(ai_score_raw)

    screening_job = get_screening_job(screening_id)
    if not screening_job:
        return None

    candidate_id = str(screening_job.get("candidate_id") or screening_result.get("candidate_id") or "")
    if not candidate_id:
        return None

    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        try:
            conn.execute(
                """
                INSERT INTO screening_reviews (
                    screening_id,
                    job_id,
                    candidate_id,
                    ai_action,
                    ai_score,
                    fairness_flags_json,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    screening_id,
                    int(screening_job["job_id"]),
                    candidate_id,
                    ai_action or "ESCALATE",
                    ai_score,
                    json.dumps(fairness_flags, ensure_ascii=True),
                    "OPEN",
                    created_at,
                    created_at,
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            row = conn.execute(
                "SELECT * FROM screening_reviews WHERE screening_id = ?",
                (screening_id,),
            ).fetchone()
            return _row_to_review(row) if row else None

        row = conn.execute(
            "SELECT * FROM screening_reviews WHERE screening_id = ?",
            (screening_id,),
        ).fetchone()
    return _row_to_review(row) if row else None


def get_review(review_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM screening_reviews WHERE id = ?",
            (review_id,),
        ).fetchone()
    return _row_to_review(row) if row else None


def get_review_by_screening_id(screening_id: int) -> Dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM screening_reviews WHERE screening_id = ?",
            (screening_id,),
        ).fetchone()
    return _row_to_review(row) if row else None


def list_reviews_by_screening_ids(screening_ids: list[int]) -> Dict[int, Dict[str, Any]]:
    if not screening_ids:
        return {}

    unique_ids = sorted({int(value) for value in screening_ids})
    placeholders = ",".join("?" for _ in unique_ids)
    query = f"SELECT * FROM screening_reviews WHERE screening_id IN ({placeholders})"
    with _connect() as conn:
        rows = conn.execute(query, tuple(unique_ids)).fetchall()
    result: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        review = _row_to_review(row)
        result[int(review["screening_id"])] = review
    return result


def count_reviews(
    status: str | None = None,
    job_id: int | None = None,
    candidate_id: str | None = None,
) -> int:
    query = "SELECT COUNT(*) AS total FROM screening_reviews"
    filters: list[str] = []
    params: list[Any] = []

    if status:
        filters.append("status = ?")
        params.append(status)
    if job_id is not None:
        filters.append("job_id = ?")
        params.append(job_id)
    if candidate_id:
        filters.append("candidate_id = ?")
        params.append(candidate_id)

    if filters:
        query += " WHERE " + " AND ".join(filters)

    with _connect() as conn:
        row = conn.execute(query, tuple(params)).fetchone()
    return int(row["total"]) if row else 0


def list_reviews_paginated(
    page: int,
    page_size: int,
    status: str | None = None,
    job_id: int | None = None,
    candidate_id: str | None = None,
) -> list[Dict[str, Any]]:
    query = "SELECT * FROM screening_reviews"
    filters: list[str] = []
    params: list[Any] = []

    if status:
        filters.append("status = ?")
        params.append(status)
    if job_id is not None:
        filters.append("job_id = ?")
        params.append(job_id)
    if candidate_id:
        filters.append("candidate_id = ?")
        params.append(candidate_id)

    if filters:
        query += " WHERE " + " AND ".join(filters)

    query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
    offset = (page - 1) * page_size
    params.extend([page_size, offset])

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_review(row) for row in rows]


def list_reviews_keyset(
    page_size: int,
    status: str | None = None,
    job_id: int | None = None,
    candidate_id: str | None = None,
    cursor_created_at: str | None = None,
    cursor_id: int | None = None,
) -> list[Dict[str, Any]]:
    query = "SELECT * FROM screening_reviews"
    filters: list[str] = []
    params: list[Any] = []

    if status:
        filters.append("status = ?")
        params.append(status)
    if job_id is not None:
        filters.append("job_id = ?")
        params.append(job_id)
    if candidate_id:
        filters.append("candidate_id = ?")
        params.append(candidate_id)
    if cursor_created_at is not None and cursor_id is not None:
        filters.append("(created_at < ? OR (created_at = ? AND id < ?))")
        params.extend([cursor_created_at, cursor_created_at, cursor_id])

    if filters:
        query += " WHERE " + " AND ".join(filters)

    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(page_size + 1)

    with _connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_review(row) for row in rows]


def resolve_review_case(
    review_id: int,
    reviewer_action: str,
    reviewer_notes: str,
    reviewer_id: str,
) -> Dict[str, Any] | None:
    resolved_at = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cursor = conn.execute(
            """
            UPDATE screening_reviews
            SET
                status = ?,
                reviewer_action = ?,
                reviewer_notes = ?,
                reviewer_id = ?,
                updated_at = ?,
                resolved_at = ?
            WHERE id = ? AND status = ?
            """,
            (
                "RESOLVED",
                reviewer_action,
                reviewer_notes,
                reviewer_id,
                resolved_at,
                resolved_at,
                review_id,
                "OPEN",
            ),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None

        row = conn.execute(
            "SELECT * FROM screening_reviews WHERE id = ?",
            (review_id,),
        ).fetchone()
    return _row_to_review(row) if row else None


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
        "updated_at": row["updated_at"],
        "deleted_at": row["deleted_at"],
    }


def _row_to_match(row: sqlite3.Row, include_result: bool = True) -> Dict[str, Any]:
    has_result = bool(row["has_result"]) if "has_result" in row.keys() else bool(row["screening_result_json"])
    payload = {
        "id": row["id"],
        "job_id": row["job_id"],
        "candidate_id": row["candidate_id"],
        "has_result": has_result,
        "created_at": row["created_at"],
    }
    if include_result and "screening_result_json" in row.keys():
        payload["screening_result"] = (
            json.loads(row["screening_result_json"]) if row["screening_result_json"] else None
        )
    return payload


def _row_to_screening(row: sqlite3.Row, include_result: bool = True) -> Dict[str, Any]:
    has_result = bool(row["has_result"]) if "has_result" in row.keys() else bool(row["result_json"])
    payload = {
        "id": row["id"],
        "job_id": row["job_id"],
        "candidate_id": row["candidate_id"],
        "status": row["status"],
        "stage": row["stage"],
        "error": row["error"],
        "trace_id": row["trace_id"],
        "has_result": has_result,
        "idempotency_key": row["idempotency_key"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
    if include_result and "result_json" in row.keys():
        payload["result"] = json.loads(row["result_json"]) if row["result_json"] else None
    else:
        payload["result"] = None
    return payload


def _row_to_review(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "screening_id": row["screening_id"],
        "job_id": row["job_id"],
        "candidate_id": row["candidate_id"],
        "ai_action": row["ai_action"],
        "ai_score": row["ai_score"],
        "fairness_flags": json.loads(row["fairness_flags_json"]) if row["fairness_flags_json"] else [],
        "status": row["status"],
        "reviewer_action": row["reviewer_action"],
        "reviewer_notes": row["reviewer_notes"],
        "reviewer_id": row["reviewer_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
    }
