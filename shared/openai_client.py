"""OpenAI client helpers for GPT-based agents."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from openai import AsyncOpenAI, OpenAIError
from shared.llm_logger import log_llm_call
from shared.openai_runtime_contract import (
    ALLOWED_OPENAI_REASONING_EFFORTS,
    DEFAULT_OPENAI_MODEL,
    DEFAULT_OPENAI_REASONING_EFFORT,
    build_openai_runtime_settings,
    env_bool_from_mapping,
    validate_openai_runtime_settings,
)

_DEFAULT_MODEL = DEFAULT_OPENAI_MODEL
_DEFAULT_TIMEOUT_SECS = 30
_DEFAULT_MAX_RETRIES = 2
_DEFAULT_REASONING_EFFORT = DEFAULT_OPENAI_REASONING_EFFORT
_ALLOWED_REASONING_EFFORTS = set(ALLOWED_OPENAI_REASONING_EFFORTS)
_ANALYSIS_STRICT_DEFAULT = False
_EXACT_MODEL_REQUIRED_DEFAULT = False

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


def is_invalid_request_schema_error_text(detail: Any) -> bool:
    text = str(detail or "").lower()
    return bool(
        "invalid_json_schema" in text
        or ("invalid schema" in text and "response_format" in text)
        or "text.format.schema" in text
    )


def _response_status(response: Any) -> str:
    if response is None:
        return ""
    return str(getattr(response, "status", "") or "").strip().lower()


def _response_incomplete_reason(response: Any) -> str:
    if response is None:
        return ""
    status = _response_status(response)
    if status != "incomplete":
        return ""
    incomplete_details = getattr(response, "incomplete_details", None)
    if incomplete_details is None:
        return ""
    reason = getattr(incomplete_details, "reason", None)
    if reason is None and isinstance(incomplete_details, dict):
        reason = incomplete_details.get("reason")
    return str(reason or "").strip().lower()


def _raise_for_incomplete_response(response: Any) -> None:
    status = _response_status(response)
    if status != "incomplete":
        return
    reason = _response_incomplete_reason(response)
    parts = [
        "failure_bucket=incomplete_response",
        f"status={status or 'incomplete'}",
    ]
    if reason:
        parts.append(f"incomplete_reason={reason}")
    detail = "Model response was incomplete"
    if reason == "max_output_tokens":
        detail = "Model response was incomplete because max_output_tokens was exhausted"
    raise OpenAIRuntimeError("MODEL_RUNTIME_MISCONFIG", f"{detail} {' '.join(parts)}")


def model_schema_invalid_detail(*, response: Any = None, raw_text: str | None = None) -> str:
    parts: list[str] = ["failure_bucket=accepted_unparseable_output"]
    status = _response_status(response)
    if status:
        parts.append(f"status={status}")
    incomplete_reason = _response_incomplete_reason(response)
    if incomplete_reason:
        parts.append(f"incomplete_reason={incomplete_reason}")
    compact_text = " ".join(str(raw_text or "").split())
    if compact_text:
        excerpt = compact_text[:240]
        if len(compact_text) > 240:
            excerpt += "..."
        parts.append(f"raw_output={excerpt!r}")
    else:
        parts.append("raw_output=<empty>")
    return "MODEL_SCHEMA_INVALID: " + " ".join(parts)


def _reclassify_openai_error(exc: OpenAIError) -> OpenAIError | OpenAIRuntimeError:
    detail = str(exc)
    if not is_invalid_request_schema_error_text(detail):
        return exc
    if "failure_bucket=invalid_request_schema" not in detail.lower():
        detail = f"{detail} failure_bucket=invalid_request_schema"
    return OpenAIRuntimeError("MODEL_SCHEMA_INVALID", detail)


def _env_bool(name: str, default: bool) -> bool:
    return env_bool_from_mapping(os.environ, name, default)


def get_openai_settings() -> Dict[str, Any]:
    runtime_settings = build_openai_runtime_settings(os.environ)
    timeout = float(os.getenv("OPENAI_TIMEOUT_SECS", str(_DEFAULT_TIMEOUT_SECS)))
    max_retries = int(os.getenv("OPENAI_MAX_RETRIES", str(_DEFAULT_MAX_RETRIES)))
    runtime_settings["timeout"] = timeout
    runtime_settings["max_retries"] = max_retries
    return runtime_settings


def validate_openai_runtime_config() -> None:
    return
    # settings = get_openai_settings()
    # issues = validate_openai_runtime_settings(settings)
    # if issues:
    #     issue = issues[0]
    #     raise OpenAIRuntimeError(issue.code, issue.message)
    # _validate_legacy_model_overrides(
    #     model=str(settings.get("model") or "").strip(),
    #     analysis_strict=bool(settings.get("analysis_strict")),
    #     exact_model_required=bool(settings.get("exact_model_required")),
    #     required_model=str(settings.get("required_model") or _DEFAULT_MODEL).strip() or _DEFAULT_MODEL,
    # )


def _validate_legacy_model_overrides(
    *,
    model: str,
    analysis_strict: bool,
    exact_model_required: bool,
    required_model: str,
) -> None:
    return
    # legacy_model_vars = ("LLM_MODEL", "MATCHING_LLM_MODEL")
    # for env_name in legacy_model_vars:
    #     configured = os.getenv(env_name, "").strip()
    #     if not configured:
    #         continue
    #     if analysis_strict and configured != model:
    #         raise OpenAIRuntimeError(
    #             "MODEL_RUNTIME_MISCONFIG",
    #             f"{env_name} must be unset or equal to OPENAI_MODEL when OPENAI_ANALYSIS_STRICT=true",
    #         )
    #     if exact_model_required and configured != required_model:
    #         raise OpenAIRuntimeError(
    #             "MODEL_RUNTIME_MISCONFIG",
    #             f"{env_name} must be unset or equal to {required_model} when exact model enforcement is enabled",
    #         )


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
    allow_reasoning_override: bool = False,
) -> Any:
    """Create a model response with optional JSON-schema constraints.

    Uses Chat Completions API for stable compatibility.
    """

    responses_api = getattr(client, "responses", None)
    resolved_reasoning_effort = _resolved_reasoning_effort(reasoning_effort)
    omit_sampling = _omit_sampling_params_for_model(model=model, reasoning_effort=resolved_reasoning_effort)
    settings = get_openai_settings()
    analysis_strict = bool(settings.get("analysis_strict"))
    #exact_model_required = bool(settings.get("exact_model_required"))
    exact_model_required = False
    expected_model = str(settings.get("model") or "").strip()
    required_model = str(settings.get("required_model") or _DEFAULT_MODEL).strip() or _DEFAULT_MODEL
    if analysis_strict and expected_model and model != expected_model:
        raise OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "Model override is not allowed when OPENAI_ANALYSIS_STRICT=true",
        )
    if exact_model_required and model != required_model:
        raise OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            f"Exact model enforcement only allows model {required_model}",
        )
    if analysis_strict and resolved_reasoning_effort != _DEFAULT_REASONING_EFFORT and not allow_reasoning_override:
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
        try:
            response = await responses_api.create(**kwargs)
        except OpenAIError as exc:
            reclassified = _reclassify_openai_error(exc)
            if reclassified is exc:
                raise
            raise reclassified from exc
        _raise_for_incomplete_response(response)
        return response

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
        # Chat completions expect max_completion_tokens.
        "max_completion_tokens": max_output_tokens,
    }
    if not omit_sampling:
        completion_request["temperature"] = temperature
    if resolved_reasoning_effort != "none":
        completion_request["reasoning_effort"] = resolved_reasoning_effort
    if isinstance(schema, dict) and schema.get("type") == "object":
        completion_request["response_format"] = {"type": "json_object"}
    try:
        completion = await client.chat.completions.create(**completion_request)
    except OpenAIError as exc:
        reclassified = _reclassify_openai_error(exc)
        if reclassified is exc:
            raise
        raise reclassified from exc
    choices = getattr(completion, "choices", None) or []
    if not choices:
        return _CompatResponse("")
    message = getattr(choices[0], "message", None)
    if message is None:
        return _CompatResponse("")
    content = _extract_chat_content(getattr(message, "content", None)) or ""
    log_llm_call(
        agent_name="openai_client",
        system_prompt=compat_system_prompt,
        user_text=user_text,
        response_text=content,
        model=model,
        temperature=temperature,
    )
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
    "model_schema_invalid_detail",
    "safe_json_loads",
]
