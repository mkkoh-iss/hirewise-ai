"""OpenAI client helpers for GPT-based agents."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from openai import AsyncOpenAI, OpenAIError

_DEFAULT_MODEL = "gpt-5.2-2025-12-11"
_DEFAULT_TIMEOUT_SECS = 30
_DEFAULT_MAX_RETRIES = 2
_DEFAULT_REASONING_EFFORT = "xhigh"
_ALLOWED_REASONING_EFFORTS = {"none", "low", "medium", "high", "xhigh"}
_ANALYSIS_STRICT_DEFAULT = False
_GPT52_REQUIRED_DEFAULT = False

_client: Optional[AsyncOpenAI] = None
_custom_timeout_clients: Dict[float, AsyncOpenAI] = {}


class OpenAIRuntimeError(RuntimeError):
    """Typed runtime error for model misconfiguration or unavailability."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code).strip().upper() or "MODEL_RUNTIME_MISCONFIG"


class _CompatResponse:
    def __init__(self, output_text: str) -> None:
        self.output_text = output_text


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def get_openai_settings() -> Dict[str, Any]:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    model = os.getenv("OPENAI_MODEL", _DEFAULT_MODEL).strip() or _DEFAULT_MODEL
    timeout = float(os.getenv("OPENAI_TIMEOUT_SECS", str(_DEFAULT_TIMEOUT_SECS)))
    max_retries = int(os.getenv("OPENAI_MAX_RETRIES", str(_DEFAULT_MAX_RETRIES)))
    reasoning_effort = os.getenv("OPENAI_REASONING_EFFORT", _DEFAULT_REASONING_EFFORT).strip().lower()
    if not reasoning_effort:
        reasoning_effort = _DEFAULT_REASONING_EFFORT
    gpt52_required = _env_bool("OPENAI_GPT52_REQUIRED", _GPT52_REQUIRED_DEFAULT)
    analysis_strict = _env_bool("OPENAI_ANALYSIS_STRICT", _ANALYSIS_STRICT_DEFAULT)
    return {
        "api_key": api_key,
        "model": model,
        "timeout": timeout,
        "max_retries": max_retries,
        "reasoning_effort": reasoning_effort,
        "gpt52_required": gpt52_required,
        "analysis_strict": analysis_strict,
    }


def validate_openai_runtime_config() -> None:
    settings = get_openai_settings()
    model = str(settings.get("model") or "").strip()
    reasoning_effort = str(settings.get("reasoning_effort") or "").strip().lower()
    gpt52_required = bool(settings.get("gpt52_required"))
    analysis_strict = bool(settings.get("analysis_strict"))
    if reasoning_effort not in _ALLOWED_REASONING_EFFORTS:
        allowed = ", ".join(sorted(_ALLOWED_REASONING_EFFORTS))
        raise OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            f"OPENAI_REASONING_EFFORT must be one of: {allowed}",
        )
    if gpt52_required and model != _DEFAULT_MODEL:
        raise OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            f"OPENAI_MODEL must be {_DEFAULT_MODEL} when OPENAI_GPT52_REQUIRED=true",
        )
    if analysis_strict and reasoning_effort != _DEFAULT_REASONING_EFFORT:
        raise OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "OPENAI_ANALYSIS_STRICT=true requires OPENAI_REASONING_EFFORT=xhigh",
        )
    if analysis_strict and not str(settings.get("api_key") or "").strip():
        raise OpenAIRuntimeError(
            "MODEL_UNAVAILABLE",
            "OPENAI_ANALYSIS_STRICT=true requires OPENAI_API_KEY",
        )
    _validate_legacy_model_overrides(
        model=model,
        gpt52_required=gpt52_required,
        analysis_strict=analysis_strict,
    )


def _validate_legacy_model_overrides(*, model: str, gpt52_required: bool, analysis_strict: bool) -> None:
    legacy_model_vars = ("LLM_MODEL", "MATCHING_LLM_MODEL")
    for env_name in legacy_model_vars:
        configured = os.getenv(env_name, "").strip()
        if not configured:
            continue
        if analysis_strict and configured != model:
            raise OpenAIRuntimeError(
                "MODEL_RUNTIME_MISCONFIG",
                f"{env_name} must be unset or equal to OPENAI_MODEL when OPENAI_ANALYSIS_STRICT=true",
            )
        if gpt52_required and configured != _DEFAULT_MODEL:
            raise OpenAIRuntimeError(
                "MODEL_RUNTIME_MISCONFIG",
                f"{env_name} must be unset or equal to {_DEFAULT_MODEL} when OPENAI_GPT52_REQUIRED=true",
            )

    localization_model = os.getenv("LOCALIZATION_TRANSLATION_MODEL", "").strip()
    if localization_model:
        if analysis_strict and localization_model != model:
            raise OpenAIRuntimeError(
                "MODEL_RUNTIME_MISCONFIG",
                "LOCALIZATION_TRANSLATION_MODEL must be unset or equal to OPENAI_MODEL when OPENAI_ANALYSIS_STRICT=true",
            )
        if gpt52_required and localization_model != _DEFAULT_MODEL:
            raise OpenAIRuntimeError(
                "MODEL_RUNTIME_MISCONFIG",
                f"LOCALIZATION_TRANSLATION_MODEL must be unset or equal to {_DEFAULT_MODEL} when OPENAI_GPT52_REQUIRED=true",
            )


def get_openai_client() -> Optional[AsyncOpenAI]:
    global _client
    settings = get_openai_settings()
    if not settings["api_key"]:
        return None

    if _client is None:
        _client = AsyncOpenAI(
            api_key=settings["api_key"],
            timeout=settings["timeout"],
            max_retries=settings["max_retries"],
        )
    return _client


def get_openai_client_with_timeout(timeout_secs: float) -> Optional[AsyncOpenAI]:
    """Return an OpenAI client configured with a custom timeout.

    Reuses cached clients per timeout value to avoid creating new clients
    on every call. Falls back to the default client when the requested
    timeout matches the global setting.
    """
    settings = get_openai_settings()
    if not settings["api_key"]:
        return None
    if timeout_secs == settings["timeout"]:
        return get_openai_client()
    if timeout_secs not in _custom_timeout_clients:
        _custom_timeout_clients[timeout_secs] = AsyncOpenAI(
            api_key=settings["api_key"],
            timeout=timeout_secs,
            max_retries=settings["max_retries"],
        )
    return _custom_timeout_clients[timeout_secs]


def require_openai_client() -> AsyncOpenAI:
    """Return configured OpenAI client or raise explicit runtime error."""
    validate_openai_runtime_config()
    client = get_openai_client()
    if client is None:
        raise OpenAIRuntimeError("MODEL_UNAVAILABLE", "OpenAI client is unavailable")
    return client


def extract_response_text(response: Any) -> Optional[str]:
    if response is None:
        return None

    output_text = getattr(response, "output_text", None)
    if isinstance(output_text, str) and output_text.strip():
        return output_text

    output = getattr(response, "output", None)
    if not output:
        return None

    for item in output:
        content = getattr(item, "content", None)
        if not content:
            continue
        for block in content:
            text = getattr(block, "text", None)
            if isinstance(text, str) and text.strip():
                return text
    return None


def _extract_chat_content(message_content: Any) -> Optional[str]:
    if isinstance(message_content, str):
        cleaned = message_content.strip()
        return cleaned if cleaned else None
    if isinstance(message_content, list):
        chunks: list[str] = []
        for block in message_content:
            if isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str) and text.strip():
                    chunks.append(text.strip())
        if chunks:
            return "\n".join(chunks)
    return None


def _resolved_reasoning_effort(reasoning_effort: str | None) -> str:
    if isinstance(reasoning_effort, str) and reasoning_effort.strip():
        effort = reasoning_effort.strip().lower()
    else:
        effort = str(get_openai_settings().get("reasoning_effort") or "").strip().lower()
    if not effort:
        effort = _DEFAULT_REASONING_EFFORT
    if effort not in _ALLOWED_REASONING_EFFORTS:
        allowed = ", ".join(sorted(_ALLOWED_REASONING_EFFORTS))
        raise RuntimeError(f"OPENAI_REASONING_EFFORT must be one of: {allowed}")
    return effort


def _omit_sampling_params_for_model(*, model: str, reasoning_effort: str) -> bool:
    return model.startswith("gpt-5") and reasoning_effort != "none"


async def create_model_response(
    *,
    client: AsyncOpenAI,
    model: str,
    system_prompt: str,
    user_text: str,
    temperature: float,
    max_output_tokens: int,
    reasoning_effort: str | None = None,
    schema_name: str | None = None,
    schema: Dict[str, Any] | None = None,
) -> Any:
    """Create a model response with optional JSON-schema constraints.

    Uses Responses API when available, and falls back to Chat Completions for
    older OpenAI SDK versions that do not expose ``client.responses``.
    """

    responses_api = getattr(client, "responses", None)
    resolved_reasoning_effort = _resolved_reasoning_effort(reasoning_effort)
    omit_sampling = _omit_sampling_params_for_model(model=model, reasoning_effort=resolved_reasoning_effort)
    settings = get_openai_settings()
    analysis_strict = bool(settings.get("analysis_strict"))
    gpt52_required = bool(settings.get("gpt52_required"))
    expected_model = str(settings.get("model") or "").strip()
    if analysis_strict and expected_model and model != expected_model:
        raise OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "Model override is not allowed when OPENAI_ANALYSIS_STRICT=true",
        )
    if gpt52_required and model != _DEFAULT_MODEL:
        raise OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            f"OPENAI_GPT52_REQUIRED=true only allows model {_DEFAULT_MODEL}",
        )
    if analysis_strict and resolved_reasoning_effort != _DEFAULT_REASONING_EFFORT:
        raise OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "OPENAI_ANALYSIS_STRICT=true requires reasoning_effort=xhigh on all calls",
        )

    if responses_api is not None and hasattr(responses_api, "create"):
        kwargs: Dict[str, Any] = {
            "model": model,
            "input": [
                {
                    "role": "system",
                    "content": [{"type": "input_text", "text": system_prompt}],
                },
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": user_text}],
                },
            ],
            "max_output_tokens": max_output_tokens,
        }
        if not omit_sampling:
            kwargs["temperature"] = temperature
        if resolved_reasoning_effort != "none":
            kwargs["reasoning"] = {"effort": resolved_reasoning_effort}
        if schema is not None:
            kwargs["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": schema_name or "response_schema",
                    "schema": schema,
                    "strict": True,
                }
            }
        return await responses_api.create(**kwargs)

    # Compatibility path for older SDK versions.
    compat_system_prompt = system_prompt
    if schema is not None:
        compat_system_prompt += (
            "\nReturn only raw JSON (no markdown, no commentary) matching this schema exactly:\n"
            + json.dumps(schema, ensure_ascii=True, separators=(",", ":"))
        )

    completion_request: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": compat_system_prompt},
            {"role": "user", "content": user_text},
        ],
        # GPT-5 chat completions expect max_completion_tokens.
        "max_completion_tokens": max_output_tokens,
    }
    if not omit_sampling:
        completion_request["temperature"] = temperature
    if resolved_reasoning_effort != "none":
        completion_request["reasoning_effort"] = resolved_reasoning_effort
    if isinstance(schema, dict) and schema.get("type") == "object":
        completion_request["response_format"] = {"type": "json_object"}
    completion = await client.chat.completions.create(**completion_request)
    choices = getattr(completion, "choices", None) or []
    if not choices:
        return _CompatResponse("")
    message = getattr(choices[0], "message", None)
    if message is None:
        return _CompatResponse("")
    content = _extract_chat_content(getattr(message, "content", None)) or ""
    return _CompatResponse(content)


def safe_json_loads(text: str) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(data, dict):
        return data
    return None


__all__ = [
    "OpenAIError",
    "OpenAIRuntimeError",
    "create_model_response",
    "get_openai_settings",
    "validate_openai_runtime_config",
    "get_openai_client",
    "require_openai_client",
    "extract_response_text",
    "safe_json_loads",
]
