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
    "get_openai_settings",
    "get_openai_client",
    "extract_response_text",
    "safe_json_loads",
]
