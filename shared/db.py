"""SQLite persistence for constitution authority and SSE artifacts."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from shared.canonical import canonical_dumps, digest_sha256_hex, hash_chain_value
from shared.schemas import AuditEvent


DB_PATH = Path(os.getenv("CONSTITUTION_DB_PATH", "constitution.db"))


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
            CREATE TABLE IF NOT EXISTS constitution_artifacts (
                version TEXT PRIMARY KEY,
                hash TEXT NOT NULL,
                signature TEXT NOT NULL,
                effective_at TEXT NOT NULL,
                approved_by_json TEXT NOT NULL,
                storage_uri TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS public_keys (
                key_id TEXT PRIMARY KEY,
                algorithm TEXT NOT NULL,
                public_key_pem TEXT NOT NULL,
                status TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT,
                revoked_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sse_recommendation_archive (
                package_id TEXT PRIMARY KEY,
                digest TEXT NOT NULL,
                key_id TEXT NOT NULL,
                constitution_hash TEXT NOT NULL,
                signed_envelope_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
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


def upsert_public_key(
    *,
    key_id: str,
    algorithm: str,
    public_key_pem: str,
    status: str,
    valid_from: str,
    valid_to: str | None,
    revoked_at: str | None,
) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO public_keys(key_id, algorithm, public_key_pem, status, valid_from, valid_to, revoked_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key_id) DO UPDATE SET
                algorithm = excluded.algorithm,
                public_key_pem = excluded.public_key_pem,
                status = excluded.status,
                valid_from = excluded.valid_from,
                valid_to = excluded.valid_to,
                revoked_at = excluded.revoked_at
            """,
            (key_id, algorithm, public_key_pem, status, valid_from, valid_to, revoked_at),
        )
        conn.commit()


def list_public_keys() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM public_keys ORDER BY key_id ASC").fetchall()
    return [dict(row) for row in rows]


def get_public_key(key_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM public_keys WHERE key_id = ?", (key_id,)).fetchone()
    return dict(row) if row else None


def upsert_constitution_artifact(
    *,
    version: str,
    hash_value: str,
    signature: str,
    effective_at: str,
    approved_by: list[dict[str, Any]],
    storage_uri: str,
) -> None:
    now = utc_now_iso()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO constitution_artifacts(version, hash, signature, effective_at, approved_by_json, storage_uri, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(version) DO UPDATE SET
                hash = excluded.hash,
                signature = excluded.signature,
                effective_at = excluded.effective_at,
                approved_by_json = excluded.approved_by_json,
                storage_uri = excluded.storage_uri
            """,
            (version, hash_value, signature, effective_at, json.dumps(approved_by, ensure_ascii=True), storage_uri, now),
        )
        conn.commit()


def list_constitution_artifacts() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM constitution_artifacts ORDER BY effective_at DESC, version DESC"
        ).fetchall()
    artifacts: list[dict[str, Any]] = []
    for row in rows:
        payload = dict(row)
        payload["approved_by"] = json.loads(payload.pop("approved_by_json") or "[]")
        artifacts.append(payload)
    return artifacts


def get_constitution_artifact(version: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM constitution_artifacts WHERE version = ?", (version,)).fetchone()
    if not row:
        return None
    payload = dict(row)
    payload["approved_by"] = json.loads(payload.pop("approved_by_json") or "[]")
    return payload


def archive_signed_envelope(*, package_id: str, digest: str, key_id: str, constitution_hash: str, envelope: dict[str, Any]) -> None:
    now = utc_now_iso()
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO sse_recommendation_archive(package_id, digest, key_id, constitution_hash, signed_envelope_json, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (package_id, digest, key_id, constitution_hash, json.dumps(envelope, ensure_ascii=True), now),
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
