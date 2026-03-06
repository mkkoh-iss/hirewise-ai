"""Tests for shared SSE audit DB configuration."""
from __future__ import annotations

import importlib

import shared.db as shared_db


def test_shared_db_uses_sse_audit_env_only(monkeypatch, tmp_path) -> None:
    with monkeypatch.context() as env:
        env.setenv("SSE_AUDIT_DB_PATH", str(tmp_path / "custom-audit.db"))
        env.setenv("CONSTITUTION_DB_PATH", str(tmp_path / "legacy-should-be-ignored.db"))
        module = importlib.reload(shared_db)
        assert module.DB_PATH == tmp_path / "custom-audit.db"
    importlib.reload(shared_db)


def test_shared_db_does_not_fall_back_to_legacy_env(monkeypatch, tmp_path) -> None:
    with monkeypatch.context() as env:
        env.delenv("SSE_AUDIT_DB_PATH", raising=False)
        env.setenv("CONSTITUTION_DB_PATH", str(tmp_path / "legacy-should-be-ignored.db"))
        module = importlib.reload(shared_db)
        assert module.DB_PATH.name == "sse_audit.db"
        assert module.DB_PATH != tmp_path / "legacy-should-be-ignored.db"
    importlib.reload(shared_db)

