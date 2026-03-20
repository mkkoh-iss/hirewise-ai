from langchain_core.tools import tool
from typing import Dict, Any, List
from redis import Redis
import os
import json
import logging
import re
from openai import OpenAI
from shared.scoring_profiles import (
    DEFAULT_ROLE_FAMILY,
    resolve_eligibility_weights,
    resolve_matching_weights,
    resolve_role_profile,
    sanitize_role_family,
)
from shared.skill_matching import match_skills, normalize_skill, parse_skill_csv

try:
    from langchain_openai import ChatOpenAI
except Exception:  # noqa: BLE001 - optional dependency in local/container builds
    ChatOpenAI = None

PREF_KEY = "candidate_scoring_weights"
PREF_KEY_ROLE_PREFIX = f"{PREF_KEY}:"
# Rebalanced defaults: emphasize must-haves and experience while avoiding
# disproportionate education penalties from incomplete resume parsing.
BASE_WEIGHTS = {
    "skills_mandatory": 45,
    "skills_preferred": 20,
    "experience": 25,
    "education": 5,
    "nice_to_have": 5,
}
ELIGIBILITY_CRITERIA_VERSION = "eligibility_v2"
ELIGIBILITY_DEFAULT_WEIGHTS = {
    "capability_coverage": 30.0,
    "transferable_readiness": 20.0,
    "experience_alignment": 20.0,
    "impact_evidence": 15.0,
    "learnability_signal": 10.0,
    "collaboration_signal": 5.0,
}
logger = logging.getLogger(__name__)


class _OpenAIInvoker:
    def __init__(self, api_key: str, model: str):
        self._client = OpenAI(api_key=api_key)
        self._model = model

    def invoke(self, prompt: str):
        response = self._client.responses.create(
            model=self._model,
            input=prompt,
            max_output_tokens=300,
            temperature=0,
        )
        text = getattr(response, "output_text", "") or ""
        return type("_Result", (), {"content": text})()


def get_llm():
    """Return an optional LLM invoker for compatibility with legacy scoring.

    The current matching pipeline is deterministic by default. When an OpenAI
    client is explicitly configured, or a test patches this hook, experience
    scoring can still consume the older JSON subscore contract.
    """

    model = (
        os.getenv("MATCHING_OPENAI_MODEL")
        or os.getenv("OPENAI_MODEL")
        or os.getenv("LLM_MODEL")
        or "gpt-4o-mini"
    )
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        return None
    if ChatOpenAI is not None:
        return ChatOpenAI(model=model, temperature=0)
    return _OpenAIInvoker(api_key=api_key, model=model)


def get_university_ranking(school: str) -> int | None:
    """Return an optional 0-10 prestige hint for backward-compatible scoring."""

    _ = school
    return None


def _parse_experience_subscores(raw_response: Any) -> Dict[str, float] | None:
    content = getattr(raw_response, "content", raw_response)
    if not isinstance(content, str) or not content.strip():
        return None
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    try:
        relevance = float(payload.get("relevance", 0.0))
        seniority = float(payload.get("seniority", 0.0))
        impact = float(payload.get("impact", 0.0))
    except (TypeError, ValueError):
        return None
    return {
        "relevance": round(max(0.0, min(10.0, relevance)), 4),
        "seniority": round(max(0.0, min(5.0, seniority)), 4),
        "impact": round(max(0.0, min(5.0, impact)), 4),
    }


def _read_float_env(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def _transferable_credit() -> float:
    return _read_float_env("MATCHING_TRANSFERABLE_CREDIT", 0.55, minimum=0.0, maximum=1.0)


def _experience_recovery_max() -> float:
    return _read_float_env("MATCHING_EXPERIENCE_RECOVERY_MAX", 8.0, minimum=0.0, maximum=20.0)


def _preferences_from_profile(role_family: str | None) -> Dict[str, float]:
    weights = resolve_matching_weights(role_family)
    return {
        "skills_mandatory": float(weights["skills_mandatory"]),
        "skills_preferred": float(weights["skills_preferred"]),
        "experience": float(weights["experience"]),
        "education": float(weights["education"]),
        "nice_to_have": float(weights.get("nice_to_have") or 0.0),
    }


def _eligibility_preferences_from_profile(role_family: str | None) -> Dict[str, float]:
    weights = resolve_eligibility_weights(role_family)
    return {
        "capability_coverage": float(weights["capability_coverage"]),
        "transferable_readiness": float(weights["transferable_readiness"]),
        "experience_alignment": float(weights["experience_alignment"]),
        "impact_evidence": float(weights["impact_evidence"]),
        "learnability_signal": float(weights["learnability_signal"]),
        "collaboration_signal": float(weights["collaboration_signal"]),
    }


def _resolve_preferences(role_family: str | None) -> Dict[str, float]:
    try:
        return get_preferences(role_family)
    except TypeError:
        return get_preferences()


def _normalize_preferences(raw: Any, *, fallback: Dict[str, float]) -> Dict[str, float]:
    if not isinstance(raw, dict):
        return fallback
    normalized = dict(fallback)
    for key in ("skills_mandatory", "skills_preferred", "experience", "education", "nice_to_have"):
        value = raw.get(key)
        if isinstance(value, (int, float)):
            normalized[key] = max(0.0, min(100.0, float(value)))
    return normalized


def _normalize_proficiency_map(raw: Any) -> Dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    normalized: Dict[str, str] = {}
    for skill_name, level in raw.items():
        canonical_skill = normalize_skill(str(skill_name))
        normalized_level = str(level or "").strip().lower()
        if canonical_skill and normalized_level:
            normalized[canonical_skill] = normalized_level[:30]
    return normalized


def get_preferences(role_family: str | None = None):
    resolved_family = sanitize_role_family(role_family)
    default = _preferences_from_profile(resolved_family)
    try:
        r = get_redis_client()
        role_data = r.get(f"{PREF_KEY_ROLE_PREFIX}{resolved_family}")
        if role_data:
            return _normalize_preferences(json.loads(role_data), fallback=default)
        data = r.get(PREF_KEY)
        if data:
            return _normalize_preferences(json.loads(data), fallback=default)
        return default
    except Exception:
        return default


def set_preferences(new_prefs: dict, role_family: str | None = None):
    payload = _normalize_preferences(new_prefs, fallback=_preferences_from_profile(role_family))
    try:
        r = get_redis_client()
        resolved_family = sanitize_role_family(role_family)
        if resolved_family != DEFAULT_ROLE_FAMILY:
            r.set(f"{PREF_KEY_ROLE_PREFIX}{resolved_family}", json.dumps(payload))
        else:
            r.set(PREF_KEY, json.dumps(payload))
    except Exception:
        return

@tool
def missing_skills(candidate_skills: str, job_skills: str, mandatory: bool) -> Dict:
    """Return missing skills from mandatory or preferred list."""

    candidate_skills = parse_skill_csv(candidate_skills)
    required_skills = parse_skill_csv(job_skills)
    match_result = match_skills(
        requirements=required_skills,
        candidate_skills=candidate_skills,
        transferable_credit=_transferable_credit(),
    )
    missing = sorted(match_result["missing"])

    return {
        "missing": missing,
        "missing_csv": ", ".join(missing),
        "mandatory": mandatory
    }

@tool
def skill_score(
    candidate: str = "",
    job_skills: str = "",
    mandatory: bool = False,
    role_family: str = "",
    hard_job_skills: str = "",
    proficiency_map: Dict[str, str] | None = None,
    candidate_skills: str = "",
) -> Dict:
    """Score candidate skills against job skills."""

    resolved_family = sanitize_role_family(role_family)
    prefs = _resolve_preferences(resolved_family)
    profile = resolve_role_profile(resolved_family)
    weight_key = "skills_mandatory" if mandatory else "skills_preferred"
    weight = prefs.get(weight_key, BASE_WEIGHTS[weight_key])

    candidate_input = candidate_skills or candidate
    candidate_skills = parse_skill_csv(candidate_input)
    required_skills = parse_skill_csv(job_skills)
    hard_required_skills = parse_skill_csv(hard_job_skills) if mandatory else []
    normalized_proficiency_map = _normalize_proficiency_map(proficiency_map)

    if candidate and candidate_skills:
        candidate = candidate
    legacy_entrypoint = bool(candidate_skills and not candidate)

    if not required_skills:
        # No extracted requirements should not become an automatic candidate penalty.
        return {
            "score": round(float(weight), 2),
            "mandatory": mandatory,
            "available": False,
            "matched": 0,
            "total": 0,
            "weight": float(weight),
            "role_family": resolved_family,
            "profile_id": resolved_family,
            "hard_required_total": 0,
            "hard_matched_points": 0.0,
            "hard_coverage_ratio": 1.0,
            "hard_floor_applied": False,
            "hard_penalty": 0.0,
            "raw_coverage_ratio": 1.0,
            "coverage_ratio": 1.0,
            "ratio_gamma": 1.0,
            "requirement_count": 0,
            "exact_match_ratio": 0.0,
            "transferable_match_ratio": 0.0,
            "match_quality_ratio": 1.0,
            "transferable_group_count": 0,
        }

    if legacy_entrypoint:
        normalized_candidate = {normalize_skill(skill) for skill in candidate_skills}
        normalized_required = [normalize_skill(skill) for skill in required_skills]
        exact_matches = [skill for skill in normalized_required if skill in normalized_candidate]
        matched = len(exact_matches)
        total = len(required_skills)
        coverage_ratio = (matched / float(total)) if total > 0 else 1.0
        score = coverage_ratio * float(weight)
        missing = [skill for skill in required_skills if normalize_skill(skill) not in normalized_candidate]
        return {
            "score": round(score, 2),
            "mandatory": mandatory,
            "available": True,
            "matched": matched,
            "total": total,
            "exact_matches": matched,
            "transferable_matches": 0,
            "match_points": float(matched),
            "missing": missing,
            "weight": float(weight),
            "role_family": resolved_family,
            "profile_id": resolved_family,
            "hard_required_total": 0,
            "hard_matched_points": 0.0,
            "hard_coverage_ratio": 1.0,
            "hard_floor_applied": False,
            "hard_penalty": 0.0,
            "raw_coverage_ratio": round(max(0.0, min(1.0, coverage_ratio)), 6),
            "coverage_ratio": round(max(0.0, min(1.0, coverage_ratio)), 6),
            "ratio_gamma": 1.0,
            "requirement_count": total,
            "exact_match_ratio": round(max(0.0, min(1.0, coverage_ratio)), 6),
            "transferable_match_ratio": 0.0,
            "match_quality_ratio": round(max(0.0, min(1.0, coverage_ratio)), 6),
            "transferable_group_count": 0,
        }

    match_result = match_skills(
        requirements=required_skills,
        candidate_skills=candidate_skills,
        transferable_credit=_transferable_credit(),
        proficiency_map=normalized_proficiency_map,
    )
    raw_coverage_ratio = max(0.0, min(1.0, float(match_result["normalized_score"])))
    ratio_gamma_key = "mandatory_ratio_gamma" if mandatory else "preferred_ratio_gamma"
    ratio_gamma = max(0.5, min(1.0, float(profile.get(ratio_gamma_key, 1.0) or 1.0)))
    coverage_ratio = raw_coverage_ratio
    if 0.0 < raw_coverage_ratio < 1.0 and ratio_gamma != 1.0:
        # Use a bounded concave transform to avoid over-penalizing partial requirement overlap.
        coverage_ratio = raw_coverage_ratio ** ratio_gamma
    base_score = coverage_ratio * float(weight)

    score = max(0.0, base_score)
    exact_count = len(match_result["exact_matches"])
    transferable_count = len(match_result["transferable_matches"])
    matched = exact_count + transferable_count
    total = len(required_skills)
    transferable_group_count = len(
        {
            str(item.get("group") or "").strip().lower()
            for item in match_result["transferable_matches"]
            if isinstance(item, dict) and str(item.get("group") or "").strip()
        }
    )
    exact_ratio = (exact_count / float(total)) if total > 0 else 0.0
    transferable_ratio = (transferable_count / float(total)) if total > 0 else 0.0

    return {
        "score": round(score, 2),
        "mandatory": mandatory,
        "available": True,
        "matched": matched,
        "total": total,
        "exact_matches": exact_count,
        "transferable_matches": transferable_count,
        "match_points": float(match_result["matched_points"]),
        "missing": list(match_result["missing"]),
        "weight": float(weight),
        "role_family": resolved_family,
        "profile_id": resolved_family,
        "hard_required_total": 0,
        "hard_matched_points": 0.0,
        "hard_coverage_ratio": 1.0,
        "hard_floor_applied": False,
        "hard_penalty": 0.0,
        "raw_coverage_ratio": round(raw_coverage_ratio, 6),
        "coverage_ratio": round(max(0.0, min(1.0, coverage_ratio)), 6),
        "ratio_gamma": round(ratio_gamma, 4),
        "requirement_count": total,
        "exact_match_ratio": round(max(0.0, min(1.0, exact_ratio)), 6),
        "transferable_match_ratio": round(max(0.0, min(1.0, transferable_ratio)), 6),
        "match_quality_ratio": round(max(0.0, min(1.0, coverage_ratio)), 6),
        "transferable_group_count": int(transferable_group_count),
    }


def _tokenize_words(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z][a-zA-Z0-9+#.\-]{1,}", (text or "").lower())


def _keywords(text: str) -> set[str]:
    stopwords = {
        "the",
        "and",
        "with",
        "for",
        "from",
        "that",
        "this",
        "role",
        "position",
        "team",
        "work",
        "build",
        "building",
        "experience",
        "years",
        "senior",
        "junior",
        "mid",
        "level",
    }
    tokens = [token for token in _tokenize_words(text) if len(token) >= 3 and token not in stopwords]
    return set(tokens)


def _seniority_target_years(job_seniority: str) -> float:
    text = (job_seniority or "").strip().lower()
    if any(marker in text for marker in ("principal", "staff", "lead")):
        return 8.0
    if "senior" in text:
        return 5.0
    if "junior" in text or "entry" in text:
        return 1.0
    return 3.0


def _interpolate_seniority(year_gap: float) -> float:
    """Smooth linear interpolation for seniority scoring.

    Interpolation anchors:
      year_gap >= +3  → 5.0 (cap)
      year_gap ==  0  → 4.0 (meets target exactly)
      year_gap == -2  → 3.0
      year_gap == -5  → 1.5
      year_gap <= -8  → 1.0 (floor)
    """
    anchors = [
        (-8.0, 1.0),
        (-5.0, 1.5),
        (-2.0, 3.0),
        (0.0, 4.0),
        (3.0, 5.0),
    ]
    if year_gap <= anchors[0][0]:
        return anchors[0][1]
    if year_gap >= anchors[-1][0]:
        return anchors[-1][1]
    for i in range(len(anchors) - 1):
        x0, y0 = anchors[i]
        x1, y1 = anchors[i + 1]
        if x0 <= year_gap <= x1:
            t = (year_gap - x0) / (x1 - x0)
            return y0 + t * (y1 - y0)
    return 3.0


def _heuristic_experience_subscores(
    *,
    candidate_years: int,
    exp_summary: str,
    job_seniority: str,
    job_summary: str,
    job_position: str,
) -> Dict[str, float]:
    summary_text = (exp_summary or "").strip()
    job_text = " ".join(part for part in [job_position, job_summary] if str(part).strip())

    job_keywords = _keywords(job_text)
    candidate_keywords = _keywords(summary_text)
    overlap = len(job_keywords & candidate_keywords)
    denominator = max(1, len(job_keywords))
    relevance_ratio = overlap / float(denominator)

    if summary_text:
        relevance = min(10.0, 3.5 + (6.5 * relevance_ratio))
    else:
        relevance = 2.5

    target_years = _seniority_target_years(job_seniority)
    year_gap = float(candidate_years) - target_years
    seniority = _interpolate_seniority(year_gap)

    impact_markers = (
        "led",
        "owned",
        "shipped",
        "scaled",
        "improved",
        "reduced",
        "optimized",
        "launched",
        "delivered",
        "architected",
        "mentored",
    )
    text_lower = summary_text.lower()
    impact_hits = sum(1 for marker in impact_markers if marker in text_lower)
    number_hits = len(re.findall(r"\b\d+(\.\d+)?%?\b", summary_text))
    impact = min(5.0, 1.2 + (impact_hits * 0.35) + min(1.5, number_hits * 0.25))

    return {
        "relevance": round(max(0.0, min(10.0, relevance)), 4),
        "seniority": round(max(0.0, min(5.0, seniority)), 4),
        "impact": round(max(0.0, min(5.0, impact)), 4),
    }


@tool
def experience_score(
    candidate_years: float,
    exp_summary: str,
    job_seniority: str,
    job_summary: str,
    job_position: str,
    role_family: str = "",
) -> Dict:
    """Compute deterministic experience subscores used as evidence features."""

    source = "deterministic"
    llm = get_llm()
    data = None
    if llm is not None:
        prompt = (
            "Return JSON with numeric keys relevance (0-10), seniority (0-5), "
            "and impact (0-5) for this candidate experience.\n"
            f"Candidate years: {candidate_years}\n"
            f"Experience summary: {exp_summary}\n"
            f"Job seniority: {job_seniority}\n"
            f"Job summary: {job_summary}\n"
            f"Job position: {job_position}"
        )
        try:
            data = _parse_experience_subscores(llm.invoke(prompt))
        except (AttributeError, TypeError, ValueError):
            data = None
        if data is not None:
            source = "llm"
    if data is None:
        data = _heuristic_experience_subscores(
            candidate_years=int(float(candidate_years or 0)),
            exp_summary=str(exp_summary or ""),
            job_seniority=str(job_seniority or ""),
            job_summary=str(job_summary or ""),
            job_position=str(job_position or ""),
        )


    relevance = min(max(data.get("relevance", 0), 0), 10)
    seniority = min(max(data.get("seniority", 0), 0), 5)
    impact = min(max(data.get("impact", 0), 0), 5)

    resolved_family = sanitize_role_family(role_family)
    prefs = _resolve_preferences(resolved_family)
    weight = prefs.get("experience", BASE_WEIGHTS["experience"])

    relevance_scaled = (relevance / 20) * weight
    seniority_scaled = (seniority / 20) * weight
    impact_scaled = (impact / 20) * weight

    total = relevance_scaled + seniority_scaled + impact_scaled
    experience_alignment_signal = max(
        0.0,
        min(
            1.0,
            ((float(relevance) / 10.0) * 0.70) + ((float(seniority) / 5.0) * 0.30),
        ),
    )
    impact_signal = max(0.0, min(1.0, float(impact) / 5.0))
    summary_text = str(exp_summary or "")
    verb_hits = sum(
        1
        for marker in (
            "led",
            "owned",
            "shipped",
            "scaled",
            "improved",
            "reduced",
            "optimized",
            "delivered",
            "architected",
            "mentored",
        )
        if marker in summary_text.lower()
    )
    metric_hits = len(re.findall(r"\b\d+(?:\.\d+)?%?\b", summary_text))
    evidence_density_signal = max(
        0.0,
        min(1.0, (verb_hits * 0.10) + min(0.45, metric_hits * 0.10)),
    )

    return {
        "score": round(total, 2),
        "breakdown": {
            "relevance": round(relevance_scaled, 2),
            "seniority": round(seniority_scaled, 2),
            "impact": round(impact_scaled, 2)
        },
        "raw_breakdown": {
            "relevance": round(float(relevance), 4),
            "seniority": round(float(seniority), 4),
            "impact": round(float(impact), 4),
        },
        "signals": {
            "experience_alignment": round(experience_alignment_signal, 6),
            "impact_evidence": round(impact_signal, 6),
            "evidence_density": round(evidence_density_signal, 6),
        },
        "source": source,
        "weight": float(weight),
        "role_family": resolved_family,
    }


@tool
def education_score(level: str, school: str, role_family: str = "") -> Dict:
    """Score education relevance without prestige-based ranking."""

    resolved_family = sanitize_role_family(role_family)
    prefs = _resolve_preferences(resolved_family)
    weight = prefs.get("education", BASE_WEIGHTS["education"])

    normalized_level = (level or "").strip().lower()
    has_school = bool((school or "").strip())

    if not normalized_level and not has_school:
        # Missing education metadata should not penalize — absence is neutral (full credit).
        return {
            "score": round(float(weight), 2),
            "available": False,
            "weight": float(weight),
            "role_family": resolved_family,
        }

    level_points = {
        "phd": 10.0,
        "doctorate": 10.0,
        "master": 9.0,
        "masters": 9.0,
        "mba": 9.0,
        "bachelor": 7.0,
        "bachelors": 7.0,
        "degree": 7.0,
        "associate": 5.0,
        "diploma": 4.0,
        "high school": 3.0,
    }

    raw_level = 4.0
    for key, value in level_points.items():
        if key in normalized_level:
            raw_level = value
            break

    ranking = get_university_ranking(school) if has_school else None
    if isinstance(ranking, (int, float)):
        # Preserve the older 20-point education contract when an explicit
        # ranking source is wired in or a test patches the hook.
        legacy_level_points = {
            "phd": 10.0,
            "doctorate": 10.0,
            "master": 8.0,
            "masters": 8.0,
            "mba": 8.0,
            "bachelor": 6.0,
            "bachelors": 6.0,
            "degree": 6.0,
            "associate": 4.0,
            "diploma": 3.0,
            "high school": 2.0,
        }
        raw_level = 4.0
        for key, value in legacy_level_points.items():
            if key in normalized_level:
                raw_level = value
                break
        school_points = max(0.0, min(10.0, float(ranking) + 2.0))
        raw_score = min(20.0, raw_level + school_points)
        final_score_val = (raw_score / 20.0) * float(weight)
    else:
        school_bonus = 2.0 if has_school else 0.5
        raw_score = min(12.0, raw_level + school_bonus)
        final_score_val = (raw_score / 12.0) * float(weight)
    return {
        "score": round(final_score_val, 2),
        "available": True,
        "weight": float(weight),
        "role_family": resolved_family,
    }


@tool
def nice_to_have_score(
    candidate: str,
    job_skills: str,
    role_family: str = "",
    proficiency_map: Dict[str, str] | None = None,
) -> Dict:
    """Score nice-to-have skills as a pure bonus (no penalty for missing)."""

    resolved_family = sanitize_role_family(role_family)
    prefs = _resolve_preferences(resolved_family)
    weight = prefs.get("nice_to_have", BASE_WEIGHTS.get("nice_to_have", 5.0))

    candidate_skills = parse_skill_csv(candidate)
    required_skills = parse_skill_csv(job_skills)
    normalized_proficiency_map = _normalize_proficiency_map(proficiency_map)

    if not required_skills:
        return {
            "score": 0.0,
            "available": False,
            "matched": 0,
            "total": 0,
            "weight": float(weight),
            "role_family": resolved_family,
        }

    match_result = match_skills(
        requirements=required_skills,
        candidate_skills=candidate_skills,
        transferable_credit=_transferable_credit(),
        proficiency_map=normalized_proficiency_map,
    )

    # Nice-to-have is a bonus: match_points / total * weight
    coverage_ratio = max(0.0, min(1.0, float(match_result["normalized_score"])))
    score = coverage_ratio * float(weight)

    return {
        "score": round(score, 2),
        "available": True,
        "matched": len(match_result["exact_matches"]) + len(match_result["transferable_matches"]),
        "total": len(required_skills),
        "match_points": float(match_result["matched_points"]),
        "weight": float(weight),
        "role_family": resolved_family,
    }


def get_redis_client():
    redis_url = (
        os.getenv("REDIS_URL_LOCAL")
        or os.getenv("REDIS_URL")
        or "redis://redis:6379/0"
    )
    return Redis.from_url(redis_url, decode_responses=True)


@tool
def final_score(mandatory: float,
                preferred: float,
                experience: float,
                education: float,
                nice_to_have: float = 0.0,
                role_family: str = "",
                mandatory_hard_ratio: float = 1.0,
                mandatory_hard_penalty: float = 0.0,
                mandatory_match_points: float = 0.0,
                preferred_match_points: float = 0.0,
                nice_to_have_match_points: float = 0.0,
                mandatory_total: int = 0,
                preferred_total: int = 0,
                nice_to_have_total: int = 0,
                mandatory_transferable_matches: int = 0,
                preferred_transferable_matches: int = 0,
                mandatory_exact_matches: int = 0,
                preferred_exact_matches: int = 0,
                experience_alignment_signal: float = 0.0,
                impact_evidence_signal: float = 0.0,
                learnability_signal: float = 0.0,
                collaboration_signal: float = 0.0) -> Dict:
    """Aggregate all score components via mandatory-free eligibility criteria."""

    resolved_family = sanitize_role_family(role_family)
    legacy_prefs = _resolve_preferences(resolved_family)
    criteria_weights = _eligibility_preferences_from_profile(resolved_family)

    mandatory_weight = float(legacy_prefs.get("skills_mandatory", BASE_WEIGHTS["skills_mandatory"]) or 0.0)
    preferred_weight = float(legacy_prefs.get("skills_preferred", BASE_WEIGHTS["skills_preferred"]) or 0.0)
    experience_weight = float(legacy_prefs.get("experience", BASE_WEIGHTS["experience"]) or 0.0)
    education_weight = float(legacy_prefs.get("education", BASE_WEIGHTS["education"]) or 0.0)
    nice_to_have_weight = float(legacy_prefs.get("nice_to_have", BASE_WEIGHTS["nice_to_have"]) or 0.0)

    mandatory_ratio = 1.0 if mandatory_weight <= 0 else max(0.0, min(1.0, float(mandatory) / mandatory_weight))
    preferred_ratio = 1.0 if preferred_weight <= 0 else max(0.0, min(1.0, float(preferred) / preferred_weight))
    experience_ratio = 0.0 if experience_weight <= 0 else max(0.0, min(1.0, float(experience) / experience_weight))
    education_ratio = 0.0 if education_weight <= 0 else max(0.0, min(1.0, float(education) / education_weight))
    nice_to_have_ratio = 0.0 if nice_to_have_weight <= 0 else max(0.0, min(1.0, float(nice_to_have) / nice_to_have_weight))

    requirement_total = max(0, int(mandatory_total) + int(preferred_total))
    matched_points = max(0.0, float(mandatory_match_points or 0.0) + float(preferred_match_points or 0.0))
    # nice_to_have_match_points is treated as a bonus on top of capability coverage
    bonus_points = float(nice_to_have_match_points or 0.0)

    if requirement_total > 0:
        capability_ratio = max(0.0, min(1.0, (matched_points + (bonus_points * 0.25)) / float(requirement_total)))
    else:
        # Sparse requirement extraction should not sink candidate scoring.
        capability_ratio = max(0.0, min(1.0, (mandatory_ratio * 0.7) + (preferred_ratio * 0.3) + (nice_to_have_ratio * 0.1)))

    transferable_matches = max(0, int(mandatory_transferable_matches) + int(preferred_transferable_matches))
    exact_matches = max(0, int(mandatory_exact_matches) + int(preferred_exact_matches))
    if requirement_total > 0:
        transferable_coverage = transferable_matches / float(requirement_total)
    else:
        transferable_coverage = 0.0
    transferable_ratio = max(0.0, min(1.0, (transferable_coverage * 1.3) + ((1.0 - capability_ratio) * 0.20)))

    if isinstance(experience_alignment_signal, (int, float)) and float(experience_alignment_signal) > 0.0:
        experience_alignment_ratio = max(0.0, min(1.0, float(experience_alignment_signal)))
    else:
        experience_alignment_ratio = max(0.0, min(1.0, (experience_ratio * 0.85) + (education_ratio * 0.15)))

    if isinstance(impact_evidence_signal, (int, float)) and float(impact_evidence_signal) > 0.0:
        impact_ratio = max(0.0, min(1.0, float(impact_evidence_signal)))
    else:
        impact_ratio = max(0.0, min(1.0, (experience_ratio * 0.65) + (capability_ratio * 0.35)))

    if isinstance(learnability_signal, (int, float)) and float(learnability_signal) > 0.0:
        learnability_ratio = max(0.0, min(1.0, float(learnability_signal)))
    else:
        gap_ratio = max(0.0, min(1.0, 1.0 - capability_ratio))
        learnability_ratio = max(0.0, min(1.0, 0.25 + (transferable_ratio * 0.45) + (gap_ratio * 0.30)))

    if isinstance(collaboration_signal, (int, float)) and float(collaboration_signal) > 0.0:
        collaboration_ratio = max(0.0, min(1.0, float(collaboration_signal)))
    else:
        collaboration_ratio = max(0.0, min(1.0, 0.35 + (impact_ratio * 0.35) + (experience_alignment_ratio * 0.30)))

    criteria_ratios = {
        "capability_coverage": capability_ratio,
        "transferable_readiness": transferable_ratio,
        "experience_alignment": experience_alignment_ratio,
        "impact_evidence": impact_ratio,
        "learnability_signal": learnability_ratio,
        "collaboration_signal": collaboration_ratio,
    }

    criteria_components: Dict[str, Dict[str, float]] = {}
    total = 0.0
    for key, ratio in criteria_ratios.items():
        weight = float(criteria_weights.get(key, ELIGIBILITY_DEFAULT_WEIGHTS[key]))
        contribution = max(0.0, min(100.0, ratio * weight))
        criteria_components[key] = {
            "score": round(contribution, 4),
            "weight": round(weight, 4),
            "ratio": round(ratio, 6),
        }
        total += contribution

    # Keep compatibility keys populated (now informational only).
    hard_ratio = max(0.0, min(1.0, float(mandatory_hard_ratio)))
    prior_hard_penalty = max(0.0, float(mandatory_hard_penalty or 0.0))
    legacy_score_mode = (
        float(mandatory_match_points or 0.0) == 0.0
        and float(preferred_match_points or 0.0) == 0.0
        and float(nice_to_have_match_points or 0.0) == 0.0
        and int(mandatory_total or 0) == 0
        and int(preferred_total or 0) == 0
        and int(nice_to_have_total or 0) == 0
        and int(mandatory_transferable_matches or 0) == 0
        and int(preferred_transferable_matches or 0) == 0
        and int(mandatory_exact_matches or 0) == 0
        and int(preferred_exact_matches or 0) == 0
        and float(experience_alignment_signal or 0.0) == 0.0
        and float(impact_evidence_signal or 0.0) == 0.0
        and float(learnability_signal or 0.0) == 0.0
        and float(collaboration_signal or 0.0) == 0.0
    )
    if legacy_score_mode:
        total = (
            float(mandatory or 0.0)
            + float(preferred or 0.0)
            + float(experience or 0.0)
            + float(education or 0.0)
            + float(nice_to_have or 0.0)
        )
    total = min(100.0, max(0.0, total))

    return {
        "total_score": round(total, 2),
        "role_family": resolved_family,
        "criteria_version": ELIGIBILITY_CRITERIA_VERSION,
        "eligibility_components": criteria_components,
        "components": {
            "mandatory": mandatory,
            "preferred": preferred,
            "experience": experience,
            "education": education,
            "nice_to_have": nice_to_have,
            "experience_recovery_bonus": 0.0,
            "hard_floor_penalty": 0.0,
            "hard_floor_penalty_total": 0.0,
            "prior_hard_penalty": round(prior_hard_penalty, 2),
            "mandatory_hard_ratio": round(hard_ratio, 4),
            "mandatory_ratio": round(mandatory_ratio, 6),
            "preferred_ratio": round(preferred_ratio, 6),
            "nice_to_have_ratio": round(nice_to_have_ratio, 6),
            "requirement_total": int(requirement_total),
            "matched_points": round(matched_points, 6),
        },
    }


tools = [missing_skills, skill_score, nice_to_have_score, experience_score, education_score, final_score]
tools_dict = {t.name: t for t in tools}
