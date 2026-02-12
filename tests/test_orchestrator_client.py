"""Tests for orchestrator shared downstream HTTP client behavior."""
from __future__ import annotations

import pytest

from services.orchestrator import client as client_mod


class _DummyResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload


@pytest.mark.asyncio
async def test_post_json_reuses_client_per_loop(monkeypatch):
    created = {"count": 0}
    closed = {"count": 0}

    class _DummyAsyncClient:
        def __init__(self):
            created["count"] += 1
            self.is_closed = False

        async def post(self, url, json, timeout):
            return _DummyResponse({"url": url, "payload": json, "timeout": timeout})

        async def aclose(self):
            if not self.is_closed:
                closed["count"] += 1
                self.is_closed = True

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    monkeypatch.setattr(client_mod, "_FAILURE_COUNTS", {})
    monkeypatch.setattr(client_mod, "_OPEN_UNTIL", {})

    first = await client_mod.post_json("http://service-a/run", {"candidate_id": "c1"})
    second = await client_mod.post_json("http://service-b/run", {"candidate_id": "c2"})

    assert first["payload"]["candidate_id"] == "c1"
    assert second["payload"]["candidate_id"] == "c2"
    assert created["count"] == 1

    await client_mod.close_http_clients()
    assert closed["count"] == 1
