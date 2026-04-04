"""Telemetry and variant rollout tests for the UI surface."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "docs" / "UI_CONTRACT_MANIFEST.json"
TELEMETRY_JS_PATH = REPO_ROOT / "services" / "orchestrator" / "static" / "ui_telemetry.js"
STEP_REGISTRY_PATH = REPO_ROOT / "docs" / "UI_STEP_ID_REGISTRY.md"


def _manifest_mutating_actions() -> list[str]:
    payload = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return list(payload.get("mutating_form_actions") or [])


def _telemetry_action_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    pattern = re.compile(r'^\s*"(?P<path>/ui/[^"]+)":\s*"(?P<step>[a-z0-9_]+)",?\s*$')
    for line in TELEMETRY_JS_PATH.read_text(encoding="utf-8").splitlines():
        match = pattern.match(line)
        if not match:
            continue
        mapping[match.group("path")] = match.group("step")
    return mapping


def _step_registry_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    row_pattern = re.compile(r"^\|\s*`(?P<path>/ui/[^`]+)`\s*\|\s*`(?P<step>[a-z0-9_]+)`\s*\|\s*$")
    for line in STEP_REGISTRY_PATH.read_text(encoding="utf-8").splitlines():
        match = row_pattern.match(line.strip())
        if not match:
            continue
        mapping[match.group("path")] = match.group("step")
    return mapping


def _configure(monkeypatch, tmp_path) -> TestClient:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    orchestrator_db.init_db()
    return TestClient(orchestrator_app.app)


def _valid_event_payload() -> dict:
    now = datetime.now(timezone.utc)
    return {
        "events": [
            {
                "occurred_at": now.isoformat(),
                "route": "/ui/admin/jobs",
                "surface": "admin_jobs",
                "event_name": "form_submit",
                "flow_id": "jobs_create",
                "step_id": "submit",
                "entity_type": "job",
                "entity_id": "42",
                "device_class": "desktop",
                "viewport_w": 1440,
                "viewport_h": 900,
                "session_id": "session-test-001",
                "user_role": "ADMIN",
                "user_id": "1",
                "metadata": {"source": "test", "attempt": 1},
            }
        ]
    }


def test_ui_events_ingest_persists_records(monkeypatch, tmp_path):
    client = _configure(monkeypatch, tmp_path)

    page = client.get("/ui")
    assert page.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/api/ui/events",
        json=_valid_event_payload(),
        headers={"X-CSRF-Token": csrf_token},
    )
    assert response.status_code == 200
    assert response.json()["accepted"] == 1

    events = orchestrator_db.list_ui_events_window(
        start_at=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        end_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        limit=20,
    )
    assert len(events) == 1
    assert events[0]["event_name"] == "form_submit"
    assert events[0]["route"] == "/ui/admin/jobs"
    assert events[0]["user_role"] == "ADMIN"
    assert len(events[0]["session_id_hash"]) == 16


def test_ui_events_reject_invalid_event_name(monkeypatch, tmp_path):
    client = _configure(monkeypatch, tmp_path)

    page = client.get("/ui")
    assert page.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    payload = _valid_event_payload()
    payload["events"][0]["event_name"] = "unknown_event"

    response = client.post(
        "/api/ui/events",
        json=payload,
        headers={"X-CSRF-Token": csrf_token},
    )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["error_code"] == "UI_EVENT_INVALID"


def test_admin_ui_analytics_endpoints_return_funnel_and_paths(monkeypatch, tmp_path):
    client = _configure(monkeypatch, tmp_path)

    page = client.get("/ui")
    assert page.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    payload = {
        "events": [
            {
                "occurred_at": (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(),
                "route": "/ui/admin",
                "surface": "admin_dashboard",
                "event_name": "deep_link_open",
                "flow_id": "screenings",
                "step_id": "open",
                "entity_type": "",
                "entity_id": "",
                "device_class": "desktop",
                "viewport_w": 1280,
                "viewport_h": 800,
                "session_id": "sess-1",
                "user_role": "ADMIN",
                "user_id": "1",
                "metadata": {},
            },
            {
                "occurred_at": (datetime.now(timezone.utc) - timedelta(seconds=8)).isoformat(),
                "route": "/ui/admin",
                "surface": "admin_dashboard",
                "event_name": "form_submit",
                "flow_id": "screenings",
                "step_id": "queue",
                "entity_type": "screening",
                "entity_id": "99",
                "device_class": "desktop",
                "viewport_w": 1280,
                "viewport_h": 800,
                "session_id": "sess-1",
                "user_role": "ADMIN",
                "user_id": "1",
                "metadata": {},
            },
            {
                "occurred_at": (datetime.now(timezone.utc) - timedelta(seconds=6)).isoformat(),
                "route": "/ui/admin",
                "surface": "admin_dashboard",
                "event_name": "task_completed",
                "flow_id": "screenings",
                "step_id": "done",
                "entity_type": "screening",
                "entity_id": "99",
                "device_class": "desktop",
                "viewport_w": 1280,
                "viewport_h": 800,
                "session_id": "sess-1",
                "user_role": "ADMIN",
                "user_id": "1",
                "metadata": {},
            },
            {
                "occurred_at": (datetime.now(timezone.utc) - timedelta(seconds=4)).isoformat(),
                "route": "/ui/admin",
                "surface": "admin_dashboard",
                "event_name": "rage_click",
                "flow_id": "screenings",
                "step_id": "queue",
                "entity_type": "",
                "entity_id": "",
                "device_class": "desktop",
                "viewport_w": 1280,
                "viewport_h": 800,
                "session_id": "sess-2",
                "user_role": "ADMIN",
                "user_id": "2",
                "metadata": {},
            },
        ]
    }

    ingest = client.post(
        "/api/ui/events",
        json=payload,
        headers={"X-CSRF-Token": csrf_token},
    )
    assert ingest.status_code == 200
    assert ingest.json()["accepted"] == 4

    funnels = client.get(
        "/api/admin/ui-analytics/funnels?days=7&route=/ui/admin"
        "&steps=deep_link_open,form_submit,task_completed"
    )
    assert funnels.status_code == 200
    funnel_payload = funnels.json()
    assert funnel_payload["funnel"]["session_count"] >= 1
    assert funnel_payload["funnel"]["steps"][0]["step"] == "deep_link_open"

    paths = client.get("/api/admin/ui-analytics/paths?days=7&route=/ui/admin&limit=5")
    assert paths.status_code == 200
    path_payload = paths.json()
    assert isinstance(path_payload["paths"], list)
    assert "rage_click" in path_payload["friction_totals"]


def test_ui_variant_shadow_opt_in_sets_cookie(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_app, "UI_REDESIGN_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "UI_REDESIGN_SHADOW_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "UI_REDESIGN_COHORT_PERCENT", 0)

    client = _configure(monkeypatch, tmp_path)

    opt_in = client.get("/ui/admin/jobs?ui_variant=redesign")
    assert opt_in.status_code == 200
    assert "ui-variant-redesign" in opt_in.text
    assert client.cookies.get(orchestrator_app.UI_VARIANT_COOKIE_NAME) == "redesign"

    persisted = client.get("/ui/admin/jobs")
    assert persisted.status_code == 200
    assert "ui-variant-redesign" in persisted.text


def test_ui_analytics_supports_why_panel_summary_experiment_events(monkeypatch, tmp_path):
    client = _configure(monkeypatch, tmp_path)

    page = client.get("/ui/admin/reviews")
    assert page.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    now = datetime.now(timezone.utc)
    payload = {
        "events": [
            {
                "occurred_at": (now - timedelta(seconds=4)).isoformat(),
                "route": "/ui/admin/reviews",
                "surface": "admin_reviews",
                "event_name": "variant_exposed",
                "flow_id": "why_panel_summary_v1",
                "step_id": "why_panel_summary_load",
                "entity_type": "review",
                "entity_id": "1",
                "device_class": "desktop",
                "viewport_w": 1280,
                "viewport_h": 800,
                "session_id": "sess-exp-1",
                "user_role": "ADMIN",
                "user_id": "1",
                "metadata": {"variant": "treatment"},
            },
            {
                "occurred_at": (now - timedelta(seconds=2)).isoformat(),
                "route": "/ui/admin/reviews",
                "surface": "admin_reviews",
                "event_name": "variant_converted",
                "flow_id": "why_panel_summary_v1",
                "step_id": "approve-level-2",
                "entity_type": "review",
                "entity_id": "1",
                "device_class": "desktop",
                "viewport_w": 1280,
                "viewport_h": 800,
                "session_id": "sess-exp-1",
                "user_role": "ADMIN",
                "user_id": "1",
                "metadata": {"variant": "treatment"},
            },
        ]
    }
    ingest = client.post(
        "/api/ui/events",
        json=payload,
        headers={"X-CSRF-Token": csrf_token},
    )
    assert ingest.status_code == 200
    assert ingest.json()["accepted"] == 2

    funnels = client.get(
        "/api/admin/ui-analytics/funnels?days=7&route=/ui/admin/reviews"
        "&flow_id=why_panel_summary_v1&steps=variant_exposed,variant_converted"
    )
    assert funnels.status_code == 200
    payload = funnels.json()
    assert payload["funnel"]["steps"][0]["step"] == "variant_exposed"
    assert payload["funnel"]["steps"][1]["step"] == "variant_converted"


def test_manifest_actions_are_covered_by_explicit_telemetry_step_ids():
    actions = _manifest_mutating_actions()
    mapping = _telemetry_action_map()

    missing = sorted(action for action in actions if action not in mapping)
    assert not missing, f"Missing telemetry action-step mappings for: {missing}"


def test_step_registry_matches_telemetry_action_map_for_manifest_actions():
    actions = _manifest_mutating_actions()
    telemetry_map = _telemetry_action_map()
    registry_map = _step_registry_map()

    mismatches: list[str] = []
    for action in actions:
        telemetry_step = telemetry_map.get(action)
        registry_step = registry_map.get(action)
        if telemetry_step != registry_step:
            mismatches.append(
                f"{action}: telemetry={telemetry_step!r}, registry={registry_step!r}"
            )

    assert not mismatches, "Step registry mismatches detected: " + "; ".join(mismatches)
