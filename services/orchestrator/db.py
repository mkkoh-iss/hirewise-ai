"""SQLite audit logging for orchestrator."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Dict, Any
from datetime import datetime, timezone


DB_PATH = Path(os.getenv("ORCHESTRATOR_DB_PATH", "orchestrator.db"))


def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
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
        conn.commit()


def log_audit(trace_id: str, job_id: str, candidate_id: str, payload: Dict[str, Any]) -> None:
    created_at = datetime.now(timezone.utc).isoformat()
    payload_json = json.dumps(payload, ensure_ascii=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (trace_id, job_id, candidate_id, payload, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (trace_id, job_id, candidate_id, payload_json, created_at),
        )
        conn.commit()
