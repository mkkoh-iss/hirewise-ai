"""Backlog item testability contract and CRUD tests."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _ui_client(monkeypatch) -> TestClient:
    api_key = "u" * 24
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", api_key)
    return TestClient(orchestrator_app.app, headers={"X-API-Key": api_key})


# ---------------------------------------------------------------------------
# Phase 2.3: Backlog testability contract
# ---------------------------------------------------------------------------


def test_computed_backlog_items_have_required_fields(monkeypatch, tmp_path):
    """Every item from _build_ui_prioritized_backlog must have non-empty
    success_metric and test_selector fields."""
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    # Provide totals that trigger all backlog rules.
    totals_map = {
        "rage_click": 12,
        "backtrack": 8,
        "form_error": 5,
        "error_shown": 3,
        "loading_shown": 4,
        "empty_state_viewed": 2,
        "search_submit": 1,
    }
    funnel = {"conversion_rate": 0.65, "steps": []}
    friction_hotspots = [{"route": "/ui/admin/jobs", "signal_total": 10, "sessions": 5, "signal_rate": 2.0, "primary_signal": "rage_click"}]
    repeated_steps = [{"step": "form_submit", "step_label": "Submit Form", "total": 20}]

    backlog = orchestrator_app._build_ui_prioritized_backlog(
        total_sessions=50,
        totals_map=totals_map,
        funnel=funnel,
        friction_hotspots=friction_hotspots,
        repeated_steps=repeated_steps,
        median_time_to_first_action_ms=6000,
    )

    assert len(backlog) > 0, "Expected at least one backlog item"
    for item in backlog:
        assert item.get("success_metric"), f"Item '{item['item_id']}' missing success_metric"
        assert item.get("test_selector"), f"Item '{item['item_id']}' missing test_selector"
        assert item.get("item_id"), "Item missing item_id"
        assert item.get("title"), "Item missing title"
        assert item.get("priority_score") is not None, "Item missing priority_score"


def test_computed_backlog_items_cover_expected_rule_ids(monkeypatch, tmp_path):
    """When all signal types are present, the expected item_ids are generated."""
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    totals_map = {
        "rage_click": 10,
        "backtrack": 5,
        "form_error": 3,
        "error_shown": 2,
        "loading_shown": 2,
        "empty_state_viewed": 1,
        "search_submit": 1,
    }
    funnel = {"conversion_rate": 0.7, "steps": []}
    friction_hotspots = [{"route": "/ui/admin", "signal_total": 5, "sessions": 10, "signal_rate": 0.5, "primary_signal": "rage_click"}]
    repeated_steps = [{"step": "nav_click", "step_label": "Nav Click", "total": 15}]

    backlog = orchestrator_app._build_ui_prioritized_backlog(
        total_sessions=30,
        totals_map=totals_map,
        funnel=funnel,
        friction_hotspots=friction_hotspots,
        repeated_steps=repeated_steps,
        median_time_to_first_action_ms=5000,
    )

    item_ids = {item["item_id"] for item in backlog}
    expected_ids = {
        "discoverability-hidden-controls",
        "navigation-backtrack",
        "validation-recovery",
        "time-to-first-action",
        "system-status-feedback",
        "empty-state-next-step",
        "repeated-step-optimization",
    }
    assert expected_ids.issubset(item_ids), f"Missing item_ids: {expected_ids - item_ids}"


# ---------------------------------------------------------------------------
# CRUD lifecycle tests
# ---------------------------------------------------------------------------


def test_backlog_item_crud_lifecycle(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    # Create
    item = orchestrator_db.create_ui_backlog_item(
        item_id="test-item-1",
        title="Test Backlog Item",
        problem_statement="Test problem",
        success_metric="Reduce errors by 50%",
        test_selector=".test-selector",
    )
    assert item["item_id"] == "test-item-1"

    # List
    items = orchestrator_db.list_ui_backlog_items(status="open")
    assert any(i["item_id"] == "test-item-1" for i in items)

    # Get
    fetched = orchestrator_db.get_ui_backlog_item("test-item-1")
    assert fetched is not None
    assert fetched["title"] == "Test Backlog Item"
    assert fetched["test_selector"] == ".test-selector"

    # Update
    updated = orchestrator_db.update_ui_backlog_item("test-item-1", status="in_progress")
    assert updated is not None
    assert updated["status"] == "in_progress"

    # Soft delete
    deleted = orchestrator_db.delete_ui_backlog_item("test-item-1")
    assert deleted is True

    # Verify archived
    archived = orchestrator_db.get_ui_backlog_item("test-item-1")
    assert archived is not None
    assert archived["status"] == "archived"

    # Not in open list
    open_items = orchestrator_db.list_ui_backlog_items(status="open")
    assert not any(i["item_id"] == "test-item-1" for i in open_items)

    # In archived list
    archived_items = orchestrator_db.list_ui_backlog_items(status="archived")
    assert any(i["item_id"] == "test-item-1" for i in archived_items)


def test_backlog_item_upsert_preserves_manual_override(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    # Create initial item
    orchestrator_db.create_ui_backlog_item(
        item_id="upsert-test",
        title="Original Title",
        priority_score=10,
    )

    # Set manual override
    orchestrator_db.update_ui_backlog_item("upsert-test", manual_priority_override=15)

    # Upsert (re-create) should update computed fields but not wipe manual override
    orchestrator_db.create_ui_backlog_item(
        item_id="upsert-test",
        title="Updated Title",
        priority_score=12,
    )

    item = orchestrator_db.get_ui_backlog_item("upsert-test")
    assert item is not None
    assert item["title"] == "Updated Title"
    assert item["priority_score"] == 12
    # manual_priority_override should be preserved (ON CONFLICT only updates listed columns)
    assert item["manual_priority_override"] == 15


# ---------------------------------------------------------------------------
# API endpoint tests
# ---------------------------------------------------------------------------


def test_backlog_api_list_returns_200(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    response = client.get("/api/admin/ux/backlog")
    assert response.status_code == 200
    data = response.json()
    assert "items" in data
    assert "count" in data
    assert isinstance(data["items"], list)


def test_backlog_api_create_returns_201(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    response = client.post(
        "/api/admin/ux/backlog",
        json={
            "item_id": "api-test-1",
            "title": "API Test Item",
            "success_metric": "Reduce rage clicks by 30%",
            "test_selector": ".api-test",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["item_id"] == "api-test-1"


def test_backlog_api_create_requires_item_id(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    response = client.post(
        "/api/admin/ux/backlog",
        json={"title": "Missing ID"},
    )
    assert response.status_code == 400


def test_backlog_api_patch_updates_status(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    client.post(
        "/api/admin/ux/backlog",
        json={"item_id": "patch-test", "title": "Patch Test"},
    )

    response = client.patch(
        "/api/admin/ux/backlog/patch-test",
        json={"status": "in_progress"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "in_progress"


def test_backlog_api_patch_nonexistent_returns_404(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    response = client.patch(
        "/api/admin/ux/backlog/nonexistent",
        json={"status": "done"},
    )
    assert response.status_code == 404


def test_backlog_api_delete_soft_deletes(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    client.post(
        "/api/admin/ux/backlog",
        json={"item_id": "delete-test", "title": "Delete Test"},
    )

    response = client.delete("/api/admin/ux/backlog/delete-test")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "archived"

    # Verify not in open list
    list_response = client.get("/api/admin/ux/backlog")
    items = list_response.json()["items"]
    assert not any(i["item_id"] == "delete-test" for i in items)


def test_backlog_api_delete_nonexistent_returns_404(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    response = client.delete("/api/admin/ux/backlog/nonexistent")
    assert response.status_code == 404


def test_backlog_api_requires_admin_role(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    # Set an API key so the auth middleware enforces authentication
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "s" * 24)
    # Disable loginless mode so unauthenticated requests fail
    monkeypatch.setattr(orchestrator_app, "LOGINLESS_MODE_ENABLED", False)
    # Client without auth headers
    unauthenticated = TestClient(orchestrator_app.app)

    response = unauthenticated.get("/api/admin/ux/backlog")
    assert response.status_code in (401, 403)
