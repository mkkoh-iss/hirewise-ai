"""Compatibility LLM client helpers for the Job Requirement agent."""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Awaitable, Callable, Dict, Optional, TypeVar, cast

from shared.openai_client import (
    create_model_response,
    extract_response_text,
    get_openai_client,
    get_openai_settings,
    safe_json_loads,
)

logger = logging.getLogger(__name__)

_AsyncResultT = TypeVar("_AsyncResultT")
_SCHEMA = {
    "type": "object",
    "properties": {
        "position": {"type": "string"},
        "mandatory_skills": {"type": "array", "items": {"type": "string"}},
        "preferred_skills": {"type": "array", "items": {"type": "string"}},
        "nice_to_have": {"type": "array", "items": {"type": "string"}},
        "experience_level": {"type": "string"},
        "cultural_fit": {"type": "object", "additionalProperties": {"type": "number"}},
        "ambiguous_terms": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": [
        "position",
        "mandatory_skills",
        "preferred_skills",
        "nice_to_have",
        "experience_level",
        "cultural_fit",
        "ambiguous_terms",
        "summary",
    ],
    "additionalProperties": False,
}


def _run_async_for_sync_call(factory: Callable[[], Awaitable[_AsyncResultT]]) -> _AsyncResultT:
    """Run async OpenAI helpers from sync compatibility paths."""

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())

    result: dict[str, _AsyncResultT] = {}
    error: dict[str, BaseException] = {}

    def _worker() -> None:
        try:
            result["value"] = asyncio.run(factory())
        except BaseException as exc:  # pragma: no cover - re-raised on caller thread
            error["value"] = exc

    thread = threading.Thread(target=_worker, name="job-requirement-llm-sync", daemon=True)
    thread.start()
    thread.join()
    if "value" in error:
        raise error["value"]
    return cast(_AsyncResultT, result["value"])


async def _call_openai_async(prompt: str, model: Optional[str], temperature: float) -> Dict[str, Any]:
    client = get_openai_client()
    if client is None:
        raise RuntimeError("OPENAI_API_KEY not set")

    settings = get_openai_settings()
    selected_model = model or str(settings.get("model") or "")
    response = await create_model_response(
        client=client,
        model=selected_model,
        system_prompt="",
        user_text=prompt,
        schema_name="job_requirements",
        schema=_SCHEMA,
        temperature=temperature,
        max_output_tokens=800,
    )
    text = extract_response_text(response) or ""
    parsed = safe_json_loads(text)
    if isinstance(parsed, dict):
        return parsed
    logger.warning("OpenAI returned non-JSON response; returning raw text")
    return {"raw_text": text}


def call_openai(
    prompt: str,
    model: Optional[str] = None,
    temperature: float = 0.0,
    top_k: int = 1,
) -> Dict[str, Any]:
    """Call the shared OpenAI client synchronously and return parsed JSON."""

    _ = top_k
    return _run_async_for_sync_call(lambda: _call_openai_async(prompt, model, temperature))
