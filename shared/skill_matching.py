"""Deterministic skill canonicalization and matching helpers."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, TypedDict

_DEFAULT_TAXONOMY_PATH = Path(__file__).resolve().parents[1] / "shared" / "taxonomy.json"
_LEGACY_TAXONOMY_PATH = Path(__file__).resolve().parents[1] / "services" / "skill_normalization" / "taxonomy.json"
_NORMALIZE_KEY_PATTERN = re.compile(r"[^a-z0-9+#]+")
_TOKEN_PATTERN = re.compile(r"[a-z0-9+#.-]+")

_TRANSFERABLE_GROUPS: Dict[str, set[str]] = {
    "cloud": {"aws", "azure", "gcp"},
    "sql_databases": {"postgresql", "mysql", "mssql"},
    "backend_frameworks": {"fastapi", "django", "flask", "spring", "express", "nestjs", "rails", "laravel", "phoenix"},
    "infra_tools": {"terraform", "ansible", "pulumi", "cloudformation"},
    "container_orchestration": {"kubernetes", "docker"},
    "streaming_queue": {"kafka", "rabbitmq", "sqs", "pub/sub"},
    "frontend_frameworks": {"react", "vue", "angular", "svelte"},
    "frontend_meta_frameworks": {"next.js", "nuxt.js", "remix", "astro"},
    "mobile_native": {"ios", "android", "swiftui"},
    "mobile_cross_platform": {"react native", "flutter", "xamarin"},
    "nosql_databases": {"mongodb", "cassandra", "dynamodb", "couchdb"},
    "search_engines": {"elasticsearch", "solr", "opensearch"},
    "ml_frameworks": {"tensorflow", "pytorch", "keras", "scikit-learn"},
    "data_visualization": {"tableau", "power bi", "looker", "grafana"},
    "ci_cd": {"jenkins", "github actions", "circleci", "gitlab ci", "argocd"},
    "observability": {"datadog", "prometheus", "new relic", "splunk", "opentelemetry"},
    "testing_frameworks": {"jest", "pytest", "junit", "mocha", "rspec"},
    "typed_backend_languages": {"java", "c#", "go", "rust", "kotlin"},
    "scripting_languages": {"python", "ruby", "perl", "javascript"},
    "iac_tools": {"terraform", "pulumi", "cloudformation", "ansible"},
}

_TRANSFERABLE_CREDIT_OVERRIDES: Dict[str, float] = {
    "cloud": 0.80,  # AWS/Azure/GCP are highly interchangeable
    "sql_databases": 0.80,  # SQL is SQL; engine differences are minor
    "frontend_frameworks": 0.70,  # React/Vue/Angular share SPA concepts
    "ci_cd": 0.75,  # CI/CD concepts transfer well; config differs
    "container_orchestration": 0.75,
    "nosql_databases": 0.65,  # Document vs. wide-column diffs matter
    "ml_frameworks": 0.65,  # Core concepts shared; APIs differ
    "typed_backend_languages": 0.50,  # Type systems help but ecosystems differ
    "scripting_languages": 0.45,  # Different paradigms; lower transferability
}

_PROFICIENCY_MULTIPLIERS: Dict[str, float] = {
    "expert": 1.0,
    "senior": 1.0,
    "advanced": 0.95,
    "intermediate": 0.80,
    "mid": 0.80,
    "junior": 0.65,
    "beginner": 0.55,
    "learning": 0.45,
}


class TransferableMatch(TypedDict):
    requirement: str
    candidate_skill: str
    group: str
    credit: float


class SkillMatchResult(TypedDict):
    exact_matches: List[str]
    transferable_matches: List[TransferableMatch]
    missing: List[str]
    matched_points: float
    max_points: int
    normalized_score: float


@lru_cache(maxsize=1)
def _load_taxonomy() -> Dict[str, List[str]]:
    data = None
    for path in (_DEFAULT_TAXONOMY_PATH, _LEGACY_TAXONOMY_PATH):
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
            break
        except Exception:  # nosec B112 - fallback to alternate taxonomy source is intentional
            continue

    if data is None:
        return {}

    if not isinstance(data, dict):
        return {}

    normalized: Dict[str, List[str]] = {}
    for canonical, aliases in data.items():
        if not isinstance(canonical, str):
            continue
        canonical_clean = canonical.strip().lower()
        if not canonical_clean:
            continue
        if not isinstance(aliases, list):
            aliases = []
        cleaned_aliases = []
        for alias in aliases:
            if isinstance(alias, str) and alias.strip():
                cleaned_aliases.append(alias.strip().lower())
        normalized[canonical_clean] = cleaned_aliases
    return normalized


@lru_cache(maxsize=1)
def _alias_to_canonical() -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    taxonomy = _load_taxonomy()
    for canonical, aliases in taxonomy.items():
        mapping[normalize_skill_key(canonical)] = canonical
        for alias in aliases:
            mapping[normalize_skill_key(alias)] = canonical
    return mapping


@lru_cache(maxsize=1)
def _alias_phrases() -> List[tuple[str, str]]:
    phrases: List[tuple[str, str]] = []
    taxonomy = _load_taxonomy()
    for canonical, aliases in taxonomy.items():
        phrases.append((canonical, canonical))
        for alias in aliases:
            phrases.append((alias, canonical))
    phrases.sort(key=lambda item: len(item[0]), reverse=True)
    return phrases


def normalize_skill_key(skill: str) -> str:
    return _NORMALIZE_KEY_PATTERN.sub("", (skill or "").strip().lower())


def normalize_skill(skill: str) -> str:
    cleaned = re.sub(r"\s+", " ", (skill or "").strip().lower())
    if not cleaned:
        return ""
    canonical = _alias_to_canonical().get(normalize_skill_key(cleaned))
    if canonical:
        return canonical
    return cleaned


def normalize_skill_list(skills: Iterable[str]) -> List[str]:
    normalized: List[str] = []
    seen: set[str] = set()
    for skill in skills:
        canonical = normalize_skill(str(skill))
        if not canonical or canonical in seen:
            continue
        seen.add(canonical)
        normalized.append(canonical)
    return normalized


def parse_skill_csv(value: str) -> List[str]:
    if not isinstance(value, str):
        return []
    return normalize_skill_list(part for part in value.split(",") if str(part).strip())


def _transferable_group(skill: str) -> str:
    for group, members in _TRANSFERABLE_GROUPS.items():
        if skill in members:
            return group
    return ""


def transferable_groups() -> List[str]:
    return sorted(_TRANSFERABLE_GROUPS.keys())


def transferable_group(skill: str) -> str:
    canonical = normalize_skill(skill)
    if not canonical:
        return ""
    return _transferable_group(canonical)


def transferable_pair_group(requirement_skill: str, candidate_skill: str) -> str:
    requirement_canonical = normalize_skill(requirement_skill)
    candidate_canonical = normalize_skill(candidate_skill)
    if not requirement_canonical or not candidate_canonical:
        return ""
    if requirement_canonical == candidate_canonical:
        return ""
    requirement_group = _transferable_group(requirement_canonical)
    if not requirement_group:
        return ""
    if _transferable_group(candidate_canonical) != requirement_group:
        return ""
    return requirement_group


@lru_cache(maxsize=512)
def _phrase_pattern(term: str) -> re.Pattern[str]:
    escaped = re.escape(term)
    return re.compile(rf"(?<![a-z0-9+#]){escaped}(?![a-z0-9+#])", re.IGNORECASE)


def extract_skills_from_text(text: str, *, max_skills: int = 200) -> List[str]:
    raw_text = str(text or "")
    if not raw_text:
        return []

    text_lower = raw_text.lower()
    found: List[str] = []
    seen: set[str] = set()

    for alias_phrase, canonical in _alias_phrases():
        if not alias_phrase:
            continue
        if _phrase_pattern(alias_phrase).search(text_lower):
            if canonical not in seen:
                seen.add(canonical)
                found.append(canonical)
            if len(found) >= max_skills:
                return found

    tokens = _TOKEN_PATTERN.findall(text_lower)
    for token in tokens:
        canonical = normalize_skill(token)
        if not canonical or canonical in seen:
            continue
        if canonical in _load_taxonomy():
            seen.add(canonical)
            found.append(canonical)
            if len(found) >= max_skills:
                return found
    return found


def match_skills(
    *,
    requirements: Sequence[str],
    candidate_skills: Sequence[str],
    transferable_credit: float = 0.55,
    proficiency_map: Dict[str, str] | None = None,
) -> SkillMatchResult:
    req_norm = normalize_skill_list(requirements)
    cand_norm = normalize_skill_list(candidate_skills)
    cand_set = set(cand_norm)

    if not req_norm:
        return {
            "exact_matches": [],
            "transferable_matches": [],
            "missing": [],
            "matched_points": 0.0,
            "max_points": 0,
            "normalized_score": 1.0,
        }

    exact_matches: List[str] = []
    transferable_matches: List[TransferableMatch] = []
    missing: List[str] = []
    matched_points = 0.0

    transferable_credit_value = max(0.0, min(1.0, float(transferable_credit)))
    used_candidate_transferables: set[str] = set()

    for req_skill in req_norm:
        if req_skill in cand_set:
            proficiency = (proficiency_map or {}).get(req_skill, "")
            multiplier = _PROFICIENCY_MULTIPLIERS.get(proficiency.lower(), 1.0)
            exact_matches.append(req_skill)
            matched_points += multiplier
            continue

        req_group = _transferable_group(req_skill)
        if req_group:
            found_transferable = ""
            for candidate_skill in cand_norm:
                if candidate_skill in used_candidate_transferables:
                    continue
                if _transferable_group(candidate_skill) != req_group:
                    continue
                found_transferable = candidate_skill
                break
            if found_transferable:
                used_candidate_transferables.add(found_transferable)
                group_credit = _TRANSFERABLE_CREDIT_OVERRIDES.get(req_group, transferable_credit_value)
                transferable_matches.append(
                    {
                        "requirement": req_skill,
                        "candidate_skill": found_transferable,
                        "group": req_group,
                        "credit": group_credit,
                    }
                )
                matched_points += group_credit
                continue

        missing.append(req_skill)

    normalized_score = matched_points / float(len(req_norm))
    return {
        "exact_matches": exact_matches,
        "transferable_matches": transferable_matches,
        "missing": missing,
        "matched_points": round(matched_points, 6),
        "max_points": len(req_norm),
        "normalized_score": round(max(0.0, min(1.0, normalized_score)), 6),
    }


def find_requirement_mentions_in_text(requirements: Sequence[str], text: str) -> List[str]:
    text_lower = str(text or "").lower()
    if not text_lower:
        return []

    mentioned: List[str] = []
    for requirement in requirements:
        canonical = normalize_skill(str(requirement))
        if not canonical:
            continue
        if _phrase_pattern(canonical).search(text_lower):
            mentioned.append(canonical)
    return normalize_skill_list(mentioned)


__all__ = [
    "SkillMatchResult",
    "extract_skills_from_text",
    "find_requirement_mentions_in_text",
    "match_skills",
    "normalize_skill",
    "normalize_skill_list",
    "parse_skill_csv",
    "transferable_group",
    "transferable_groups",
    "transferable_pair_group",
]
