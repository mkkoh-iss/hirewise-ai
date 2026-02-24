from langchain_core.tools import tool
from typing import Dict, Any, List
from redis import Redis
import os
import json
import re
from openai import OpenAI
from shared.scoring_profiles import (
    DEFAULT_ROLE_FAMILY,
    resolve_matching_weights,
    resolve_role_profile,
    sanitize_role_family,
)
from shared.skill_matching import match_skills, parse_skill_csv

try:
    from ddgs import DDGS
except Exception:  # noqa: BLE001 - optional dependency in local/container builds
    DDGS = None

try:
    from langchain_openai import ChatOpenAI
except Exception:  # noqa: BLE001 - optional dependency in local/container builds
    ChatOpenAI = None

PREF_KEY = "candidate_scoring_weights"
PREF_KEY_ROLE_PREFIX = f"{PREF_KEY}:"
# Rebalanced defaults: emphasize must-haves and experience while avoiding
# disproportionate education penalties from incomplete resume parsing.
BASE_WEIGHTS = {"skills_mandatory": 45, "skills_preferred": 20, "experience": 25, "education": 10}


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
    }


def _normalize_preferences(raw: Any, *, fallback: Dict[str, float]) -> Dict[str, float]:
    if not isinstance(raw, dict):
        return fallback
    normalized = dict(fallback)
    for key in ("skills_mandatory", "skills_preferred", "experience", "education"):
        value = raw.get(key)
        if isinstance(value, (int, float)):
            normalized[key] = max(0.0, min(100.0, float(value)))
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
def missing_skills(candidate: str, job_skills: str, mandatory: bool) -> Dict:
    """Return missing skills from mandatory or preferred list."""

    candidate_skills = parse_skill_csv(candidate)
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
    candidate: str,
    job_skills: str,
    mandatory: bool,
    role_family: str = "",
    hard_job_skills: str = "",
) -> Dict:
    """Score candidate skills against job skills."""

    resolved_family = sanitize_role_family(role_family)
    prefs = get_preferences(resolved_family)
    profile = resolve_role_profile(resolved_family)
    weight_key = "skills_mandatory" if mandatory else "skills_preferred"
    weight = prefs.get(weight_key, BASE_WEIGHTS[weight_key])

    candidate_skills = parse_skill_csv(candidate)
    required_skills = parse_skill_csv(job_skills)
    hard_required_skills = parse_skill_csv(hard_job_skills) if mandatory else []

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
        }

    match_result = match_skills(
        requirements=required_skills,
        candidate_skills=candidate_skills,
        transferable_credit=_transferable_credit(),
    )
    raw_coverage_ratio = max(0.0, min(1.0, float(match_result["normalized_score"])))
    ratio_gamma_key = "mandatory_ratio_gamma" if mandatory else "preferred_ratio_gamma"
    ratio_gamma = max(0.5, min(1.0, float(profile.get(ratio_gamma_key, 1.0) or 1.0)))
    coverage_ratio = raw_coverage_ratio
    if 0.0 < raw_coverage_ratio < 1.0 and ratio_gamma != 1.0:
        # Use a bounded concave transform to avoid over-penalizing partial requirement overlap.
        coverage_ratio = raw_coverage_ratio ** ratio_gamma
    base_score = coverage_ratio * float(weight)
    hard_coverage_ratio = 1.0
    hard_matched_points = 0.0
    hard_penalty = 0.0
    hard_floor_applied = False
    if hard_required_skills:
        hard_result = match_skills(
            requirements=hard_required_skills,
            candidate_skills=candidate_skills,
            transferable_credit=_transferable_credit(),
        )
        hard_coverage_ratio = float(hard_result["normalized_score"])
        hard_matched_points = float(hard_result["matched_points"])
        hard_floor = float(profile.get("hard_mandatory_min_ratio", 0.0))
        penalty_ratio = float(profile.get("hard_mandatory_penalty_max", 0.2))
        if hard_floor > 0.0 and hard_coverage_ratio < hard_floor:
            hard_floor_applied = True
            deficit_ratio = (hard_floor - hard_coverage_ratio) / max(hard_floor, 0.05)
            hard_penalty = min(float(weight) * penalty_ratio, float(weight) * penalty_ratio * deficit_ratio)
    score = max(0.0, base_score - hard_penalty)
    exact_count = len(match_result["exact_matches"])
    transferable_count = len(match_result["transferable_matches"])
    matched = exact_count + transferable_count
    total = len(required_skills)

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
        "hard_required_total": len(hard_required_skills),
        "hard_matched_points": round(hard_matched_points, 6),
        "hard_coverage_ratio": round(max(0.0, min(1.0, hard_coverage_ratio)), 6),
        "hard_floor_applied": hard_floor_applied,
        "hard_penalty": round(hard_penalty, 4),
        "raw_coverage_ratio": round(raw_coverage_ratio, 6),
        "coverage_ratio": round(max(0.0, min(1.0, coverage_ratio)), 6),
        "ratio_gamma": round(ratio_gamma, 4),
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
    if year_gap >= 2.0:
        seniority = 5.0
    elif year_gap >= 0.0:
        seniority = 4.2
    elif year_gap >= -2.0:
        seniority = 3.2
    elif year_gap >= -4.0:
        seniority = 2.2
    else:
        seniority = 1.2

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
    """
    Score qualitative experience relevance (0-20) with sub-scores:
    - relevance: 0-10
    - seniority: 0-5 (weighted by years if relevant)
    - impact: 0-5
    Returns total score and breakdown.
    """
    
    prompt = f"""
    You are an expert recruiter evaluating a candidate's experience for a job.
    Job:
    - Role: {job_position}
    - Summary: {job_summary}
    - Seniority: {job_seniority}
    
    Candidate:
    - Experience Summary: {exp_summary}
    - Years of experience: {candidate_years}
    
    Score using these sub-scores:
    - "relevance" (0-10): How well the experience matches the role.
    - "seniority" (0-5): Leadership, ownership, and seniority signals; consider years of experience and job seniority fit, but do not exceed the range.
    - "impact" (0-5): Company/project quality and impact.
    
    Return a JSON object ONLY in this format:
    {{
      "relevance": number,
      "seniority": number,
      "impact": number
    }}
    
    Notes:
    - Ensure sub-scores are within the specified ranges.
    - Return valid JSON only.
    """
    
    source = "llm"
    try:
        llm = get_llm()
        response = llm.invoke(prompt)
    except Exception:
        source = "heuristic_fallback"
        response = type("_Result", (), {"content": ""})()

    try:
        data = json.loads(response.content.strip())
    except:
        source = "heuristic_fallback"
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
    prefs = get_preferences(resolved_family)
    weight = prefs.get("experience", BASE_WEIGHTS["experience"])

    relevance_scaled = (relevance / 20) * weight
    seniority_scaled = (seniority / 20) * weight
    impact_scaled = (impact / 20) * weight

    total = relevance_scaled + seniority_scaled + impact_scaled

    return {
        "score": round(total, 2),
        "breakdown": {
            "relevance": round(relevance_scaled, 2),
            "seniority": round(seniority_scaled, 2),
            "impact": round(impact_scaled, 2)
        },
        "source": source,
        "weight": float(weight),
        "role_family": resolved_family,
    }



@tool
def education_score(level: str, school: str, role_family: str = "") -> Dict:
    """Score education relevance without prestige-based ranking."""

    resolved_family = sanitize_role_family(role_family)
    prefs = get_preferences(resolved_family)
    weight = prefs.get("education", BASE_WEIGHTS["education"])

    normalized_level = (level or "").strip().lower()
    has_school = bool((school or "").strip())

    if not normalized_level and not has_school:
        # Missing education metadata should reduce confidence, not force rejection.
        return {
            "score": round(float(weight) * 0.6, 2),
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

    school_bonus = 2.0 if has_school else 0.5
    raw_score = min(12.0, raw_level + school_bonus)
    final_score = (raw_score / 12.0) * float(weight)
    return {
        "score": round(final_score, 2),
        "available": True,
        "weight": float(weight),
        "role_family": resolved_family,
    }


def get_university_ranking(university_name: str):
    
    cached = get_cached_ranking(normalize_university_name(university_name))

    if cached is not None:
        print(" -- Cached Ranking:", cached)
        return cached

    if DDGS is None:
        # Keep scoring deterministic when optional web-search dependency is absent.
        return -1

    query = f"{university_name} latest QS ranking"

    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=3, impersonate="edge"))
    except Exception:
        return -1

    print("\n", " -- Web Search Results:", results, "\n")

    rank = extract_ranking_with_llm(university_name, results)
    print(" -- LLM-parsed Ranking:", rank)

    if rank != -1:
        set_cached_ranking(normalize_university_name(university_name), rank)
    else:
        print(" -- Skipping cache (rank = -1, unsure result)")
    
    return rank


def normalize_university_name(name: str) -> str:
    return name.strip().lower()

def get_redis_client():
    redis_url = (
        os.getenv("REDIS_URL_LOCAL")
        or os.getenv("REDIS_URL")
        or "redis://redis:6379/0"
    )
    return Redis.from_url(redis_url, decode_responses=True)

def get_cached_ranking(university_name: str):
    try:
        r = get_redis_client()
        value = r.get(f"ranking:{university_name}")
        if value is None:
            return None
        return int(value)
    except Exception:
        return -1


def set_cached_ranking(university_name: str, ranking: str):
    try:
        r = get_redis_client()
        r.setex(f"ranking:{university_name}", 86400, ranking)
    except Exception:
        return


def extract_ranking_with_llm(university_name: str, search_results: list):
    combined_text = " ".join([r["body"] for r in search_results])
    
    prompt = f""" 
    You are extracting university ranking.
    Task:
    Find the latest QS world ranking of {university_name}.
     
    Rules:
    - Return ONLY a number (e.g. 8)
    - If multiple numbers appear, choose the most likely ranking
    - If unsure, return -1
    Text:
    {combined_text}
    """
    try:
        llm = get_llm()
        response = llm.invoke(prompt)
    except Exception:
        return -1

    try:
        return int(response.content.strip())
    except:
        return -1


def get_llm():
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY not found")
    model = os.getenv("MATCHING_LLM_MODEL", "gpt-4o-mini")
    if ChatOpenAI is not None:
        return ChatOpenAI(api_key=api_key, model=model)
    return _OpenAIInvoker(api_key=api_key, model=model)


@tool
def final_score(mandatory: float,
                preferred: float,
                experience: float,
                education: float,
                role_family: str = "",
                mandatory_hard_ratio: float = 1.0,
                mandatory_hard_penalty: float = 0.0) -> Dict:
    """Aggregate all score components."""

    resolved_family = sanitize_role_family(role_family)
    prefs = get_preferences(resolved_family)
    profile = resolve_role_profile(resolved_family)
    mandatory_weight = float(prefs.get("skills_mandatory", BASE_WEIGHTS["skills_mandatory"]) or 0.0)
    experience_weight = float(prefs.get("experience", BASE_WEIGHTS["experience"]) or 0.0)

    mandatory_ratio = 1.0
    if mandatory_weight > 0.0:
        mandatory_ratio = max(0.0, min(1.0, float(mandatory) / mandatory_weight))

    experience_ratio = 0.0
    if experience_weight > 0.0:
        experience_ratio = max(0.0, min(1.0, float(experience) / experience_weight))

    # Strong experience can recover some score when there are partial mandatory gaps,
    # but it cannot fully override severe mandatory shortfalls.
    recovery_bonus = 0.0
    if mandatory_ratio < 1.0:
        recoverable_gap = max(0.0, min(0.6, 1.0 - mandatory_ratio))
        recovery_strength = max(0.0, (experience_ratio - 0.55) / 0.45)
        recovery_bonus = _experience_recovery_max() * recoverable_gap * recovery_strength
        if mandatory_ratio < 0.4:
            recovery_bonus *= 0.25

    hard_ratio = max(0.0, min(1.0, float(mandatory_hard_ratio)))
    hard_floor = max(0.0, min(1.0, float(profile.get("hard_mandatory_min_ratio", 0.0))))
    hard_floor_penalty_total = 0.0
    if hard_floor > 0.0 and hard_ratio < hard_floor:
        penalty_cap_ratio = max(0.0, min(1.0, float(profile.get("hard_mandatory_penalty_max", 0.2))))
        penalty_cap = mandatory_weight * penalty_cap_ratio
        deficit = (hard_floor - hard_ratio) / max(hard_floor, 0.05)
        hard_floor_penalty_total = min(penalty_cap, penalty_cap * deficit)

    prior_hard_penalty = max(0.0, float(mandatory_hard_penalty or 0.0))
    # Prevent double-counting the hard-mandatory penalty across component and aggregate stages.
    hard_floor_penalty = max(0.0, hard_floor_penalty_total - prior_hard_penalty)

    total = mandatory + preferred + experience + education + recovery_bonus - hard_floor_penalty
    total = min(100.0, max(0.0, total))

    return {
        "total_score": round(total, 2),
        "role_family": resolved_family,
        "components": {
            "mandatory": mandatory,
            "preferred": preferred,
            "experience": experience,
            "education": education,
            "experience_recovery_bonus": round(recovery_bonus, 2),
            "hard_floor_penalty": round(hard_floor_penalty, 2),
            "hard_floor_penalty_total": round(hard_floor_penalty_total, 2),
            "prior_hard_penalty": round(prior_hard_penalty, 2),
            "mandatory_hard_ratio": round(hard_ratio, 4),
        }
    }


tools = [missing_skills, skill_score, experience_score, education_score, final_score]
tools_dict = {t.name: t for t in tools}
