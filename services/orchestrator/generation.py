"""GPT-5 powered generation utilities."""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, ValidationError

from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    get_openai_settings,
)


class GenerationError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class GeneratedCandidate(BaseModel):
    candidate_name: str = Field(..., min_length=1, max_length=120)
    role_target: str = Field(..., min_length=1, max_length=120)
    location: str = Field(..., min_length=1, max_length=120)
    experience_years: float = Field(..., ge=0, le=50)
    skills: List[str] = Field(default_factory=list)
    resume_text: str = Field(..., min_length=1, max_length=50000)


class GeneratedJobDraft(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    description: str = Field(..., min_length=1, max_length=50000)
    mandatory_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)


class GenerationRequest(BaseModel):
    role_target: str = Field(..., min_length=1, max_length=120)
    seniority: str = Field(..., min_length=1, max_length=40)
    experience_years: Optional[float] = Field(default=None, ge=0, le=50)
    skills: List[str] = Field(default_factory=list)
    location: str = Field(..., min_length=1, max_length=120)
    count: int = Field(1, ge=1, le=10)


def _ascii_safe(text: str) -> str:
    """Remove non-ASCII characters but preserve common ones."""
    if not text:
        return ""
    # Don't strip too aggressively - preserve the text
    return text.strip()


def _normalize_skills(skills: List[str]) -> List[str]:
    cleaned: List[str] = []
    for skill in skills:
        value = _ascii_safe(skill)
        if not value:
            continue
        if value not in cleaned:
            cleaned.append(value)
    return cleaned[:30]


def _clamp_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars]


def _classify_openai_error(exc: Exception) -> str:
    text = str(exc).lower()
    if "insufficient_quota" in text or "exceeded your current quota" in text:
        return "OPENAI_QUOTA_EXCEEDED"
    if "invalid_api_key" in text or "invalid api key" in text or "authentication" in text:
        return "OPENAI_AUTH_FAILED"
    if "rate limit" in text or "429" in text:
        return "OPENAI_RATE_LIMITED"
    return "OPENAI_FAILED"


async def generate_job_draft(max_description_chars: int) -> GeneratedJobDraft:
    client = get_openai_client()
    if client is None:
        raise GenerationError("OPENAI_NOT_CONFIGURED", "OpenAI API key is not configured")

    settings = get_openai_settings()
    system_prompt = (
        "You generate fictional job postings for testing recruitment workflows. "
        "Return strictly valid JSON matching the schema with no extra keys."
    )
    user_text = json.dumps(
        {
            "constraints": [
                "Keep title and description realistic and concise.",
                "Use neutral language and avoid protected-class criteria.",
                "Include 4-8 mandatory skills and 2-6 preferred skills.",
            ]
        },
        ensure_ascii=True,
    )
    schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "description": {"type": "string"},
            "mandatory_skills": {"type": "array", "items": {"type": "string"}},
            "preferred_skills": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["title", "description", "mandatory_skills", "preferred_skills"],
        "additionalProperties": False,
    }

    try:
        response = await create_model_response(
            client=client,
            model=settings["model"],
            system_prompt=system_prompt,
            user_text=user_text,
            schema_name="job_generation",
            schema=schema,
            temperature=0.7,
            max_output_tokens=1200,
        )
    except OpenAIError as exc:
        raise GenerationError(_classify_openai_error(exc), f"OpenAI request failed: {exc}") from exc
    except Exception as exc:
        raise GenerationError("OPENAI_FAILED", f"OpenAI request failed: {exc}") from exc

    raw_text = extract_response_text(response)
    if not raw_text:
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was empty")

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not an object")

    parsed["title"] = _ascii_safe(str(parsed.get("title", "")))
    parsed["description"] = _clamp_text(_ascii_safe(str(parsed.get("description", ""))), max_description_chars)
    parsed["mandatory_skills"] = _normalize_skills(parsed.get("mandatory_skills", []))
    parsed["preferred_skills"] = _normalize_skills(parsed.get("preferred_skills", []))

    # Validate we have required fields before creating the model
    if not parsed["title"]:
        raise GenerationError("OPENAI_VALIDATION_FAILED", "Generated job has empty title")
    if not parsed["description"]:
        raise GenerationError("OPENAI_VALIDATION_FAILED", "Generated job has empty description")

    try:
        return GeneratedJobDraft(**parsed)
    except ValidationError as exc:
        import logging
        logging.error(f"Job validation failed. Data: title={parsed['title'][:50]}, desc_len={len(parsed['description'])}, error={exc}")
        raise GenerationError("OPENAI_VALIDATION_FAILED", f"OpenAI response did not match schema: {exc}") from exc


async def generate_candidates(
    request: GenerationRequest,
    max_resume_chars: int,
) -> List[GeneratedCandidate]:
    client = get_openai_client()
    if client is None:
        raise GenerationError("OPENAI_NOT_CONFIGURED", "OpenAI API key is not configured")

    settings = get_openai_settings()
    system_prompt = (
        "You generate fictional candidate resumes for testing. "
        "All names must be fictional and use example.com email addresses only. "
        "Return strictly valid JSON matching the schema. No extra keys."
    )

    payload = {
        "role_target": request.role_target,
        "seniority": request.seniority,
        "experience_years": request.experience_years,
        "skills": request.skills,
        "location": request.location,
        "count": request.count,
    }
    user_text = json.dumps(payload, ensure_ascii=True)
    if len(user_text) > 8000:
        user_text = user_text[:8000] + "...(truncated)"

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "candidate_name": {"type": "string"},
                "role_target": {"type": "string"},
                "location": {"type": "string"},
                "experience_years": {"type": "number"},
                "skills": {"type": "array", "items": {"type": "string"}},
                "resume_text": {"type": "string"},
            },
            "required": [
                "candidate_name",
                "role_target",
                "location",
                "experience_years",
                "skills",
                "resume_text",
            ],
            "additionalProperties": False,
        },
    }

    # GPT-5 chat-compat mode can consume substantial internal reasoning tokens
    # before producing visible output, so low token ceilings often yield empty
    # completions. Keep a higher floor to avoid truncated JSON.
    max_tokens = min(9000, 3200 + (max(1, request.count) - 1) * 700)
    try:
        response = await create_model_response(
            client=client,
            model=settings["model"],
            system_prompt=system_prompt,
            user_text=user_text,
            schema_name="candidate_generation",
            schema=schema,
            temperature=0.6,
            max_output_tokens=max_tokens,
        )
    except OpenAIError as exc:
        raise GenerationError(_classify_openai_error(exc), f"OpenAI request failed: {exc}") from exc
    except Exception as exc:
        raise GenerationError("OPENAI_FAILED", f"OpenAI request failed: {exc}") from exc

    raw_text = extract_response_text(response)
    if not raw_text:
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was empty")

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not valid JSON") from exc
    if not isinstance(parsed, list):
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not a list")

    results: List[GeneratedCandidate] = []
    for item in parsed[: request.count]:
        if not isinstance(item, dict):
            continue
        item["skills"] = _normalize_skills(item.get("skills", []))
        item["candidate_name"] = _ascii_safe(item.get("candidate_name", ""))
        item["role_target"] = _ascii_safe(item.get("role_target", request.role_target))
        item["location"] = _ascii_safe(item.get("location", request.location))
        resume_text = _ascii_safe(item.get("resume_text", ""))
        if not resume_text:
            continue
        item["resume_text"] = _clamp_text(resume_text, max_resume_chars)
        try:
            results.append(GeneratedCandidate(**item))
        except ValidationError:
            continue

    if not results:
        raise GenerationError("OPENAI_VALIDATION_FAILED", "OpenAI response did not match schema")

    return results


def build_candidate_id(prefix: Optional[str] = None) -> str:
    safe_prefix = _ascii_safe(prefix or "cand_gen")
    if not safe_prefix:
        safe_prefix = "cand_gen"
    safe_prefix = safe_prefix.replace(" ", "_")
    suffix = uuid.uuid4().hex[:8]
    return f"{safe_prefix}_{suffix}"
