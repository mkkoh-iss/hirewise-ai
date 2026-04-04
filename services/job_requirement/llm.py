"""LLM client helpers for Job Requirement Agent.

This module provides a thin wrapper around OpenAI's ChatCompletion API.
The functions are resilient: if the `openai` package or API key is missing,
callers should handle fallback behavior.
"""
from typing import Dict, Any, Optional
import logging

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

        response = create_model_response(
            client,
            model=model,
            input=[{"role": "user", "content": prompt}],
            temperature=temperature,
        schema = {
            "type": "object",
            "properties": {
                "position": {"type": "string"},
                "mandatory_skills": {"type": "array", "items": {"type": "string"}},
                "preferred_skills": {"type": "array", "items": {"type": "string"}},
                "experience_level": {"type": "string"},
                "summary": {"type": "string"},
            },
            "required": [
                "position",
                "mandatory_skills",
                "preferred_skills",
                "experience_level",
                "summary",
            ],
            "additionalProperties": False,
        }
        response = asyncio.run(
            create_model_response(
                client=client,
                model=model,
                system_prompt="",
                user_text=prompt,
                schema_name="job_requirements",
                schema=schema,
                temperature=temperature,
                max_output_tokens=800,
            )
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
