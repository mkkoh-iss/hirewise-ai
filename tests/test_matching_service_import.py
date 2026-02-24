"""Regression test for matching service module import dependencies."""
from __future__ import annotations

import importlib

from fastapi.testclient import TestClient

import services.matching.app as matching_app


def test_matching_service_imports_successfully():
    module = importlib.import_module("services.matching.app")
    assert hasattr(module, "app")


def test_matching_prefs_get_accepts_role_family(monkeypatch):
    monkeypatch.setattr(
        matching_app,
        "get_preferences",
        lambda role_family=None: {"role_family": role_family or "generalist"},
    )
    client = TestClient(matching_app.app)
    response = client.get("/prefs?role_family=engineering")
    assert response.status_code == 200
    assert response.json()["role_family"] == "engineering"


def test_matching_prefs_post_supports_role_family_payload(monkeypatch):
    captured: dict[str, object] = {}

    def _fake_set_preferences(new_prefs: dict, role_family: str | None = None) -> None:
        captured["prefs"] = dict(new_prefs)
        captured["role_family"] = role_family

    monkeypatch.setattr(matching_app, "set_preferences", _fake_set_preferences)
    client = TestClient(matching_app.app)
    response = client.post(
        "/prefs",
        json={
            "role_family": "data",
            "weights": {"skills_mandatory": 51.0, "skills_preferred": 19.0},
        },
    )
    assert response.status_code == 200
    assert captured["role_family"] == "data"
    assert captured["prefs"] == {"skills_mandatory": 51.0, "skills_preferred": 19.0}
