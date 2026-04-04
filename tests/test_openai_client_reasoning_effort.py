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


class _CompletedResponse:
    def __init__(self, output_text: str) -> None:
        self.status = "completed"
        self.output_text = output_text
        self.output = []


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
async def test_responses_api_preserves_non_budget_incomplete_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_runtime_settings(monkeypatch, analysis_strict=False, exact_model_required=False)

    class _Responses:
        async def create(self, **_kwargs):
            return _IncompleteResponse("content_filter")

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

    runtime = analysis_runtime.build_analysis_runtime(
        model="gpt-5.4-2026-03-05",
        reasoning_effort="none",
        latency_ms=12,
        status="degraded",
        error_code=analysis_runtime.map_error_code(excinfo.value),
        error_detail=str(excinfo.value),
    )

    assert runtime["response_status"] == "incomplete"
    assert runtime["incomplete_reason"] == "content_filter"
    assert runtime["failure_bucket"] == analysis_runtime.FAILURE_BUCKET_INCOMPLETE_RESPONSE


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


def test_validate_openai_runtime_config_accepts_any_effort_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """validate_openai_runtime_config is now a no-op; invalid effort values are not rejected at startup."""
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "ultra")
    # Should not raise -- validation is intentionally disabled.
    openai_client.validate_openai_runtime_config()


def test_get_openai_settings_uses_new_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("OPENAI_REQUIRED_MODEL", raising=False)
    settings = openai_client.get_openai_settings()
    assert settings["model"] == openai_runtime_contract.DEFAULT_OPENAI_MODEL
    assert settings["required_model"] == openai_runtime_contract.DEFAULT_OPENAI_MODEL
    assert settings["reasoning_effort"] == openai_runtime_contract.DEFAULT_OPENAI_REASONING_EFFORT


def test_validate_runtime_skips_legacy_override_check_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """validate_openai_runtime_config is now a no-op; legacy LLM_MODEL conflicts are no longer caught at startup."""
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")

    # Should not raise -- validation is intentionally disabled.
    openai_client.validate_openai_runtime_config()


def test_validate_runtime_skips_model_mismatch_check_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """validate_openai_runtime_config is now a no-op; model mismatches are no longer caught at startup."""
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")

    # Should not raise -- validation is intentionally disabled.
    openai_client.validate_openai_runtime_config()


def test_validate_runtime_accepts_exact_gpt54_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")

    openai_client.validate_openai_runtime_config()


def test_validate_runtime_skips_removed_gpt52_flag_check_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """validate_openai_runtime_config is now a no-op; deprecated OPENAI_GPT52_REQUIRED is no longer caught."""
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")
    monkeypatch.setenv("OPENAI_GPT52_REQUIRED", "true")

    # Should not raise -- validation is intentionally disabled.
    openai_client.validate_openai_runtime_config()


def test_validate_runtime_skips_required_model_override_check_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """validate_openai_runtime_config is now a no-op; required-model overrides are no longer caught."""
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "true")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "xhigh")

    # Should not raise -- validation is intentionally disabled.
    openai_client.validate_openai_runtime_config()


def test_map_error_code_classifies_invalid_json_schema() -> None:
    exc = openai_client.OpenAIError(
        "Error code: 400 - {'error': {'message': 'invalid_json_schema', 'param': 'text.format.schema'}}"
    )
    assert analysis_runtime.map_error_code(exc) == analysis_runtime.ERROR_MODEL_SCHEMA_INVALID


@pytest.mark.asyncio
async def test_create_model_response_wraps_invalid_request_schema_with_failure_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_runtime_settings(monkeypatch, analysis_strict=False, exact_model_required=False)

    class _Responses:
        async def create(self, **_kwargs):
            raise openai_client.OpenAIError(
                "Error code: 400 - {'error': {'message': 'invalid_json_schema', 'param': 'text.format.schema'}}"
            )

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
            schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
        )

    runtime = analysis_runtime.build_analysis_runtime(
        model="gpt-5.4-2026-03-05",
        reasoning_effort="none",
        latency_ms=9,
        status="degraded",
        error_code=analysis_runtime.map_error_code(excinfo.value),
        error_detail=str(excinfo.value),
    )

    assert excinfo.value.code == analysis_runtime.ERROR_MODEL_SCHEMA_INVALID
    assert "failure_bucket=invalid_request_schema" in str(excinfo.value)
    assert runtime["failure_bucket"] == analysis_runtime.FAILURE_BUCKET_INVALID_REQUEST_SCHEMA


def test_model_schema_invalid_detail_includes_response_status_and_excerpt() -> None:
    detail = openai_client.model_schema_invalid_detail(
        response=_CompletedResponse('{"summary": invalid json'),
        raw_text='{"summary": invalid json',
    )

    assert "MODEL_SCHEMA_INVALID" in detail
    assert "failure_bucket=accepted_unparseable_output" in detail
    assert "status=completed" in detail
    assert 'raw_output=\'{"summary": invalid json\'' in detail


def test_model_schema_invalid_detail_reports_empty_output() -> None:
    detail = openai_client.model_schema_invalid_detail(
        response=_IncompleteResponse("max_output_tokens"),
        raw_text="",
    )

    assert "status=incomplete" in detail
    assert "incomplete_reason=max_output_tokens" in detail
    assert "raw_output=<empty>" in detail


def test_build_analysis_runtime_classifies_unparseable_output_bucket() -> None:
    runtime = analysis_runtime.build_analysis_runtime(
        model="gpt-5.4-2026-03-05",
        reasoning_effort="none",
        latency_ms=5,
        status="degraded",
        error_code=analysis_runtime.ERROR_MODEL_SCHEMA_INVALID,
        error_detail=openai_client.model_schema_invalid_detail(
            response=_CompletedResponse('{"summary": invalid json'),
            raw_text='{"summary": invalid json',
        ),
    )

    assert runtime["response_status"] == "completed"
    assert runtime["failure_bucket"] == analysis_runtime.FAILURE_BUCKET_ACCEPTED_UNPARSEABLE_OUTPUT
