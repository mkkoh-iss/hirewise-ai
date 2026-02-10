"""Prompt templates and utilities for Job Requirement Agent."""
from typing import Dict

DEFAULT_PROMPT = (
    "You are a job requirements extraction assistant.\n"
    "Given a job title and a job description, extract the following fields as JSON:\n"
    "- mandatory_skills: list of skills/technologies that are explicitly required\n"
    "- preferred_skills: list of skills/technologies that are listed as preferred or nice-to-have\n"
    "- nice_to_have: explicit 'nice to have' mentions\n"
    "- experience_level: one of [junior, mid-level, senior]\n"
    "- cultural_fit: score key-values between 0.0 and 1.0 for aspects like teamwork, ownership, communication (heuristic if needed)\n"
    "- ambiguous_terms: list of phrases in the JD that are vague and need clarification\n"
    "Return valid JSON only.\n"
    "Job Title: {title}\n"
    "Job Description: {description}\n"
)


def build_prompt(title: str, description: str, config: Dict = None) -> str:
    """Create a prompt for the LLM from inputs and optional config."""
    cfg = config or {}
    template = cfg.get("template", DEFAULT_PROMPT)
    return template.format(title=title, description=description)
