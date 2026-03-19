"""LLM client helpers for Job Requirement Agent.

This module provides a synchronous wrapper around the shared async OpenAI
runtime client helpers.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, Optional

from shared.openai_client import (
    OpenAIError,
    OpenAIRuntimeError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    get_openai_settings,
    safe_json_loads,
)

logger = logging.getLogger(__name__)


def _resolve_model(model: Optional[str]) -> str:
    settings = get_openai_settings()
    configured_model = str(settings.get("model") or "gpt-5.4-2026-03-05").strip() or "gpt-5.4-2026-03-05"

    # Backward-compatible legacy override.
    legacy_model = os.getenv("LLM_MODEL", "").strip()
    if legacy_model:
        analysis_strict = os.getenv("OPENAI_ANALYSIS_STRICT", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        if analysis_strict and legacy_model != configured_model:
            raise RuntimeError("LLM_MODEL is deprecated; set OPENAI_MODEL in strict mode")
        configured_model = legacy_model

    return str(model or configured_model)


async def _call_openai_async(
    prompt: str,
    model: Optional[str],
    temperature: float,
) -> Dict[str, Any]:
    client = get_openai_client()
    if client is None:
        raise RuntimeError("OPENAI_API_KEY not set")

    response = await create_model_response(
        client=client,
        model=_resolve_model(model),
        system_prompt="Return strict JSON only.",
        user_text=str(prompt or ""),
        temperature=max(0.0, min(1.0, float(temperature))),
        max_output_tokens=1200,
        reasoning_effort="none",
        allow_reasoning_override=True,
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
    """Call OpenAI synchronously and return parsed JSON.

    `top_k` is accepted for backward compatibility and ignored.
    """
    _ = top_k
    try:
        return asyncio.run(_call_openai_async(prompt=prompt, model=model, temperature=temperature))
    except RuntimeError as exc:
        # If called from an already-running event loop, use a dedicated loop.
        if "asyncio.run() cannot be called from a running event loop" not in str(exc):
            raise
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_call_openai_async(prompt=prompt, model=model, temperature=temperature))
        finally:
            loop.close()
    except (OpenAIError, OpenAIRuntimeError):
        logger.exception("OpenAI call failed")
        raise
