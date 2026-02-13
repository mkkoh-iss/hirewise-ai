"""OpenAI client helpers for GPT-based agents."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from openai import AsyncOpenAI, OpenAIError

_DEFAULT_MODEL = "gpt-5"
_DEFAULT_TIMEOUT_SECS = 30
_DEFAULT_MAX_RETRIES = 2

_client: Optional[AsyncOpenAI] = None


class _CompatResponse:
    def __init__(self, output_text: str) -> None:
        self.output_text = output_text


def get_openai_settings() -> Dict[str, Any]:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    model = os.getenv("OPENAI_MODEL", _DEFAULT_MODEL).strip() or _DEFAULT_MODEL
    timeout = float(os.getenv("OPENAI_TIMEOUT_SECS", str(_DEFAULT_TIMEOUT_SECS)))
    max_retries = int(os.getenv("OPENAI_MAX_RETRIES", str(_DEFAULT_MAX_RETRIES)))
    return {
        "api_key": api_key,
        "model": model,
        "timeout": timeout,
        "max_retries": max_retries,
    }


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


async def create_model_response(
    *,
    client: AsyncOpenAI,
    model: str,
    system_prompt: str,
    user_text: str,
    temperature: float,
    max_output_tokens: int,
    schema_name: str | None = None,
    schema: Dict[str, Any] | None = None,
) -> Any:
    """Create a model response with optional JSON-schema constraints.

    Uses Responses API when available, and falls back to Chat Completions for
    older OpenAI SDK versions that do not expose ``client.responses``.
    """

    responses_api = getattr(client, "responses", None)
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
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
        }
        if schema is not None:
            kwargs["text"] = {
                "format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema_name or "response_schema",
                        "schema": schema,
                        "strict": True,
                    },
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
    "create_model_response",
    "get_openai_settings",
    "get_openai_client",
    "extract_response_text",
    "safe_json_loads",
]
