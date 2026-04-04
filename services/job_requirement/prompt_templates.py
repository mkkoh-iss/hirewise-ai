"""Prompt templates and utilities for Job Requirement Agent."""
from typing import Dict

DEFAULT_PROMPT = (
    "You are a job requirements extraction assistant.\n"
    "Given a job title and a job description, extract the following fields as JSON:\n"
    "- mandatory_skills: 3 to 8 core skills/technologies that are explicitly required; keep only the most central requirements\n"
    "- preferred_skills: up to 6 skills/technologies that are explicitly preferred, optional, or bonus items\n"
    "- nice_to_have: up to 4 explicit 'nice to have' mentions that are clearly optional\n"
    "- experience_level: one of [junior, mid-level, senior]\n"
    "- cultural_fit_scores: object with numeric keys teamwork, ownership, communication between 0.0 and 1.0\n"
    "- ambiguous_terms: list of phrases in the JD that are vague and need clarification\n"
     "Guidelines:\n"
    "- Only include explicit requirements; avoid assumptions.\n"
    "- Skills should be concise phrases (no sentences).\n"
    "- If a list is empty, return [].\n"
    "- Summary should be 1-2 sentences, max 240 chars.\n"
    "Do not repeat the same skill across categories, and avoid generic filler like 'team player' unless the JD makes it a concrete hiring requirement.\n"
    "Return valid JSON only.\n"
    "Job Title: {title}\n"
    "Job Description: {description}\n"
)


def build_prompt(title: str, description: str, config: Dict = None) -> str:
    """Create a prompt for the LLM from inputs and optional config."""
    cfg = config or {}
    template = cfg.get("template", DEFAULT_PROMPT)
    return template.format(title=title, description=description)
