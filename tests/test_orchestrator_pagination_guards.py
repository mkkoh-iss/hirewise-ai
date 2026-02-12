"""Dedicated CI guards for high-offset pagination behavior."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


@pytest.mark.parametrize(
    "path",
    [
        "/api/matches",
        "/api/screenings",
        "/api/reviews",
    ],
)
def test_high_offset_requests_require_cursor(monkeypatch, tmp_path, path: str):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "KEYSET_OFFSET_THRESHOLD_ROWS", 0)

    client = TestClient(orchestrator_app.app)

    page_one = client.get(f"{path}?page=1&page_size=1")
    assert page_one.status_code == 200

    page_two = client.get(f"{path}?page=2&page_size=1")
    assert page_two.status_code == 400
    detail = page_two.json()["detail"]
    assert detail["error_code"] == "PAGINATION_CURSOR_REQUIRED"
