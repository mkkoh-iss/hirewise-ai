"""Tests for OpenAI reasoning-effort runtime helpers."""
from __future__ import annotations

import types

import pytest

from shared import analysis_runtime
from shared import openai_client
from shared import openai_runtime_contract


class _DummyResponse:
    def __init__(self, output_text: str) -> None:
        self.output_text = output_text


class _IncompleteResponse:
    def __init__(self, reason: str) -> None:
        self.status = "incomplete"
        self.output_text = ""
        self.output = []
        self.incomplete_details = types.SimpleNamespace(reason=reason)


def _patch_runtime_settings(
    monkeypatch: pytest.MonkeyPatch,
    *,
    model: str = "gpt-5.4-2026-03-05",
    reasoning_effort: str = "xhigh",
    analysis_strict: bool = False,
    exact_model_required: bool = False,
) -> None:
    monkeypatch.setattr(
        openai_client,
        "get_openai_settings",
        lambda: {
            "model": model,
            "required_model": model,
            "reasoning_effort": reasoning_effort,
            "analysis_strict": analysis_strict,
            "exact_model_required": exact_model_required,
        },
    )


@pytest.mark.asyncio
async def test_responses_api_uses_reasoning_and_omits_sampling_for_gpt5(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_runtime_settings(monkeypatch, analysis_strict=True, exact_model_required=True)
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
async def test_responses_api_keeps_temperature_when_reasoning_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_runtime_settings(monkeypatch, analysis_strict=False, exact_model_required=False)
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
async def test_responses_api_allows_reasoning_override_for_structured_agents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_runtime_settings(monkeypatch, analysis_strict=True, exact_model_required=True)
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
        temperature=0.0,
        max_output_tokens=64,
        reasoning_effort="none",
        allow_reasoning_override=True,
    )

    assert isinstance(result, _DummyResponse)
    assert "reasoning" not in captured


@pytest.mark.asyncio
async def test_responses_api_raises_runtime_misconfig_when_output_budget_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_runtime_settings(monkeypatch, analysis_strict=False, exact_model_required=False)

    class _Responses:
        async def create(self, **_kwargs):
            return _IncompleteResponse("max_output_tokens")

    client = types.SimpleNamespace(responses=_Responses())
    with pytest.raises(openai_client.OpenAIRuntimeError, match="max_output_tokens"):
        await openai_client.create_model_response(
            client=client,
            model="gpt-5.4-2026-03-05",
            system_prompt="system",
            user_text="user",
            temperature=0.0,
            max_output_tokens=64,
            reasoning_effort="none",
            allow_reasoning_override=True,
        )


@pytest.mark.asyncio
async def test_output_budget_exhaustion_maps_to_runtime_misconfig(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_runtime_settings(monkeypatch, analysis_strict=False, exact_model_required=False)

    class _Responses:
        async def create(self, **_kwargs):
            return _IncompleteResponse("max_output_tokens")

    client = types.SimpleNamespace(responses=_Responses())
    with pytest.raises(openai_client.OpenAIRuntimeError) as excinfo:
        await openai_client.create_model_response(
            client=client,
            model="gpt-5.4-2026-03-05",
            system_prompt="system",
            user_text="user",
            temperature=0.0,
            max_output_tokens=64,
            reasoning_effort="none",
            allow_reasoning_override=True,
        )

    assert analysis_runtime.map_error_code(excinfo.value) == analysis_runtime.ERROR_MODEL_RUNTIME_MISCONFIG


@pytest.mark.asyncio
async def test_chat_fallback_sets_reasoning_effort_and_omits_temperature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_runtime_settings(monkeypatch, analysis_strict=True, exact_model_required=True)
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
    assert settings["model"] == openai_runtime_contract.DEFAULT_OPENAI_MODEL
    assert settings["required_model"] == openai_runtime_contract.DEFAULT_OPENAI_MODEL
    assert settings["reasoning_effort"] == openai_runtime_contract.DEFAULT_OPENAI_REASONING_EFFORT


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


def test_validate_runtime_rejects_removed_gpt52_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")
    monkeypatch.setenv("OPENAI_GPT52_REQUIRED", "true")

    with pytest.raises(openai_client.OpenAIRuntimeError, match="OPENAI_GPT52_REQUIRED"):
        openai_client.validate_openai_runtime_config()


def test_validate_runtime_rejects_required_model_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")

    with pytest.raises(openai_client.OpenAIRuntimeError, match="OPENAI_REQUIRED_MODEL"):
        openai_client.validate_openai_runtime_config()


def test_map_error_code_classifies_invalid_json_schema() -> None:
    exc = openai_client.OpenAIError(
        "Error code: 400 - {'error': {'message': 'invalid_json_schema', 'param': 'text.format.schema'}}"
    )
    assert analysis_runtime.map_error_code(exc) == analysis_runtime.ERROR_MODEL_SCHEMA_INVALID
