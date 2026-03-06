"""Tests for OpenAI reasoning-effort runtime helpers."""
from __future__ import annotations

import types

import pytest

from shared import openai_client


class _DummyResponse:
    def __init__(self, output_text: str) -> None:
        self.output_text = output_text


@pytest.mark.asyncio
async def test_responses_api_uses_reasoning_and_omits_sampling_for_gpt5() -> None:
    captured: dict[str, object] = {}

    class _Responses:
        async def create(self, **kwargs):
            captured.update(kwargs)
            return _DummyResponse('{"ok":true}')

    client = types.SimpleNamespace(responses=_Responses())
    result = await openai_client.create_model_response(
        client=client,
        model="gpt-5.4-2026-03-05",
        system_prompt="system",
        user_text="user",
        temperature=0.2,
        max_output_tokens=64,
        reasoning_effort="xhigh",
    )

    assert isinstance(result, _DummyResponse)
    assert captured.get("reasoning") == {"effort": "xhigh"}
    assert "temperature" not in captured


@pytest.mark.asyncio
async def test_responses_api_keeps_temperature_when_reasoning_none() -> None:
    captured: dict[str, object] = {}

    class _Responses:
        async def create(self, **kwargs):
            captured.update(kwargs)
            return _DummyResponse('{"ok":true}')

    client = types.SimpleNamespace(responses=_Responses())
    await openai_client.create_model_response(
        client=client,
        model="gpt-5.4-2026-03-05",
        system_prompt="system",
        user_text="user",
        temperature=0.3,
        max_output_tokens=64,
        reasoning_effort="none",
    )

    assert captured.get("temperature") == pytest.approx(0.3)
    assert "reasoning" not in captured


@pytest.mark.asyncio
async def test_chat_fallback_sets_reasoning_effort_and_omits_temperature() -> None:
    captured: dict[str, object] = {}

    class _ChatCompletions:
        async def create(self, **kwargs):
            captured.update(kwargs)
            message = types.SimpleNamespace(content='{"summary":"ok","key_points":[],"evidence_citations":[]}')
            choice = types.SimpleNamespace(message=message)
            return types.SimpleNamespace(choices=[choice])

    class _Chat:
        completions = _ChatCompletions()

    client = types.SimpleNamespace(responses=None, chat=_Chat())
    await openai_client.create_model_response(
        client=client,
        model="gpt-5.4-2026-03-05",
        system_prompt="system",
        user_text="user",
        temperature=0.2,
        max_output_tokens=64,
        reasoning_effort="xhigh",
        schema={"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]},
    )

    assert captured.get("reasoning_effort") == "xhigh"
    assert "temperature" not in captured


def test_validate_openai_runtime_config_rejects_invalid_effort(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "ultra")
    with pytest.raises(RuntimeError, match="OPENAI_REASONING_EFFORT"):
        openai_client.validate_openai_runtime_config()


def test_get_openai_settings_uses_new_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("OPENAI_REQUIRED_MODEL", raising=False)
    settings = openai_client.get_openai_settings()
    assert settings["model"] == "gpt-5.4-2026-03-05"
    assert settings["required_model"] == "gpt-5.4-2026-03-05"
    assert settings["reasoning_effort"] == "xhigh"


def test_validate_runtime_rejects_legacy_override_in_strict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")

    with pytest.raises(openai_client.OpenAIRuntimeError, match="LLM_MODEL"):
        openai_client.validate_openai_runtime_config()


def test_validate_runtime_rejects_model_mismatch_when_exact_model_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")

    with pytest.raises(openai_client.OpenAIRuntimeError, match="OPENAI_MODEL"):
        openai_client.validate_openai_runtime_config()


def test_validate_runtime_accepts_exact_gpt54_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")

    openai_client.validate_openai_runtime_config()
