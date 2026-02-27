"""Skill normalization and taxonomy agent."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Dict, Any, List, Tuple

from shared.base import BaseAgent
from shared.schemas import CandidateProfile, StructuredJobRequirements, SkillNormalizationResult

_DEFAULT_TAXONOMY: Dict[str, List[str]] = {}
_DEFAULT_TAXONOMY_PATH = Path(__file__).resolve().parent / "taxonomy.json"

_PROFICIENCY_RANK = {"junior": 1, "intermediate": 2, "senior": 3, "expert": 4}


class SkillNormalizationAgent(BaseAgent):
    """Normalizes skill names to a canonical taxonomy."""

    def __init__(self) -> None:
        super().__init__(name="SkillNormalizationAgent")
        taxonomy_path = os.getenv("SKILL_TAXONOMY_PATH", "").strip() or str(_DEFAULT_TAXONOMY_PATH)
        taxonomy_db_path = os.getenv("SKILL_TAXONOMY_DB_PATH", "").strip()
        self.strict_mode = os.getenv("STRICT_AGENT_MODE", "false").lower() in ("1", "true", "yes")
        self._taxonomy = self._load_taxonomy(taxonomy_db_path, taxonomy_path)
        if self.strict_mode and not self._taxonomy:
            raise RuntimeError("STRICT_AGENT_MODE enabled: taxonomy is empty")
        self._alias_to_canonical = self._build_alias_map(self._taxonomy)
        self._taxonomy_version = os.getenv("SKILL_TAXONOMY_VERSION", "v1").strip() or "v1"
        self._max_skills = int(os.getenv("SKILL_NORMALIZATION_MAX_SKILLS", "200"))
        self._max_skill_chars = int(os.getenv("SKILL_NORMALIZATION_MAX_CHARS", "120"))

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        candidate_profile = input_data.get("candidate_profile", {})
        job_requirements = input_data.get("structured_job_requirements", {})

        if isinstance(candidate_profile, dict):
            candidate_profile = CandidateProfile(**candidate_profile)
        if isinstance(job_requirements, dict):
            job_requirements = StructuredJobRequirements(**job_requirements)

        alias_mappings: Dict[str, str] = {}
        unknown_skills: List[str] = []

        normalized_candidate = self._normalize_candidate_profile(
            candidate_profile, alias_mappings, unknown_skills
        )
        normalized_requirements = self._normalize_job_requirements(
            job_requirements, alias_mappings, unknown_skills
        )

        result = SkillNormalizationResult(
            normalized_candidate_profile=normalized_candidate,
            normalized_job_requirements=normalized_requirements,
            alias_mappings=alias_mappings,
            unknown_skills=sorted(set(unknown_skills)),
            taxonomy_version=self._taxonomy_version,
        )

        return {"skill_normalization": result.model_dump()}

    def _load_taxonomy(self, db_path: str, file_path: str) -> Dict[str, List[str]]:
        if db_path:
            taxonomy = self._load_taxonomy_db(db_path)
            if taxonomy:
                return taxonomy
        return self._load_taxonomy_file(file_path)

    def _load_taxonomy_db(self, path: str) -> Dict[str, List[str]]:
        try:
            conn = sqlite3.connect(path, timeout=2)
        except Exception:
            return _DEFAULT_TAXONOMY.copy()

        try:
            cursor = conn.execute("SELECT canonical, aliases FROM skill_taxonomy")
            rows = cursor.fetchall()
        except Exception:
            conn.close()
            return _DEFAULT_TAXONOMY.copy()

        taxonomy: Dict[str, List[str]] = {}
        for canonical, aliases in rows:
            if not isinstance(canonical, str):
                continue
            canonical_clean = canonical.strip().lower()
            if not canonical_clean:
                continue
            alias_list: List[str] = []
            if isinstance(aliases, str) and aliases.strip():
                parsed = None
                try:
                    parsed = json.loads(aliases)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, list):
                    alias_list = [alias.strip() for alias in parsed if isinstance(alias, str) and alias.strip()]
                else:
                    alias_list = [alias.strip() for alias in aliases.split(",") if alias.strip()]
            taxonomy[canonical_clean] = alias_list

        conn.close()
        if taxonomy:
            return taxonomy
        return _DEFAULT_TAXONOMY.copy()

    def _load_taxonomy_file(self, path: str) -> Dict[str, List[str]]:
        try:
            raw = Path(path).read_text(encoding="utf-8")
            data = json.loads(raw)
        except Exception:
            return _DEFAULT_TAXONOMY.copy()

        if not isinstance(data, dict):
            return _DEFAULT_TAXONOMY.copy()

        taxonomy: Dict[str, List[str]] = {}
        for canonical, aliases in data.items():
            if not isinstance(canonical, str):
                continue
            canonical_clean = canonical.strip().lower()
            if not canonical_clean:
                continue
            if not isinstance(aliases, list):
                continue
            cleaned_aliases = []
            for alias in aliases:
                if isinstance(alias, str) and alias.strip():
                    cleaned_aliases.append(alias.strip())
            taxonomy[canonical_clean] = cleaned_aliases

        if taxonomy:
            return taxonomy
        return _DEFAULT_TAXONOMY.copy()

    def _build_alias_map(self, taxonomy: Dict[str, List[str]]) -> Dict[str, str]:
        mapping: Dict[str, str] = {}
        for canonical, aliases in taxonomy.items():
            canonical_key = self._normalize_key(canonical)
            mapping[canonical_key] = canonical
            for alias in aliases:
                mapping[self._normalize_key(alias)] = canonical
        return mapping

    def _normalize_key(self, skill: str) -> str:
        return re.sub(r"[^a-z0-9+#]+", "", skill.lower())

    def _sanitize_skill(self, skill: str) -> str:
        skill = skill.strip()
        if len(skill) > self._max_skill_chars:
            skill = skill[: self._max_skill_chars]
        return re.sub(r"\s+", " ", skill)

    def _normalize_skill(self, skill: str) -> Tuple[str, bool]:
        cleaned = self._sanitize_skill(skill)
        if not cleaned:
            return "", False
        key = self._normalize_key(cleaned)
        canonical = self._alias_to_canonical.get(key)
        if canonical:
            return canonical, True
        return cleaned.lower(), False

    def _normalize_candidate_profile(
        self,
        candidate_profile: CandidateProfile,
        alias_mappings: Dict[str, str],
        unknown_skills: List[str],
    ) -> CandidateProfile:
        normalized_skills: List[str] = []
        seen = set()

        for skill in candidate_profile.skills[: self._max_skills]:
            cleaned = self._sanitize_skill(skill)
            if not cleaned:
                continue
            canonical, known = self._normalize_skill(cleaned)
            if not canonical:
                continue
            if canonical not in seen:
                normalized_skills.append(canonical)
                seen.add(canonical)
            if canonical != cleaned.lower():
                alias_mappings[cleaned] = canonical
            if not known:
                unknown_skills.append(canonical)

        #normalized_proficiency = self._normalize_proficiency_levels(candidate_profile.proficiency_levels)

        return CandidateProfile(
            candidate_id=candidate_profile.candidate_id,
            skills=normalized_skills,
            experience_summary=candidate_profile.experience_summary,
            experience_years=candidate_profile.experience_years,
            education_level=candidate_profile.education_level,
            school=candidate_profile.school
            #proficiency_levels=normalized_proficiency,
        )

    def _normalize_proficiency_levels(self, levels: Dict[str, str]) -> Dict[str, str]:
        normalized: Dict[str, str] = {}
        for skill, level in levels.items():
            canonical, _ = self._normalize_skill(skill)
            if not canonical:
                continue
            normalized_level = self._normalize_proficiency(level)
            existing = normalized.get(canonical)
            if existing is None or self._rank_proficiency(normalized_level) > self._rank_proficiency(existing):
                normalized[canonical] = normalized_level
        return normalized

    def _normalize_proficiency(self, level: str) -> str:
        cleaned = (level or "").strip().lower()
        if cleaned in _PROFICIENCY_RANK:
            return cleaned
        return "intermediate"

    def _rank_proficiency(self, level: str) -> int:
        return _PROFICIENCY_RANK.get(level, 2)

    def _normalize_job_requirements(
        self,
        requirements: StructuredJobRequirements,
        alias_mappings: Dict[str, str],
        unknown_skills: List[str],
    ) -> StructuredJobRequirements:
        seen = set()
        mandatory = self._normalize_requirement_list(
            requirements.mandatory_skills, seen, alias_mappings, unknown_skills
        )
        preferred = self._normalize_requirement_list(
            requirements.preferred_skills, seen, alias_mappings, unknown_skills
        )
        # nice_to_have = self._normalize_requirement_list(
        #     requirements.nice_to_have, seen, alias_mappings, unknown_skills
        # )

        return StructuredJobRequirements(
            mandatory_skills=mandatory,
            preferred_skills=preferred,
            #nice_to_have=nice_to_have,
            experience_level=requirements.experience_level,
            summary=requirements.summary,
            position=requirements.position
        )

    def _normalize_requirement_list(
        self,
        skills: List[str],
        seen: set,
        alias_mappings: Dict[str, str],
        unknown_skills: List[str],
    ) -> List[str]:
        normalized: List[str] = []
        for skill in skills[: self._max_skills]:
            cleaned = self._sanitize_skill(skill)
            if not cleaned:
                continue
            canonical, known = self._normalize_skill(cleaned)
            if not canonical or canonical in seen:
                continue
            normalized.append(canonical)
            seen.add(canonical)
            if canonical != cleaned.lower():
                alias_mappings[cleaned] = canonical
            if not known:
                unknown_skills.append(canonical)
        return normalized
