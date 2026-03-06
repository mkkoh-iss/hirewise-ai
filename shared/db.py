"""SQLite persistence for SSE audit artifacts."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from shared.canonical import canonical_dumps, digest_sha256_hex, hash_chain_value
from shared.schemas import AuditEvent


DB_PATH = Path(os.getenv("SSE_AUDIT_DB_PATH", "sse_audit.db"))


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_events_chain (
                event_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                payload_digest TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                hash TEXT NOT NULL,
                canonical_event_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_anchors (
                anchor_date TEXT PRIMARY KEY,
                merkle_root TEXT NOT NULL,
                anchor_uri TEXT NOT NULL,
                signed_anchor TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_audit_events_created_at
            ON audit_events_chain(created_at DESC)
            """
        )
        conn.commit()


def append_audit_event(event: AuditEvent, payload: dict[str, Any]) -> AuditEvent:
    with _connect() as conn:
        prev = conn.execute(
            "SELECT hash FROM audit_events_chain ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        prev_hash = str(prev["hash"]) if prev else ""

        payload_digest = digest_sha256_hex(canonical_dumps(payload).encode("utf-8"))
        event_without_hash = {
            "event_id": event.event_id,
            "timestamp": event.timestamp,
            "actor_type": event.actor_type,
            "actor_id": event.actor_id,
            "job_id": event.job_id,
            "candidate_id": event.candidate_id,
            "event_type": event.event_type,
            "payload_digest": payload_digest,
            "prev_hash": prev_hash,
        }
        current_hash = hash_chain_value(prev_hash, event_without_hash, payload_digest)
        canonical_event_json = canonical_dumps({**event_without_hash, "hash": current_hash})

        conn.execute(
            """
            INSERT INTO audit_events_chain(event_id, event_type, payload_digest, prev_hash, hash, canonical_event_json, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.event_type,
                payload_digest,
                prev_hash,
                current_hash,
                canonical_event_json,
                event.timestamp,
            ),
        )
        conn.commit()

    return AuditEvent(
        event_id=event.event_id,
        timestamp=event.timestamp,
        actor_type=event.actor_type,
        actor_id=event.actor_id,
        job_id=event.job_id,
        candidate_id=event.candidate_id,
        event_type=event.event_type,
        payload_digest=payload_digest,
        prev_hash=prev_hash,
        hash=current_hash,
    )


def list_audit_events() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT event_id, event_type, payload_digest, prev_hash, hash, canonical_event_json, created_at FROM audit_events_chain ORDER BY created_at ASC, rowid ASC"
        ).fetchall()
    return [dict(row) for row in rows]


def verify_audit_chain() -> tuple[bool, str]:
    rows = list_audit_events()
    prev_hash = ""
    for row in rows:
        canonical_event = json.loads(row["canonical_event_json"])
        expected_without_hash = dict(canonical_event)
        expected_hash = str(expected_without_hash.pop("hash", ""))
        if str(expected_without_hash.get("prev_hash", "")) != prev_hash:
            return False, f"prev_hash mismatch for event {row['event_id']}"
        recomputed = hash_chain_value(
            prev_hash,
            expected_without_hash,
            str(expected_without_hash.get("payload_digest", "")),
        )
        if recomputed != expected_hash:
            return False, f"hash mismatch for event {row['event_id']}"
        prev_hash = expected_hash
    return True, "ok"


def create_daily_anchor(anchor_uri_prefix: str = "local://anchor") -> dict[str, Any]:
    rows = list_audit_events()
    merkle_material = "".join(row["hash"] for row in rows)
    merkle_root = digest_sha256_hex(merkle_material.encode("utf-8")) if merkle_material else ""
    anchor_date = date.today().isoformat()
    signed_anchor = f"unsigned:{merkle_root}"
    created_at = utc_now_iso()
    anchor_uri = f"{anchor_uri_prefix}/{anchor_date}"

    with _connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO audit_anchors(anchor_date, merkle_root, anchor_uri, signed_anchor, created_at)
            VALUES(?, ?, ?, ?, ?)
            """,
            (anchor_date, merkle_root, anchor_uri, signed_anchor, created_at),
        )
        conn.commit()

    return {
        "anchor_date": anchor_date,
        "merkle_root": merkle_root,
        "anchor_uri": anchor_uri,
        "signed_anchor": signed_anchor,
        "created_at": created_at,
    }
