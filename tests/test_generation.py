"""Unit tests for GPT-4o candidate generation."""
from __future__ import annotations

import json

import pytest

from services.orchestrator import generation as generation_mod
from shared import openai_client


class _DummyResponse:
    def __init__(self, payload: str) -> None:
        self.output_text = payload


class _DummyResponses:
    def __init__(self, payload: str) -> None:
        self._payload = payload

    async def create(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return _DummyResponse(self._payload)


class _DummyClient:
    def __init__(self, payload: str) -> None:
        self.responses = _DummyResponses(payload)


class _SequencedResponses:
    def __init__(self, payloads: list[str]) -> None:
        self._payloads = payloads
        self.calls = 0

    async def create(self, *args, **kwargs):  # noqa: ANN002, ANN003
        index = min(self.calls, len(self._payloads) - 1)
        self.calls += 1
        return _DummyResponse(self._payloads[index])


class _SequencedClient:
    def __init__(self, payloads: list[str]) -> None:
        self.responses = _SequencedResponses(payloads)


class _DummyChatMessage:
    def __init__(self, content: str) -> None:
        self.content = content


class _DummyChatChoice:
    def __init__(self, content: str) -> None:
        self.message = _DummyChatMessage(content)


class _DummyChatCompletion:
    def __init__(self, content: str) -> None:
        self.choices = [_DummyChatChoice(content)]


class _DummyChatCompletions:
    def __init__(self, payload: str) -> None:
        self._payload = payload

    async def create(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return _DummyChatCompletion(self._payload)


class _DummyLegacyClient:
    def __init__(self, payload: str) -> None:
        self.chat = type("ChatNS", (), {"completions": _DummyChatCompletions(payload)})()


def _patch_openai_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = {
        "model": "gpt-5.4-2026-03-05",
        "required_model": "gpt-5.4-2026-03-05",
        "reasoning_effort": "xhigh",
        "analysis_strict": True,
        "exact_model_required": True,
    }
    monkeypatch.setattr(generation_mod, "get_openai_settings", lambda: settings)
    monkeypatch.setattr(openai_client, "get_openai_settings", lambda: settings)


def _patch_generation_client(
    monkeypatch: pytest.MonkeyPatch,
    factory,
) -> None:
    monkeypatch.setattr(generation_mod, "get_openai_client_with_timeout", factory)


def _capture_timeout_and_return_client(captured: dict[str, object], client: object):
    def _factory(timeout: float):
        captured["timeout"] = timeout
        return client

    return _factory


@pytest.mark.asyncio
async def test_generate_candidates_success(monkeypatch):
    payload = json.dumps(
        {
            "candidates": [
                {
                    "candidate_name": "Test Name",
                    "role_target": "Data Analyst",
                    "location": "Austin, TX",
                    "experience_years": 3,
                    "skills": ["SQL", "Python"],
                    "resume_text": "Test resume content",
                }
            ]
        },
        ensure_ascii=True,
    )
    _patch_generation_client(monkeypatch, lambda timeout: _DummyClient(payload))
    _patch_openai_settings(monkeypatch)

    request = generation_mod.GenerationRequest(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=3,
        skills=["SQL"],
        location="Austin, TX",
        count=1,
    )
    candidates = await generation_mod.generate_candidates(request, max_resume_chars=2000)
    assert len(candidates) == 1
    assert candidates[0].candidate_name == "Test Name"


@pytest.mark.asyncio
async def test_generate_job_draft_success(monkeypatch):
    payload = json.dumps(
        {
            "title": "Senior Data Engineer",
            "description": "Build analytics pipelines and improve data quality.",
            "mandatory_skills": ["Python", "SQL", "Airflow"],
            "preferred_skills": ["dbt", "Snowflake"],
        },
        ensure_ascii=True,
    )
    _patch_generation_client(monkeypatch, lambda timeout: _DummyClient(payload))
    _patch_openai_settings(monkeypatch)

    draft = await generation_mod.generate_job_draft(max_description_chars=2000)
    assert draft.title == "Senior Data Engineer"
    assert "analytics pipelines" in draft.description
    assert "Python" in draft.mandatory_skills


@pytest.mark.asyncio
async def test_generate_job_draft_legacy_chat_fallback(monkeypatch):
    payload = json.dumps(
        {
            "title": "Backend Engineer",
            "description": "Build APIs and maintain backend services.",
            "mandatory_skills": ["Python", "FastAPI"],
            "preferred_skills": ["PostgreSQL"],
        },
        ensure_ascii=True,
    )
    _patch_generation_client(monkeypatch, lambda timeout: _DummyLegacyClient(payload))
    _patch_openai_settings(monkeypatch)

    draft = await generation_mod.generate_job_draft(max_description_chars=2000)
    assert draft.title == "Backend Engineer"
    assert "FastAPI" in draft.mandatory_skills


@pytest.mark.asyncio
async def test_generate_candidates_openai_missing(monkeypatch):
    _patch_generation_client(monkeypatch, lambda timeout: None)

    request = generation_mod.GenerationRequest(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=3,
        skills=["SQL"],
        location="Austin, TX",
        count=1,
    )
    with pytest.raises(generation_mod.GenerationError) as exc:
        await generation_mod.generate_candidates(request, max_resume_chars=2000)
    assert exc.value.code == "OPENAI_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_generate_job_draft_openai_missing(monkeypatch):
    _patch_generation_client(monkeypatch, lambda timeout: None)

    with pytest.raises(generation_mod.GenerationError) as exc:
        await generation_mod.generate_job_draft(max_description_chars=2000)
    assert exc.value.code == "OPENAI_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_generate_candidates_legacy_chat_fallback(monkeypatch):
    payload = json.dumps(
        {
            "candidates": [
                {
                    "candidate_name": "Legacy Name",
                    "role_target": "Data Analyst",
                    "location": "Remote",
                    "experience_years": 5,
                    "skills": ["SQL", "Python"],
                    "resume_text": "Legacy path resume",
                }
            ]
        },
        ensure_ascii=True,
    )
    _patch_generation_client(monkeypatch, lambda timeout: _DummyLegacyClient(payload))
    _patch_openai_settings(monkeypatch)

    request = generation_mod.GenerationRequest(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=5,
        skills=["SQL"],
        location="Remote",
        count=1,
    )
    candidates = await generation_mod.generate_candidates(request, max_resume_chars=2000)
    assert len(candidates) == 1
    assert candidates[0].candidate_name == "Legacy Name"


@pytest.mark.asyncio
async def test_generate_candidates_retries_once_for_invalid_response(monkeypatch):
    valid_payload = json.dumps(
        {
            "candidates": [
                {
                    "candidate_name": "Recovered Name",
                    "role_target": "Data Analyst",
                    "location": "Remote",
                    "experience_years": 2,
                    "skills": ["SQL"],
                    "resume_text": "Recovered response payload",
                }
            ]
        },
        ensure_ascii=True,
    )
    client = _SequencedClient(["not-json", valid_payload])
    _patch_generation_client(monkeypatch, lambda timeout: client)
    _patch_openai_settings(monkeypatch)
    monkeypatch.setenv("OPENAI_INVALID_RESPONSE_MAX_RETRIES", "1")

    request = generation_mod.GenerationRequest(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=2,
        skills=["SQL"],
        location="Remote",
        count=1,
    )
    candidates = await generation_mod.generate_candidates(request, max_resume_chars=2000)
    assert len(candidates) == 1
    assert candidates[0].candidate_name == "Recovered Name"
    assert client.responses.calls == 2


@pytest.mark.asyncio
async def test_generate_job_draft_invalid_response_exposes_reason(monkeypatch):
    _patch_generation_client(monkeypatch, lambda timeout: _DummyClient("[]"))
    _patch_openai_settings(monkeypatch)
    monkeypatch.setenv("OPENAI_INVALID_RESPONSE_MAX_RETRIES", "0")

    with pytest.raises(generation_mod.GenerationError) as exc:
        await generation_mod.generate_job_draft(max_description_chars=2000)
    assert exc.value.code == "OPENAI_INVALID_RESPONSE"
    assert exc.value.detail == "wrong_type"


@pytest.mark.asyncio
async def test_summarize_resume_text_for_storage_success(monkeypatch):
    payload = json.dumps({"resume_text": "Summarized resume text"}, ensure_ascii=True)
    _patch_generation_client(monkeypatch, lambda timeout: _DummyClient(payload))
    _patch_openai_settings(monkeypatch)

    summary = await generation_mod.summarize_resume_text_for_storage(
        extracted_resume_text="Raw parsed resume text",
        max_resume_chars=2000,
    )
    assert summary == "Summarized resume text"


@pytest.mark.asyncio
async def test_summarize_resume_text_for_storage_retries_invalid_response(monkeypatch):
    payload = json.dumps({"resume_text": "Recovered summary"}, ensure_ascii=True)
    client = _SequencedClient(["not-json", payload])
    _patch_generation_client(monkeypatch, lambda timeout: client)
    _patch_openai_settings(monkeypatch)
    monkeypatch.setenv("OPENAI_INVALID_RESPONSE_MAX_RETRIES", "1")

    summary = await generation_mod.summarize_resume_text_for_storage(
        extracted_resume_text="Raw parsed resume text",
        max_resume_chars=2000,
    )
    assert summary == "Recovered summary"
    assert client.responses.calls == 2


@pytest.mark.asyncio
async def test_generate_job_draft_uses_generation_runtime_overrides(monkeypatch):
    _patch_openai_settings(monkeypatch)
    client = object()
    captured: dict[str, object] = {}

    monkeypatch.setenv("OPENAI_GENERATION_TIMEOUT_SECS", "135")
    monkeypatch.setenv("OPENAI_GENERATION_REASONING_EFFORT", "medium")
    monkeypatch.setenv("OPENAI_JOB_GENERATION_MAX_OUTPUT_TOKENS", "2600")
    _patch_generation_client(
        monkeypatch,
        _capture_timeout_and_return_client(captured, client),
    )

    async def _fake_request_structured_response(**kwargs):  # noqa: ANN003
        captured.update(kwargs)
        return {
            "title": "Applied Research Platform Engineer",
            "description": "Own platform systems for research workflows.",
            "mandatory_skills": ["Python", "Distributed Systems"],
            "preferred_skills": ["Kubernetes"],
        }

    monkeypatch.setattr(generation_mod, "_request_structured_response", _fake_request_structured_response)

    draft = await generation_mod.generate_job_draft(max_description_chars=2000)

    assert draft.title == "Applied Research Platform Engineer"
    assert captured["timeout"] == 135.0
    assert captured["client"] is client
    assert captured["reasoning_effort"] == "medium"
    assert captured["allow_reasoning_override"] is True
    assert captured["max_output_tokens"] == 2600


@pytest.mark.asyncio
async def test_generate_candidates_uses_generation_timeout_and_low_reasoning_fallback(monkeypatch):
    _patch_openai_settings(monkeypatch)
    client = object()
    captured: dict[str, object] = {}

    monkeypatch.setenv("OPENAI_GENERATION_TIMEOUT_SECS", "bad-timeout")
    monkeypatch.setenv("OPENAI_GENERATION_REASONING_EFFORT", "unsupported")
    _patch_generation_client(
        monkeypatch,
        _capture_timeout_and_return_client(captured, client),
    )

    async def _fake_request_structured_response(**kwargs):  # noqa: ANN003
        captured.update(kwargs)
        return {
            "candidates": [
                {
                    "candidate_name": "Jules Mercer",
                    "role_target": "Data Analyst",
                    "location": "Remote",
                    "experience_years": 4,
                    "skills": ["SQL", "Python"],
                    "resume_text": "Resume body",
                }
            ]
        }

    monkeypatch.setattr(generation_mod, "_request_structured_response", _fake_request_structured_response)

    request = generation_mod.GenerationRequest(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=4,
        skills=["SQL"],
        location="Remote",
        count=1,
    )
    candidates = await generation_mod.generate_candidates(request, max_resume_chars=2000)

    assert len(candidates) == 1
    assert captured["timeout"] == 90.0
    assert captured["client"] is client
    assert captured["reasoning_effort"] == "low"
    assert captured["allow_reasoning_override"] is True
