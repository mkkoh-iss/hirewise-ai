"""Tests for Matching preferences API endpoints."""
from __future__ import annotations

from fastapi.testclient import TestClient

from services.matching import app as matching_app_module
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER


def _auth_headers() -> dict:
    return {INTERNAL_SERVICE_AUTH_HEADER: "s" * 24}


def test_prefs_requires_valid_internal_token(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    client = TestClient(matching_app_module.app)

    missing = client.get("/prefs")
    assert missing.status_code == 401
    assert missing.json()["detail"]["error_code"] == "INTERNAL_AUTH_FAILED"

    wrong = client.get("/prefs", headers={INTERNAL_SERVICE_AUTH_HEADER: "wrong-token"})
    assert wrong.status_code == 401
    assert wrong.json()["detail"]["error_code"] == "INTERNAL_AUTH_FAILED"


def test_prefs_returns_current_preferences(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    monkeypatch.setattr(
        matching_app_module,
        "get_preferences",
        lambda: {
            "skills_mandatory": 45,
            "skills_preferred": 15,
            "experience": 25,
            "education": 15,
        },
    )
    client = TestClient(matching_app_module.app)

    response = client.get("/prefs", headers=_auth_headers())
    assert response.status_code == 200
    assert response.json() == {
        "skills_mandatory": 45,
        "skills_preferred": 15,
        "experience": 25,
        "education": 15,
    }


def test_prefs_updates_preferences(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    captured: dict[str, dict] = {}

    def _set_preferences(prefs: dict) -> None:
        captured["prefs"] = prefs

    monkeypatch.setattr(matching_app_module, "set_preferences", _set_preferences)
    client = TestClient(matching_app_module.app)

    payload = {
        "skills_mandatory": 40,
        "skills_preferred": 20,
        "experience": 30,
        "education": 10,
    }

    response = client.post("/prefs", json=payload, headers=_auth_headers())
    assert response.status_code == 200
    assert response.json() == payload
    assert captured["prefs"] == payload


def test_prefs_rejects_invalid_weight_sum(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    client = TestClient(matching_app_module.app)

    payload = {
        "skills_mandatory": 60,
        "skills_preferred": 20,
        "experience": 30,
        "education": 10,
    }

    response = client.post("/prefs", json=payload, headers=_auth_headers())
    assert response.status_code == 422

def test_prefs_rejects_missing_component(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    client = TestClient(matching_app_module.app)

    payload = {
        "skills_mandatory": 40,
        "experience": 40,
        "education": 10,
    }

    response = client.post("/prefs", json=payload, headers=_auth_headers())
    assert response.status_code == 422


def test_prefs_rejects_out_of_range_values(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    client = TestClient(matching_app_module.app)

    payload = {
        "skills_mandatory": 40,
        "skills_preferred": 30,
        "experience": 40,
        "education": -10,
    }

    response = client.post("/prefs", json=payload, headers=_auth_headers())
    assert response.status_code == 422