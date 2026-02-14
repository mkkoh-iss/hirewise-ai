"""Tests for endpoint latency metrics collection."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _cursor(created_at: str, row_id: int) -> str:
    payload = json.dumps({"created_at": created_at, "id": row_id}, separators=(",", ":"), ensure_ascii=True)
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")
    return encoded.rstrip("=")


def test_latency_metrics_snapshot_includes_target_endpoints(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    now_cursor = _cursor(datetime.now(timezone.utc).isoformat(), 999999)

    # Offset mode samples.
    assert client.get("/api/matches?page=1&page_size=1").status_code == 200
    assert client.get("/api/screenings?page=1&page_size=1").status_code == 200
    assert client.get("/api/reviews?page=1&page_size=1").status_code == 200

    # Keyset mode samples.
    assert client.get(f"/api/matches?page=1&page_size=1&cursor={now_cursor}").status_code == 200
    assert client.get(f"/api/screenings?page=1&page_size=1&cursor={now_cursor}").status_code == 200
    assert client.get(f"/api/reviews?page=1&page_size=1&cursor={now_cursor}").status_code == 200

    metrics_resp = client.get("/api/perf/latency")
    assert metrics_resp.status_code == 200
    metrics_payload = metrics_resp.json()
    assert metrics_payload["enabled"] is True
    assert metrics_payload["window_size"] >= 1

    metrics = metrics_payload["metrics"]
    assert "GET /api/matches" in metrics
    assert "GET /api/screenings" in metrics
    assert "GET /api/reviews" in metrics
    assert "offset" in metrics["GET /api/matches"]
    assert "keyset" in metrics["GET /api/matches"]

    sample = metrics["GET /api/matches"]["offset"]
    for field in ("count", "avg_ms", "p50_ms", "p95_ms", "p99_ms", "max_ms", "last_ms"):
        assert field in sample


def test_latency_metrics_requires_sensitive_access(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "_can_access_sensitive_fields", lambda _request: False)

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/perf/latency")
    assert resp.status_code == 403
    assert resp.json()["detail"]["error_code"] == "SENSITIVE_ACCESS_DENIED"
