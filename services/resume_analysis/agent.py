"""Resume Analysis Agent."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Any, List

from shared.base import BaseAgent
from shared.schemas import CandidateProfile, Resume

_DEFAULT_TAXONOMY_PATH = (
    Path(__file__).resolve().parents[1] / "skill_normalization" / "taxonomy.json"
)
_YEARS_PATTERN = re.compile(r"\b(\d{1,2}(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b", re.IGNORECASE)
_SCHOOL_PATTERN = re.compile(
    r"\b([A-Z][A-Za-z&.\- ]{2,}(?:University|College|Institute|School))\b"
)
_LEVEL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("phd", re.compile(r"\b(ph\.?d\.?|doctorate)\b", re.IGNORECASE)),
    ("master", re.compile(r"\b(master'?s?|m\.?s\.?|m\.?eng\.?|mba)\b", re.IGNORECASE)),
    ("bachelor", re.compile(r"\b(bachelor'?s?|b\.?s\.?|b\.?a\.?|b\.?eng\.?)\b", re.IGNORECASE)),
    ("associate", re.compile(r"\bassociate'?s?\b", re.IGNORECASE)),
)


class ResumeAnalysisAgent(BaseAgent):
    """Parses and analyzes candidate resumes."""

    def __init__(self):
        super().__init__(name="ResumeAnalysisAgent")
        self._skill_lexicon = self._load_skill_lexicon()

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        resume = input_data.get("resume")
        if isinstance(resume, dict):
            resume = Resume(**resume)

        redacted_content = self._redact_pii(resume.content)
        candidate_name = self._extract_candidate_name(redacted_content)
        skills = self._extract_skills(redacted_content)
        experience_summary = self._extract_experience_summary(redacted_content)
        experience_years = self._extract_experience_years(redacted_content)
        education_level = self._extract_education_level(redacted_content)
        school = self._extract_school(redacted_content)
        proficiency_levels = self._infer_proficiency(skills, redacted_content)

        candidate_profile = CandidateProfile(
            candidate_id=resume.candidate_id,
            candidate_name=candidate_name,
            skills=skills,
            experience_summary=experience_summary,
            experience_years=experience_years,
            education_level=education_level,
            school=school,
            proficiency_levels=proficiency_levels,
        )

        return {
            "candidate_profile": candidate_profile.model_dump(),
            "redacted_resume": redacted_content,
        }

    def _redact_pii(self, content: str) -> str:
        redacted = content
        redacted = re.sub(
            r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
            "[REDACTED_EMAIL]",
            redacted,
        )
        redacted = re.sub(
            r"\+?\d[\d\s().-]{7,}\d",
            "[REDACTED_PHONE]",
            redacted,
        )
        return redacted

    def _extract_skills(self, content: str) -> List[str]:
        found_skills: list[str] = []
        content_lower = content.lower()
        for skill in self._skill_lexicon:
            pattern = re.compile(rf"\b{re.escape(skill)}\b", re.IGNORECASE)
            if pattern.search(content_lower):
                found_skills.append(skill)
        return sorted(set(found_skills))

    def _extract_experience_summary(self, content: str) -> str:
        lines = content.split("\n")
        summary_lines = [l.strip() for l in lines if l.strip() and len(l.strip()) > 20]
        return " ".join(summary_lines[:3])

    def _extract_experience_years(self, content: str) -> float:
        matches = [float(match.group(1)) for match in _YEARS_PATTERN.finditer(content)]
        if matches:
            return max(0.0, min(60.0, max(matches)))
        return 0.0

    def _extract_education_level(self, content: str) -> str:
        for level, pattern in _LEVEL_PATTERNS:
            if pattern.search(content):
                return level
        return ""

    def _extract_school(self, content: str) -> str:
        match = _SCHOOL_PATTERN.search(content)
        if not match:
            return ""
        return re.sub(r"\s+", " ", match.group(1)).strip()

    def _extract_candidate_name(self, content: str) -> str:
        ignored_headers = {
            "summary",
            "professional summary",
            "experience",
            "work experience",
            "education",
            "skills",
            "projects",
        }
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            normalized = re.sub(r"\s+", " ", line).strip(" -")
            if not normalized:
                continue
            if ":" in normalized:
                label, value = normalized.split(":", 1)
                label_lower = label.strip().lower()
                if label_lower in {"name", "candidate", "candidate name"} and value.strip():
                    return value.strip()[:120]
                if label_lower in {"email", "phone", "location"}:
                    continue
            if normalized.lower() in ignored_headers:
                continue
            # Prefer simple "Firstname Lastname" style lines for name.
            if re.fullmatch(r"[A-Za-z][A-Za-z'`.-]*(?:\s+[A-Za-z][A-Za-z'`.-]*){1,3}", normalized):
                return normalized[:120]
            # Fallback to first meaningful line.
            return normalized[:120]
        return ""

    def _load_skill_lexicon(self) -> list[str]:
        base_skills = {
            "python",
            "java",
            "javascript",
            "typescript",
            "sql",
            "aws",
            "docker",
            "kubernetes",
            "react",
            "machine learning",
            "data science",
            "communication",
            "leadership",
            "project management",
            "git",
            "api",
            "rest",
            "microservices",
            "fastapi",
            "terraform",
            "postgresql",
            "redis",
            "kafka",
        }
        try:
            raw = _DEFAULT_TAXONOMY_PATH.read_text(encoding="utf-8")
            parsed = json.loads(raw)
        except Exception:
            return sorted(base_skills)

        if isinstance(parsed, dict):
            for canonical, aliases in parsed.items():
                if isinstance(canonical, str) and canonical.strip():
                    base_skills.add(canonical.strip().lower())
                if isinstance(aliases, list):
                    for alias in aliases:
                        if isinstance(alias, str) and alias.strip():
                            base_skills.add(alias.strip().lower())
        return sorted(base_skills)

    def _infer_proficiency(self, skills: List[str], content: str) -> Dict[str, str]:
        proficiency_map = {}
        content_lower = content.lower()

        for skill in skills:
            if f"expert {skill}" in content_lower or f"lead {skill}" in content_lower:
                proficiency_map[skill] = "expert"
            elif f"senior {skill}" in content_lower:
                proficiency_map[skill] = "senior"
            elif f"junior {skill}" in content_lower or f"learning {skill}" in content_lower:
                proficiency_map[skill] = "junior"
            else:
                proficiency_map[skill] = "intermediate"

        return proficiency_map
