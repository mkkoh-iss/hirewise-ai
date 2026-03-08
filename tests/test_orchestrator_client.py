"""Tests for orchestrator shared downstream HTTP client behavior."""
from __future__ import annotations

import socket

import httpx
import pytest

from services.orchestrator import client as client_mod


class _DummyResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload


class _DummyStreamResponse:
    def __init__(self, lines):
        self._lines = list(lines)

    def raise_for_status(self) -> None:
        return None

    def aiter_lines(self):
        class _AsyncLineIterator:
            def __init__(self, lines):
                self._lines = iter(lines)

            def __aiter__(self):
                return self

            async def __anext__(self):
                try:
                    return next(self._lines)
                except StopIteration as exc:
                    raise StopAsyncIteration from exc

        return _AsyncLineIterator(self._lines)


class _DummyStreamContext:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, exc_type, exc, tb):  # noqa: ANN001
        return False


@pytest.mark.asyncio
async def test_post_json_reuses_client_per_loop(monkeypatch):
    created = {"count": 0}
    closed = {"count": 0}
    captured_headers: list[dict[str, str] | None] = []

    class _DummyAsyncClient:
        def __init__(self):
            created["count"] += 1
            self.is_closed = False

        async def post(self, url, json, timeout, headers=None):
            captured_headers.append(headers)
            return _DummyResponse({"url": url, "payload": json, "timeout": timeout})

        async def aclose(self):
            if not self.is_closed:
                closed["count"] += 1
                self.is_closed = True

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    monkeypatch.setattr(client_mod, "_FAILURE_COUNTS", {})
    monkeypatch.setattr(client_mod, "_OPEN_UNTIL", {})
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "t" * 24)

    first = await client_mod.post_json("http://service-a/run", {"candidate_id": "c1"})
    second = await client_mod.post_json("http://service-b/run", {"candidate_id": "c2"})

    assert first["payload"]["candidate_id"] == "c1"
    assert second["payload"]["candidate_id"] == "c2"
    assert created["count"] == 1
    assert captured_headers[0] == {"X-Internal-Service-Token": "t" * 24}
    assert captured_headers[1] == {"X-Internal-Service-Token": "t" * 24}

    await client_mod.close_http_clients()
    assert closed["count"] == 1


@pytest.mark.asyncio
async def test_post_json_skips_internal_auth_header_when_token_missing(monkeypatch):
    class _DummyAsyncClient:
        is_closed = False

        async def post(self, url, json, timeout, headers=None):  # noqa: ANN001
            return _DummyResponse({"url": url, "payload": json, "headers": headers})

        async def aclose(self):
            self.is_closed = True

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    monkeypatch.setattr(client_mod, "_FAILURE_COUNTS", {})
    monkeypatch.setattr(client_mod, "_OPEN_UNTIL", {})
    monkeypatch.delenv("INTERNAL_SERVICE_AUTH_TOKEN", raising=False)

    result = await client_mod.post_json("http://service-a/run", {"candidate_id": "c1"})
    assert result["headers"] == {}


@pytest.mark.asyncio
async def test_post_json_falls_back_to_localhost_when_docker_service_host_unresolvable(monkeypatch):
    attempts: list[str] = []

    class _DummyAsyncClient:
        is_closed = False

        async def post(self, url, json, timeout, headers=None):  # noqa: ANN001
            attempts.append(url)
            if url == "http://job-requirement:8001/run":
                raise socket.gaierror(-2, "Name or service not known")
            return _DummyResponse({"url": url, "payload": json, "headers": headers})

        async def aclose(self):
            self.is_closed = True

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    monkeypatch.setattr(client_mod, "_FAILURE_COUNTS", {})
    monkeypatch.setattr(client_mod, "_OPEN_UNTIL", {})
    monkeypatch.setattr(client_mod, "_running_in_container", lambda: False)
    monkeypatch.setenv("ORCHESTRATOR_HTTP_MAX_RETRIES", "0")
    monkeypatch.setenv("ORCHESTRATOR_HTTP_LOCALHOST_FALLBACK", "true")

    result = await client_mod.post_json("http://job-requirement:8001/run", {"candidate_id": "c1"})
    assert result["url"] == "http://localhost:8001/run"
    assert attempts == ["http://job-requirement:8001/run", "http://localhost:8001/run"]


@pytest.mark.asyncio
async def test_post_json_returns_actionable_dns_error_when_host_unresolvable(monkeypatch):
    class _DummyAsyncClient:
        is_closed = False

        async def post(self, url, json, timeout, headers=None):  # noqa: ANN001
            raise socket.gaierror(-2, "Name or service not known")

        async def aclose(self):
            self.is_closed = True

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    monkeypatch.setattr(client_mod, "_FAILURE_COUNTS", {})
    monkeypatch.setattr(client_mod, "_OPEN_UNTIL", {})
    monkeypatch.setattr(client_mod, "_running_in_container", lambda: False)
    monkeypatch.setenv("ORCHESTRATOR_HTTP_MAX_RETRIES", "0")
    monkeypatch.setenv("ORCHESTRATOR_HTTP_LOCALHOST_FALLBACK", "false")

    with pytest.raises(RuntimeError, match="Could not resolve downstream host 'job-requirement'"):
        await client_mod.post_json("http://job-requirement:8001/run", {"candidate_id": "c1"})


@pytest.mark.asyncio
async def test_post_json_does_not_retry_non_retryable_http_400(monkeypatch):
    attempts: list[str] = []

    class _DummyAsyncClient:
        is_closed = False

        async def post(self, url, json, timeout, headers=None):  # noqa: ANN001
            attempts.append(url)
            request = httpx.Request("POST", url)
            response = httpx.Response(400, request=request)
            raise httpx.HTTPStatusError("bad request", request=request, response=response)

        async def aclose(self):
            self.is_closed = True

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    monkeypatch.setattr(client_mod, "_FAILURE_COUNTS", {})
    monkeypatch.setattr(client_mod, "_OPEN_UNTIL", {})
    monkeypatch.setenv("ORCHESTRATOR_HTTP_MAX_RETRIES", "2")

    with pytest.raises(client_mod.DownstreamServiceError) as excinfo:
        await client_mod.post_json("http://service-a/run", {"candidate_id": "c1"})

    assert attempts == ["http://service-a/run"]
    assert excinfo.value.retryable is False
    assert excinfo.value.reason_code == "DOWNSTREAM_HTTP_400"


@pytest.mark.asyncio
async def test_post_json_reports_retry_callback_for_retryable_failures(monkeypatch):
    attempts: list[str] = []
    retry_events: list[dict[str, object]] = []

    class _DummyAsyncClient:
        def __init__(self):
            self.is_closed = False

        async def post(self, url, json, timeout, headers=None):  # noqa: ANN001
            attempts.append(url)
            if len(attempts) == 1:
                raise httpx.ConnectError("temporary network issue", request=httpx.Request("POST", url))
            return _DummyResponse({"ok": True})

        async def aclose(self):
            self.is_closed = True

    async def _on_retry(event):  # noqa: ANN001
        retry_events.append(event)

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    monkeypatch.setattr(client_mod, "_FAILURE_COUNTS", {})
    monkeypatch.setattr(client_mod, "_OPEN_UNTIL", {})
    monkeypatch.setenv("ORCHESTRATOR_HTTP_MAX_RETRIES", "2")

    result = await client_mod.post_json("http://service-a/run", {"candidate_id": "c1"}, on_retry=_on_retry)

    assert result["ok"] is True
    assert attempts == ["http://service-a/run", "http://service-a/run"]
    assert len(retry_events) == 1
    assert retry_events[0]["reason_code"] == "DOWNSTREAM_TRANSPORT_ERROR"
    assert retry_events[0]["retryable"] is True
    assert retry_events[0]["attempt_number"] == 1
    assert retry_events[0]["next_attempt_number"] == 2


@pytest.mark.asyncio
async def test_post_sse_json_stream_returns_final_payload_and_forwards_events(monkeypatch):
    captured_urls: list[str] = []
    forwarded_events: list[dict] = []

    class _DummyAsyncClient:
        is_closed = False

        def stream(self, method, url, json, timeout, headers=None):  # noqa: ANN001
            captured_urls.append(url)
            lines = [
                "event: round_started",
                (
                    "data: {\"event_type\":\"round_started\",\"phase\":\"initial_analysis\","
                    "\"payload\":{\"round_index\":1}}"
                ),
                "",
                "event: final_result",
                (
                    "data: {\"event_type\":\"final_result\",\"payload\":{\"package\":{\"decision\":\"ESCALATE\"}}}"
                ),
                "",
            ]
            return _DummyStreamContext(_DummyStreamResponse(lines))

        async def aclose(self):
            self.is_closed = True

    async def _on_event(event):  # noqa: ANN001
        forwarded_events.append(event)

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    monkeypatch.setattr(client_mod, "_FAILURE_COUNTS", {})
    monkeypatch.setattr(client_mod, "_OPEN_UNTIL", {})

    result = await client_mod.post_sse_json_stream(
        "http://sse:8102/sse/evaluate-v2-stream",
        {"candidate_id": "cand-1"},
        on_event=_on_event,
    )

    assert captured_urls == ["http://sse:8102/sse/evaluate-v2-stream"]
    assert len(forwarded_events) == 1
    assert forwarded_events[0]["event_type"] == "round_started"
    assert result["package"]["decision"] == "ESCALATE"


@pytest.mark.asyncio
async def test_post_sse_json_stream_raises_on_error_event(monkeypatch):
    class _DummyAsyncClient:
        is_closed = False

        def stream(self, method, url, json, timeout, headers=None):  # noqa: ANN001
            lines = [
                "event: error",
                "data: {\"event_type\":\"error\",\"payload\":{\"status_code\":500}}",
                "",
            ]
            return _DummyStreamContext(_DummyStreamResponse(lines))

        async def aclose(self):
            self.is_closed = True

    async def _on_event(_event):  # noqa: ANN001
        return None

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", _DummyAsyncClient)
    monkeypatch.setattr(client_mod, "_CLIENTS", {})
    monkeypatch.setattr(client_mod, "_FAILURE_COUNTS", {})
    monkeypatch.setattr(client_mod, "_OPEN_UNTIL", {})
    monkeypatch.setenv("ORCHESTRATOR_HTTP_MAX_RETRIES", "0")

    with pytest.raises(RuntimeError, match="error event"):
        await client_mod.post_sse_json_stream(
            "http://sse:8102/sse/evaluate-v2-stream",
            {"candidate_id": "cand-1"},
            on_event=_on_event,
        )
