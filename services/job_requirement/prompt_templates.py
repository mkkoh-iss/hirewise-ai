"""Prompt templates and utilities for Job Requirement Agent."""
from typing import Dict

DEFAULT_PROMPT = (
    "You are a job requirements extraction agent.\n"
    "Extract a compact, structured JSON object from the job title and description.\n"
    "\n"
    "Output JSON schema (no extra keys):\n"
    "{{\n"
    "  \"position\": string,\n"
    "  \"mandatory_skills\": [string, ...],\n"
    "  \"preferred_skills\": [string, ...],\n"
    "  \"experience_level\": \"junior\" | \"mid-level\" | \"senior\",\n"
    "  \"summary\": string\n"
    "}}\n"
    "\n"
    "Guidelines:\n"
    "- Only include explicit requirements; avoid assumptions.\n"
    "- Skills should be concise phrases (no sentences).\n"
    "- If a list is empty, return [].\n"
    "- Summary should be 1-2 sentences, max 240 chars.\n"
    "Return valid JSON only.\n"
    "Job Title: {title}\n"
    "Job Description: {description}\n"
)


def build_prompt(title: str, description: str, config: Dict = None) -> str:
    """Create a prompt for the LLM from inputs and optional config."""
    cfg = config or {}
    template = cfg.get("template", DEFAULT_PROMPT)
    return template.format(title=title, description=description)
