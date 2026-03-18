"""LLM client helpers for Job Requirement Agent.

This module provides a thin wrapper around OpenAI's ChatCompletion API.
The functions are resilient: if the `openai` package or API key is missing,
callers should handle fallback behavior.
"""
from typing import Dict, Any, Optional
import os
import json
import logging
import asyncio

from shared.openai_client import (
    create_model_response,
    extract_response_text,
    get_openai_client,
    get_openai_settings,
    safe_json_loads,
)

logger = logging.getLogger(__name__)


def call_openai(prompt: str, model: Optional[str] = None, temperature: float = 0.0, top_k: int = 1) -> Dict[str, Any]:
    """Call OpenAI ChatCompletion synchronously and return parsed JSON.

    Expects the model to return JSON text. This function attempts to parse the
    response into a Python dict; if that fails, it returns an error dict.
    """
    try:
        client = get_openai_client()
        if client is None:
            raise RuntimeError("OPENAI_API_KEY not set")

        settings = get_openai_settings()
        model = model or settings["model"]

    openai.api_key = api_key
    configured_model = os.getenv("OPENAI_MODEL", "gpt-5.4-2026-03-05").strip() or "gpt-5.4-2026-03-05"
    legacy_model = os.getenv("LLM_MODEL", "").strip()
    if legacy_model:
        if legacy_model != configured_model and os.getenv("OPENAI_ANALYSIS_STRICT", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }:
            raise RuntimeError("LLM_MODEL is deprecated; set OPENAI_MODEL in strict mode")
        configured_model = legacy_model
    model = model or configured_model

    # Use the ChatCompletion API
    try:
        response = openai.ChatCompletion.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature,
            n=1,
        )
        text = extract_response_text(response) or ""
        parsed = safe_json_loads(text)
        if parsed:
            return parsed
        logger.warning("OpenAI returned non-JSON response; returning raw text")
        return {"raw_text": text}
    except Exception as exc:
        logger.exception("OpenAI call failed")
        raise
