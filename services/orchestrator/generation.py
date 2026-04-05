"""GPT-4o powered generation utilities."""
from __future__ import annotations

import json
import os
import random
import uuid
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, ValidationError

from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client_with_timeout,
    get_openai_settings,
)
from shared.openai_runtime_contract import ALLOWED_OPENAI_REASONING_EFFORTS


class GenerationError(Exception):
    def __init__(self, code: str, message: str, detail: str | None = None):
        self.code = code
        self.detail = detail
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


def _invalid_response_max_retries() -> int:
    raw = os.getenv("OPENAI_INVALID_RESPONSE_MAX_RETRIES", "1").strip()
    try:
        retries = int(raw)
    except ValueError:
        retries = 1
    return max(0, min(retries, 2))


def _clamp_int_env(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError:
        value = default
    return max(minimum, min(value, maximum))


def _clamp_float_env(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = float(raw)
    except ValueError:
        value = default
    return max(minimum, min(value, maximum))


def _generation_timeout_secs() -> float:
    return _clamp_float_env(
        "OPENAI_GENERATION_TIMEOUT_SECS",
        90.0,
        minimum=10.0,
        maximum=300.0,
    )


def _generation_reasoning_effort() -> str:
    raw = os.getenv("OPENAI_GENERATION_REASONING_EFFORT", "low").strip().lower()
    if raw in ALLOWED_OPENAI_REASONING_EFFORTS:
        return raw
    return "low"


def _job_generation_max_output_tokens() -> int:
    return _clamp_int_env(
        "OPENAI_JOB_GENERATION_MAX_OUTPUT_TOKENS",
        2200,
        minimum=800,
        maximum=6000,
    )


def _generation_client() -> Any:
    return get_openai_client_with_timeout(_generation_timeout_secs())


def _pick_random(items: List[str]) -> str:
    # nosec B311 - non-cryptographic randomness is intentional for fictional test-data variation
    return random.choice(items)


def _parse_structured_response(raw_text: str | None, *, expected_kind: str) -> Dict[str, Any] | List[Any]:
    if not raw_text:
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was empty", detail="empty")

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not valid JSON", detail="not_json") from exc

    if expected_kind == "object":
        if not isinstance(parsed, dict):
            raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not an object", detail="wrong_type")
        return parsed
    if expected_kind == "list":
        if not isinstance(parsed, list):
            raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not a list", detail="wrong_type")
        return parsed
    raise RuntimeError(f"Unsupported expected structured response kind: {expected_kind}")


async def _request_structured_response(
    *,
    client: Any,
    model: str,
    system_prompt: str,
    user_text: str,
    schema_name: str,
    schema: Dict[str, Any],
    temperature: float,
    max_output_tokens: int,
    expected_kind: str,
    reasoning_effort: str | None = None,
    allow_reasoning_override: bool = False,
) -> Dict[str, Any] | List[Any]:
    max_attempts = 1 + _invalid_response_max_retries()
    last_invalid_error: GenerationError | None = None

    for _ in range(max_attempts):
        try:
            response = await create_model_response(
                client=client,
                model=model,
                system_prompt=system_prompt,
                user_text=user_text,
                schema_name=schema_name,
                schema=schema,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                reasoning_effort=reasoning_effort,
                allow_reasoning_override=allow_reasoning_override,
            )
        except OpenAIError as exc:
            raise GenerationError(_classify_openai_error(exc), f"OpenAI request failed: {exc}") from exc
        except Exception as exc:
            raise GenerationError("OPENAI_FAILED", f"OpenAI request failed: {exc}") from exc

        try:
            return _parse_structured_response(extract_response_text(response), expected_kind=expected_kind)
        except GenerationError as exc:
            if exc.code != "OPENAI_INVALID_RESPONSE":
                raise
            last_invalid_error = exc

    if last_invalid_error is not None:
        raise last_invalid_error
    raise GenerationError("OPENAI_FAILED", "OpenAI request failed unexpectedly")


def _classify_openai_error(exc: Exception) -> str:
    text = str(exc).lower()
    if "insufficient_quota" in text or "exceeded your current quota" in text:
        return "OPENAI_QUOTA_EXCEEDED"
    if "invalid_api_key" in text or "invalid api key" in text or "authentication" in text:
        return "OPENAI_AUTH_FAILED"
    if "rate limit" in text or "429" in text:
        return "OPENAI_RATE_LIMITED"
    return "OPENAI_FAILED"


_JOB_INDUSTRIES = [
    "Healthcare & Biotech", "Financial Services & Fintech", "E-Commerce & Retail",
    "Education & EdTech", "Logistics & Supply Chain", "Energy & Sustainability",
    "Media & Entertainment", "Cybersecurity", "Agriculture & FoodTech",
    "Real Estate & PropTech", "Travel & Hospitality", "Automotive & Mobility",
    "Telecommunications", "Government & Public Sector", "Insurance",
    "Legal Tech", "Manufacturing & Industrial IoT", "Non-Profit & Social Impact",
    "Sports & Fitness Tech", "Space & Aerospace",
]

_JOB_DEPARTMENTS = [
    "Engineering", "Product Management", "Design & UX", "Data Science & Analytics",
    "Marketing & Growth", "Sales & Business Development", "Operations",
    "People & HR", "Finance & Accounting", "Legal & Compliance",
    "Customer Success", "Security & Risk", "Infrastructure & DevOps",
    "Research & Innovation", "Content & Communications", "Quality Assurance",
    "Supply Chain & Procurement", "IT & Enterprise Systems",
]

_JOB_SENIORITY_LEVELS = [
    "Junior / Entry-Level", "Mid-Level", "Senior", "Staff / Principal",
    "Lead", "Manager", "Director", "VP / Head of",
]

_JOB_COMPANY_TYPES = [
    "Early-stage startup (seed/Series A)", "Growth-stage startup (Series B-D)",
    "Mid-size company (200-2000 employees)", "Large enterprise (2000+ employees)",
    "Fully remote distributed team", "Agency or consultancy",
    "Non-profit organization", "Government contractor",
]


async def generate_job_draft(
    max_description_chars: int,
    *,
    existing_titles: List[str] | None = None,
) -> GeneratedJobDraft:
    client = _generation_client()
    if client is None:
        raise GenerationError("OPENAI_NOT_CONFIGURED", "OpenAI API key is not configured")

    settings = get_openai_settings()
    reasoning_effort = _generation_reasoning_effort()

    industry = _pick_random(_JOB_INDUSTRIES)
    department = _pick_random(_JOB_DEPARTMENTS)
    seniority = _pick_random(_JOB_SENIORITY_LEVELS)
    company_type = _pick_random(_JOB_COMPANY_TYPES)

    system_prompt = (
        "You generate fictional job postings for testing recruitment workflows. "
        "Each job must be unique and creative — vary the role, responsibilities, "
        "and required skills significantly. "
        "Return strictly valid JSON matching the schema with no extra keys."
    )

    constraints = [
        f"Industry: {industry}.",
        f"Department or function: {department}.",
        f"Seniority level: {seniority}.",
        f"Company type: {company_type}.",
        "Invent a specific, distinctive role title — avoid generic titles like 'Software Engineer' or 'Data Analyst'.",
        "Keep description realistic and concise.",
        "Use neutral language and avoid protected-class criteria.",
        "Include 4-8 mandatory skills and 2-6 preferred skills.",
    ]

    avoid_titles: List[str] = []
    if existing_titles:
        avoid_titles = [t for t in existing_titles[-20:] if t]
    if avoid_titles:
        constraints.append(
            f"Do NOT reuse or closely resemble any of these existing titles: {', '.join(avoid_titles)}."
        )

    user_text = json.dumps({"constraints": constraints}, ensure_ascii=True)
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

    parsed_payload = await _request_structured_response(
        client=client,
        model=settings["model"],
        system_prompt=system_prompt,
        user_text=user_text,
        schema_name="job_generation",
        schema=schema,
        temperature=0.7,
        max_output_tokens=_job_generation_max_output_tokens(),
        expected_kind="object",
        reasoning_effort=reasoning_effort,
        allow_reasoning_override=True,
    )
    if not isinstance(parsed_payload, dict):
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not an object", detail="wrong_type")
    parsed = parsed_payload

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


_CANDIDATE_BACKGROUNDS = [
    "Career changer from a non-tech field", "Bootcamp graduate",
    "Self-taught developer", "Academic researcher transitioning to industry",
    "Returning after a career break", "Military veteran",
    "Former freelancer/consultant", "Open-source contributor",
    "International professional relocating", "Recent university graduate",
    "Serial startup employee", "Big-tech veteran exploring smaller teams",
    "Former educator moving into tech", "Non-profit sector background",
    "PhD holder pivoting to applied work", "Apprenticeship-trained professional",
]

_CANDIDATE_PERSONALITY_TRAITS = [
    "Highly analytical and detail-oriented", "Creative problem-solver",
    "Strong communicator and collaborator", "Independent self-starter",
    "Mentorship-focused team player", "Rapid learner and generalist",
    "Process-improvement enthusiast", "Data-driven decision maker",
    "Customer-empathy champion", "Calm under pressure",
    "Entrepreneurial mindset", "Documentation and knowledge-sharing advocate",
]

_CANDIDATE_CAREER_ARCS = [
    "Steady upward progression at one company", "Broad experience across many short stints",
    "Deep specialist in a single domain", "Generalist who dabbles across stacks",
    "Leadership track from IC to manager", "Returned to IC after management",
    "Consulting/agency background with diverse clients", "Academic to industry pivot",
    "Founder who went back to employment", "Climbed from intern to senior",
    "Lateral move between unrelated industries", "Dual-role straddling two disciplines",
]

_CANDIDATE_HOBBY_SIGNALS = [
    "Active conference speaker", "Open-source maintainer",
    "Technical blogger or author", "Hackathon enthusiast",
    "Community meetup organizer", "Online course creator",
    "Volunteer coding mentor", "Side-project builder",
    "Patent holder", "Competitive programming participant",
    "Podcast host on technical topics", "Standards committee participant",
]


async def generate_candidates(
    request: GenerationRequest,
    max_resume_chars: int,
    *,
    existing_names: List[str] | None = None,
) -> List[GeneratedCandidate]:
    client = _generation_client()
    if client is None:
        raise GenerationError("OPENAI_NOT_CONFIGURED", "OpenAI API key is not configured")

    settings = get_openai_settings()
    reasoning_effort = _generation_reasoning_effort()

    background = _pick_random(_CANDIDATE_BACKGROUNDS)
    personality = _pick_random(_CANDIDATE_PERSONALITY_TRAITS)
    career_arc = _pick_random(_CANDIDATE_CAREER_ARCS)
    hobby = _pick_random(_CANDIDATE_HOBBY_SIGNALS)

    system_prompt = (
        "You generate fictional candidate resumes for testing. "
        "Each candidate must be unique and distinctive — vary their background, "
        "career narrative, accomplishments, and writing style significantly. "
        "All names must be fictional and use example.com email addresses only. "
        "Return strictly valid JSON matching the schema. No extra keys."
    )

    constraints = [
        f"Background: {background}.",
        f"Personality: {personality}.",
        f"Career arc: {career_arc}.",
        f"Notable signal: {hobby}.",
        "Invent a distinctive, memorable name — avoid common placeholder names.",
        "The resume should read as a real person's career story, not a template.",
    ]

    avoid_names: List[str] = []
    if existing_names:
        avoid_names = [n for n in existing_names[-30:] if n]
    if avoid_names:
        constraints.append(
            f"Do NOT reuse or closely resemble any of these existing names: {', '.join(avoid_names)}."
        )

    payload = {
        "role_target": request.role_target,
        "seniority": request.seniority,
        "experience_years": request.experience_years,
        "skills": request.skills,
        "location": request.location,
        "count": request.count,
        "constraints": constraints,
    }
    user_text = json.dumps(payload, ensure_ascii=True)
    if len(user_text) > 8000:
        user_text = user_text[:8000] + "...(truncated)"

    candidate_item_schema = {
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
    }
    # Responses API requires root schema to be type:object; wrap the list.
    schema = {
        "type": "object",
        "properties": {
            "candidates": {"type": "array", "items": candidate_item_schema},
        },
        "required": ["candidates"],
        "additionalProperties": False,
    }

    # GPT-4o chat-compat mode can consume substantial internal reasoning tokens
    # before producing visible output, so low token ceilings often yield empty
    # completions. Keep a higher floor to avoid truncated JSON.
    max_tokens = min(9000, 3200 + (max(1, request.count) - 1) * 700)
    parsed_payload = await _request_structured_response(
        client=client,
        model=settings["model"],
        system_prompt=system_prompt,
        user_text=user_text,
        schema_name="candidate_generation",
        schema=schema,
        temperature=0.6,
        max_output_tokens=max_tokens,
        expected_kind="object",
        reasoning_effort=reasoning_effort,
        allow_reasoning_override=True,
    )
    if not isinstance(parsed_payload, dict) or not isinstance(parsed_payload.get("candidates"), list):
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not a list", detail="wrong_type")
    parsed = parsed_payload["candidates"]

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


async def summarize_resume_text_for_storage(
    extracted_resume_text: str,
    max_resume_chars: int,
) -> str:
    client = _generation_client()
    if client is None:
        raise GenerationError("OPENAI_NOT_CONFIGURED", "OpenAI API key is not configured")

    normalized_input = _ascii_safe(extracted_resume_text)
    if not normalized_input:
        raise GenerationError("OPENAI_VALIDATION_FAILED", "Extracted resume text is empty")

    settings = get_openai_settings()
    reasoning_effort = _generation_reasoning_effort()
    system_prompt = (
        "You rewrite OCR/parsing output into a concise, recruiter-readable resume summary. "
        "Preserve factual content from input only. Do not invent credentials, employers, dates, "
        "or contact details. Return strictly valid JSON matching the schema. No extra keys."
    )
    user_text = json.dumps(
        {
            "raw_resume_text": normalized_input,
            "constraints": [
                "Keep original facts; do not fabricate.",
                "Use clean plain text suitable for downstream matching.",
                "Keep sections compact and readable.",
            ],
        },
        ensure_ascii=True,
    )
    if len(user_text) > 12000:
        user_text = user_text[:12000] + "...(truncated)"

    schema = {
        "type": "object",
        "properties": {
            "resume_text": {"type": "string"},
        },
        "required": ["resume_text"],
        "additionalProperties": False,
    }

    max_tokens = min(3500, max(1000, (len(normalized_input) // 4) + 700))
    parsed_payload = await _request_structured_response(
        client=client,
        model=settings["model"],
        system_prompt=system_prompt,
        user_text=user_text,
        schema_name="resume_upload_summary",
        schema=schema,
        temperature=0.2,
        max_output_tokens=max_tokens,
        expected_kind="object",
        reasoning_effort=reasoning_effort,
        allow_reasoning_override=True,
    )
    if not isinstance(parsed_payload, dict):
        raise GenerationError("OPENAI_INVALID_RESPONSE", "OpenAI response was not an object", detail="wrong_type")

    summarized_text = _clamp_text(_ascii_safe(str(parsed_payload.get("resume_text", ""))), max_resume_chars)
    if not summarized_text:
        raise GenerationError("OPENAI_VALIDATION_FAILED", "OpenAI summary content was empty")
    return summarized_text


def build_candidate_id(prefix: Optional[str] = None) -> str:
    safe_prefix = _ascii_safe(prefix or "cand_gen")
    if not safe_prefix:
        safe_prefix = "cand_gen"
    safe_prefix = safe_prefix.replace(" ", "_")
    suffix = uuid.uuid4().hex[:8]
    return f"{safe_prefix}_{suffix}"
