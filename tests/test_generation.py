"""Unit tests for GPT-5 candidate generation."""
from __future__ import annotations

import json

import pytest

from services.orchestrator import generation as generation_mod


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


@pytest.mark.asyncio
async def test_generate_candidates_success(monkeypatch):
    payload = json.dumps(
        [
            {
                "candidate_name": "Test Name",
                "role_target": "Data Analyst",
                "location": "Austin, TX",
                "experience_years": 3,
                "skills": ["SQL", "Python"],
                "resume_text": "Test resume content",
            }
        ],
        ensure_ascii=True,
    )
    monkeypatch.setattr(
        generation_mod,
        "get_openai_client",
        lambda: _DummyClient(payload),
    )
    monkeypatch.setattr(
        generation_mod,
        "get_openai_settings",
        lambda: {"model": "gpt-5"},
    )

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
    monkeypatch.setattr(
        generation_mod,
        "get_openai_client",
        lambda: _DummyClient(payload),
    )
    monkeypatch.setattr(
        generation_mod,
        "get_openai_settings",
        lambda: {"model": "gpt-5"},
    )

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
    monkeypatch.setattr(
        generation_mod,
        "get_openai_client",
        lambda: _DummyLegacyClient(payload),
    )
    monkeypatch.setattr(
        generation_mod,
        "get_openai_settings",
        lambda: {"model": "gpt-5"},
    )

    draft = await generation_mod.generate_job_draft(max_description_chars=2000)
    assert draft.title == "Backend Engineer"
    assert "FastAPI" in draft.mandatory_skills


@pytest.mark.asyncio
async def test_generate_candidates_openai_missing(monkeypatch):
    monkeypatch.setattr(generation_mod, "get_openai_client", lambda: None)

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
    monkeypatch.setattr(generation_mod, "get_openai_client", lambda: None)

    with pytest.raises(generation_mod.GenerationError) as exc:
        await generation_mod.generate_job_draft(max_description_chars=2000)
    assert exc.value.code == "OPENAI_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_generate_candidates_legacy_chat_fallback(monkeypatch):
    payload = json.dumps(
        [
            {
                "candidate_name": "Legacy Name",
                "role_target": "Data Analyst",
                "location": "Remote",
                "experience_years": 5,
                "skills": ["SQL", "Python"],
                "resume_text": "Legacy path resume",
            }
        ],
        ensure_ascii=True,
    )
    monkeypatch.setattr(
        generation_mod,
        "get_openai_client",
        lambda: _DummyLegacyClient(payload),
    )
    monkeypatch.setattr(
        generation_mod,
        "get_openai_settings",
        lambda: {"model": "gpt-5"},
    )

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
