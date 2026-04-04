"""Regression tests for the orchestrator matching preferences proxy."""
from __future__ import annotations

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app


class _DummyResponse:
    def __init__(self, payload: dict[str, int]):
        self._payload = payload

    def json(self) -> dict[str, int]:
        return self._payload


def _client(monkeypatch) -> TestClient:
    api_key = "u" * 24
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", api_key)
    return TestClient(orchestrator_app.app, headers={"X-API-Key": api_key})


def test_api_prefs_get_proxies_matching_preferences_with_internal_auth(monkeypatch):
    captured: dict[str, object] = {}
    expected = {
        "skills_mandatory": 45,
        "skills_preferred": 15,
        "experience": 25,
        "education": 15,
    }

    class _DummyAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):  # noqa: ANN001
            return False

        async def get(self, url, headers=None):  # noqa: ANN001
            captured["url"] = url
            captured["headers"] = headers
            return _DummyResponse(expected)

    monkeypatch.setattr(orchestrator_app.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(orchestrator_app, "INTERNAL_TOKEN", "t" * 24)
    monkeypatch.setattr(orchestrator_app, "MATCHING_PREFS_URL", "http://matching:8003/prefs")

    response = _client(monkeypatch).get("/api/prefs")

    assert response.status_code == 200
    assert response.json() == expected
    assert captured == {
        "url": "http://matching:8003/prefs",
        "headers": {"X-Internal-Service-Token": "t" * 24},
    }


def test_api_prefs_post_proxies_payload_with_internal_auth(monkeypatch):
    captured: dict[str, object] = {}
    payload = {
        "skills_mandatory": 85,
        "skills_preferred": 5,
        "experience": 5,
        "education": 5,
    }

    class _DummyAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):  # noqa: ANN001
            return False

        async def post(self, url, json=None, headers=None):  # noqa: ANN001
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return _DummyResponse(payload)

    monkeypatch.setattr(orchestrator_app.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(orchestrator_app, "INTERNAL_TOKEN", "t" * 24)
    monkeypatch.setattr(orchestrator_app, "MATCHING_PREFS_URL", "http://matching:8003/prefs")

    response = _client(monkeypatch).post("/api/prefs", json=payload)

    assert response.status_code == 200
    assert response.json() == payload
    assert captured == {
        "url": "http://matching:8003/prefs",
        "json": payload,
        "headers": {"X-Internal-Service-Token": "t" * 24},
    }
