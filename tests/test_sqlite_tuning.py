"""Tests for SQLite tuning validation and pragma application."""
from __future__ import annotations

import pytest

from services.orchestrator import db as orchestrator_db


def test_validate_sqlite_tuning_rejects_invalid_sync_mode(monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_SQLITE_SYNCHRONOUS_MODE", "FAST")
    with pytest.raises(RuntimeError):
        orchestrator_db.validate_sqlite_tuning_config()


def test_validate_sqlite_tuning_rejects_invalid_cache_kb(monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_SQLITE_CACHE_SIZE_KB", "-1")
    with pytest.raises(RuntimeError):
        orchestrator_db.validate_sqlite_tuning_config()


def test_sqlite_tuning_applies_pragmas(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setenv("ORCHESTRATOR_SQLITE_WAL_ENABLED", "true")
    monkeypatch.setenv("ORCHESTRATOR_SQLITE_SYNCHRONOUS_MODE", "NORMAL")
    monkeypatch.setenv("ORCHESTRATOR_SQLITE_CACHE_SIZE_KB", "1024")
    monkeypatch.setenv("ORCHESTRATOR_SQLITE_MMAP_SIZE_BYTES", "0")
    monkeypatch.setenv("ORCHESTRATOR_SQLITE_TEMP_STORE", "MEMORY")

    orchestrator_db.init_db()

    conn = orchestrator_db._connect()
    try:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        synchronous = int(conn.execute("PRAGMA synchronous").fetchone()[0])
        cache_size = int(conn.execute("PRAGMA cache_size").fetchone()[0])
        temp_store = int(conn.execute("PRAGMA temp_store").fetchone()[0])
    finally:
        conn.close()

    assert str(journal_mode).lower() == "wal"
    assert synchronous == 1  # NORMAL
    assert cache_size == -1024
    assert temp_store == 2  # MEMORY
