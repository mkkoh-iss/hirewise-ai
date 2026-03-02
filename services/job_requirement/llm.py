"""LLM client helpers for Job Requirement Agent.

This module provides a thin wrapper around OpenAI's ChatCompletion API.
The functions are resilient: if the `openai` package or API key is missing,
callers should handle fallback behavior.
"""
from typing import Dict, Any, Optional
import os
import json
import logging

logger = logging.getLogger(__name__)


def call_openai(prompt: str, model: Optional[str] = None, temperature: float = 0.0, top_k: int = 1) -> Dict[str, Any]:
    """Call OpenAI ChatCompletion synchronously and return parsed JSON.

    Expects the model to return JSON text. This function attempts to parse the
    response into a Python dict; if that fails, it returns an error dict.
    """
    try:
        import openai
    except Exception:
        logger.exception("openai package not available")
        raise

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not set")

    openai.api_key = api_key
    configured_model = os.getenv("OPENAI_MODEL", "gpt-5.2-2025-12-11").strip() or "gpt-5.2-2025-12-11"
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
        text = response.choices[0].message.content
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # Best-effort: return the raw text as a fallback in `raw_text` key
            logger.warning("OpenAI returned non-JSON response; returning raw text")
            return {"raw_text": text}
    except Exception as exc:
        logger.exception("OpenAI call failed")
        raise
