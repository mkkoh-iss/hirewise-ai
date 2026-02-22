"""Audit chain integrity regression tests."""
from __future__ import annotations

import sqlite3

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _configure(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()


def test_append_only_audit_chain_detects_mid_chain_tampering(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)

    first = orchestrator_db.append_audit_chain_event(
        event_id="evt-1",
        event_type="TEST_EVENT",
        payload={"value": 1},
    )
    second = orchestrator_db.append_audit_chain_event(
        event_id="evt-2",
        event_type="TEST_EVENT",
        payload={"value": 2},
    )

    ok, message = orchestrator_db.verify_audit_chain()
    assert ok is True
    assert message == "ok"

    with sqlite3.connect(orchestrator_db.DB_PATH) as conn:
        conn.execute(
            "UPDATE audit_events_chain SET payload_json = ? WHERE event_id = ?",
            ('{"value":999}', first["event_id"]),
        )
        conn.commit()

    ok_after_tamper, tamper_message = orchestrator_db.verify_audit_chain()
    assert ok_after_tamper is False
    assert (
        "payload_digest mismatch" in tamper_message
        or "hash mismatch" in tamper_message
        or "prev_hash mismatch" in tamper_message
    )

    # Restore first event payload so the second assertion isolates prev_hash tampering.
    with sqlite3.connect(orchestrator_db.DB_PATH) as conn:
        conn.execute(
            "UPDATE audit_events_chain SET payload_json = ? WHERE event_id = ?",
            ('{\"value\":1}', first["event_id"]),
        )
        conn.commit()

    with sqlite3.connect(orchestrator_db.DB_PATH) as conn:
        conn.execute(
            "UPDATE audit_events_chain SET prev_hash = ? WHERE event_id = ?",
            ("0" * 64, second["event_id"]),
        )
        conn.commit()

    ok_after_prev_hash_tamper, prev_hash_tamper_message = orchestrator_db.verify_audit_chain()
    assert ok_after_prev_hash_tamper is False
    assert "prev_hash mismatch" in prev_hash_tamper_message or "hash mismatch" in prev_hash_tamper_message
