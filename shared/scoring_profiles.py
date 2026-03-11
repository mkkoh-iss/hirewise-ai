"""Scoring profile helpers for role-family-aware matching and escalation."""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Any, Dict

DEFAULT_ROLE_FAMILY = "generalist"
ROLE_PROFILE_ENV = "MATCHING_ROLE_PROFILES_JSON"

_ROLE_FAMILY_KEYWORDS: Dict[str, tuple[str, ...]] = {
    "engineering": (
        "software engineer",
        "backend",
        "frontend",
        "full stack",
        "platform engineer",
        "site reliability",
        "devops",
        "sre",
        "mobile engineer",
    ),
    "data": (
        "data scientist",
        "data engineer",
        "analytics engineer",
        "analyst",
        "machine learning",
        "ml engineer",
        "bi engineer",
    ),
    "product": (
        "product manager",
        "product owner",
        "program manager",
        "technical program manager",
    ),
    "operations": (
        "operations manager",
        "support engineer",
        "it operations",
        "system administrator",
        "customer success",
    ),
    "go_to_market": (
        "sales",
        "account executive",
        "account manager",
        "marketing",
        "growth",
        "business development",
    ),
}

_BASE_PROFILE: Dict[str, float] = {
    "skills_mandatory": 45.0,
    "skills_preferred": 20.0,
    "experience": 25.0,
    "education": 5.0,
    "nice_to_have": 5.0,
    # Eligibility criteria (v1) weights; these drive the new mandatory-free scoring path.
    "capability_coverage": 30.0,
    "transferable_readiness": 20.0,
    "experience_alignment": 20.0,
    "impact_evidence": 15.0,
    "learnability_signal": 10.0,
    "collaboration_signal": 5.0,
    # Aggressive acceptance profile with conservative reject path.
    "accept_threshold": 50.0,
    "reject_threshold": 32.0,
    "min_evidence_confidence": 0.40,
    "min_reject_confidence": 0.75,
    "min_reject_mandatory_gaps": 3.0,
    # Kept for backward-compatible config parsing but disabled in mandatory-free routing.
    "hard_mandatory_min_ratio": 0.0,
    "hard_mandatory_penalty_max": 0.0,
    "hard_mandatory_accept_floor": 0.0,
    "near_accept_margin": 0.0,
    "near_accept_max_mandatory_gaps": 0.0,
    "near_accept_min_confidence": 0.40,
    "mandatory_ratio_gamma": 0.88,
    "preferred_ratio_gamma": 0.80,
    # Auto-review thresholds (role-family aware, deterministic, mandatory-free).
    "auto_review_apply_score_threshold": 0.42,
    "auto_review_borderline_score_threshold": 0.36,
    "auto_review_borderline_experience_alignment": 0.72,
    "auto_review_coverage_uplift_min_coverage": 0.95,
    "auto_review_coverage_uplift_max_requirements": 2.0,
    "auto_review_experience_uplift_score_threshold": 0.32,
    "auto_review_experience_uplift_experience_alignment": 0.72,
    "auto_review_experience_uplift_impact_evidence": 0.55,
    "auto_review_experience_uplift_capability_coverage": 0.18,
}

_ROLE_FAMILY_DEFAULTS: Dict[str, Dict[str, float]] = {
    "engineering": {
        "skills_mandatory": 48.0,
        "skills_preferred": 18.0,
        "experience": 26.0,
        "education": 4.0,
        "nice_to_have": 4.0,
        "capability_coverage": 32.0,
        "transferable_readiness": 18.0,
        "experience_alignment": 22.0,
        "impact_evidence": 14.0,
        "learnability_signal": 9.0,
        "collaboration_signal": 5.0,
        "accept_threshold": 50.0,
        "reject_threshold": 34.0,
        "hard_mandatory_min_ratio": 0.0,
        "hard_mandatory_accept_floor": 0.0,
        "near_accept_margin": 0.0,
        "near_accept_max_mandatory_gaps": 0.0,
        "near_accept_min_confidence": 0.40,
        "mandatory_ratio_gamma": 0.92,
        "preferred_ratio_gamma": 0.84,
    },
    "data": {
        "skills_mandatory": 44.0,
        "skills_preferred": 21.0,
        "experience": 27.0,
        "education": 4.0,
        "nice_to_have": 4.0,
        "capability_coverage": 30.0,
        "transferable_readiness": 20.0,
        "experience_alignment": 22.0,
        "impact_evidence": 14.0,
        "learnability_signal": 9.0,
        "collaboration_signal": 5.0,
        "accept_threshold": 50.0,
        "reject_threshold": 32.0,
        "hard_mandatory_min_ratio": 0.0,
        "hard_mandatory_accept_floor": 0.0,
        "near_accept_margin": 0.0,
        "near_accept_max_mandatory_gaps": 0.0,
        "near_accept_min_confidence": 0.40,
        "mandatory_ratio_gamma": 0.90,
        "preferred_ratio_gamma": 0.82,
    },
    "product": {
        "skills_mandatory": 40.0,
        "skills_preferred": 24.0,
        "experience": 28.0,
        "education": 4.0,
        "nice_to_have": 4.0,
        "capability_coverage": 28.0,
        "transferable_readiness": 21.0,
        "experience_alignment": 21.0,
        "impact_evidence": 15.0,
        "learnability_signal": 10.0,
        "collaboration_signal": 5.0,
        "accept_threshold": 48.0,
        "reject_threshold": 30.0,
        "hard_mandatory_min_ratio": 0.0,
        "near_accept_margin": 0.0,
        "near_accept_max_mandatory_gaps": 0.0,
        "near_accept_min_confidence": 0.40,
        "mandatory_ratio_gamma": 0.86,
        "preferred_ratio_gamma": 0.78,
    },
    "operations": {
        "skills_mandatory": 42.0,
        "skills_preferred": 22.0,
        "experience": 28.0,
        "education": 4.0,
        "nice_to_have": 4.0,
        "capability_coverage": 29.0,
        "transferable_readiness": 20.0,
        "experience_alignment": 21.0,
        "impact_evidence": 15.0,
        "learnability_signal": 10.0,
        "collaboration_signal": 5.0,
        "accept_threshold": 48.0,
        "reject_threshold": 30.0,
        "hard_mandatory_min_ratio": 0.0,
        "near_accept_margin": 0.0,
        "near_accept_max_mandatory_gaps": 0.0,
        "near_accept_min_confidence": 0.40,
        "mandatory_ratio_gamma": 0.88,
        "preferred_ratio_gamma": 0.80,
    },
    "go_to_market": {
        "skills_mandatory": 38.0,
        "skills_preferred": 26.0,
        "experience": 28.0,
        "education": 4.0,
        "nice_to_have": 4.0,
        "capability_coverage": 27.0,
        "transferable_readiness": 22.0,
        "experience_alignment": 20.0,
        "impact_evidence": 15.0,
        "learnability_signal": 11.0,
        "collaboration_signal": 5.0,
        "accept_threshold": 46.0,
        "reject_threshold": 30.0,
        "hard_mandatory_min_ratio": 0.0,
        "hard_mandatory_accept_floor": 0.0,
        "near_accept_margin": 0.0,
        "near_accept_max_mandatory_gaps": 0.0,
        "near_accept_min_confidence": 0.40,
        "mandatory_ratio_gamma": 0.84,
        "preferred_ratio_gamma": 0.76,
    },
}

_SAFE_ROLE_FAMILY = re.compile(r"[^a-z0-9_]+")
_ALLOWED_FLOAT_RANGES: Dict[str, tuple[float, float]] = {
    "skills_mandatory": (0.0, 100.0),
    "skills_preferred": (0.0, 100.0),
    "experience": (0.0, 100.0),
    "education": (0.0, 100.0),
    "nice_to_have": (0.0, 100.0),
    "capability_coverage": (0.0, 100.0),
    "transferable_readiness": (0.0, 100.0),
    "experience_alignment": (0.0, 100.0),
    "impact_evidence": (0.0, 100.0),
    "learnability_signal": (0.0, 100.0),
    "collaboration_signal": (0.0, 100.0),
    "accept_threshold": (0.0, 100.0),
    "reject_threshold": (0.0, 100.0),
    "min_evidence_confidence": (0.0, 1.0),
    "min_reject_confidence": (0.0, 1.0),
    "min_reject_mandatory_gaps": (0.0, 20.0),
    "hard_mandatory_min_ratio": (0.0, 1.0),
    "hard_mandatory_penalty_max": (0.0, 1.0),
    "hard_mandatory_accept_floor": (0.0, 1.0),
    "near_accept_margin": (0.0, 20.0),
    "near_accept_max_mandatory_gaps": (0.0, 20.0),
    "near_accept_min_confidence": (0.0, 1.0),
    "mandatory_ratio_gamma": (0.5, 1.0),
    "preferred_ratio_gamma": (0.5, 1.0),
    "auto_review_apply_score_threshold": (0.0, 1.0),
    "auto_review_borderline_score_threshold": (0.0, 1.0),
    "auto_review_borderline_experience_alignment": (0.0, 1.0),
    "auto_review_coverage_uplift_min_coverage": (0.0, 1.0),
    "auto_review_coverage_uplift_max_requirements": (1.0, 20.0),
    "auto_review_experience_uplift_score_threshold": (0.0, 1.0),
    "auto_review_experience_uplift_experience_alignment": (0.0, 1.0),
    "auto_review_experience_uplift_impact_evidence": (0.0, 1.0),
    "auto_review_experience_uplift_capability_coverage": (0.0, 1.0),
}


def _coerce_float(value: Any, default: float, *, minimum: float, maximum: float) -> float:
    if not isinstance(value, (int, float)):
        return default
    numeric = float(value)
    if numeric < minimum:
        return minimum
    if numeric > maximum:
        return maximum
    return numeric


def sanitize_role_family(raw_role_family: str | None) -> str:
    cleaned = _SAFE_ROLE_FAMILY.sub("_", str(raw_role_family or "").strip().lower()).strip("_")
    if not cleaned:
        return DEFAULT_ROLE_FAMILY
    return cleaned


@lru_cache(maxsize=1)
def _load_env_role_profiles() -> Dict[str, Dict[str, float]]:
    raw = os.getenv(ROLE_PROFILE_ENV, "").strip()
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(payload, dict):
        return {}
    resolved: Dict[str, Dict[str, float]] = {}
    for role_family_raw, profile_raw in payload.items():
        if not isinstance(profile_raw, dict):
            continue
        role_family = sanitize_role_family(str(role_family_raw))
        profile: Dict[str, float] = {}
        for key, bounds in _ALLOWED_FLOAT_RANGES.items():
            default_value = float(_BASE_PROFILE[key])
            profile[key] = _coerce_float(profile_raw.get(key), default_value, minimum=bounds[0], maximum=bounds[1])
        resolved[role_family] = profile
    return resolved


def infer_role_family(
    *,
    explicit_role_family: str | None = None,
    title: str = "",
    position: str = "",
    summary: str = "",
    mandatory: str = "",
    preferred: str = "",
) -> str:
    if explicit_role_family:
        return sanitize_role_family(explicit_role_family)
    corpus = " ".join([title, position, summary, mandatory, preferred]).strip().lower()
    if not corpus:
        return DEFAULT_ROLE_FAMILY
    for role_family, markers in _ROLE_FAMILY_KEYWORDS.items():
        if any(marker in corpus for marker in markers):
            return role_family
    return DEFAULT_ROLE_FAMILY


def resolve_role_profile(role_family: str | None) -> Dict[str, float]:
    normalized_family = sanitize_role_family(role_family)
    merged = dict(_BASE_PROFILE)
    merged.update(_ROLE_FAMILY_DEFAULTS.get(normalized_family, {}))
    merged.update(_load_env_role_profiles().get(normalized_family, {}))
    merged["role_family"] = normalized_family
    return merged


def resolve_matching_weights(role_family: str | None) -> Dict[str, float]:
    profile = resolve_role_profile(role_family)
    return {
        "skills_mandatory": float(profile["skills_mandatory"]),
        "skills_preferred": float(profile["skills_preferred"]),
        "experience": float(profile["experience"]),
        "education": float(profile["education"]),
        "nice_to_have": float(profile.get("nice_to_have") or 0.0),
    }


def resolve_eligibility_weights(role_family: str | None) -> Dict[str, float]:
    profile = resolve_role_profile(role_family)
    return {
        "capability_coverage": float(profile["capability_coverage"]),
        "transferable_readiness": float(profile["transferable_readiness"]),
        "experience_alignment": float(profile["experience_alignment"]),
        "impact_evidence": float(profile["impact_evidence"]),
        "learnability_signal": float(profile["learnability_signal"]),
        "collaboration_signal": float(profile["collaboration_signal"]),
    }


def resolve_auto_review_thresholds(role_family: str | None) -> Dict[str, float]:
    profile = resolve_role_profile(role_family)
    return {
        "apply_score_threshold": float(profile["auto_review_apply_score_threshold"]),
        "borderline_score_threshold": float(profile["auto_review_borderline_score_threshold"]),
        "borderline_experience_alignment": float(profile["auto_review_borderline_experience_alignment"]),
        "coverage_uplift_min_coverage": float(profile["auto_review_coverage_uplift_min_coverage"]),
        "coverage_uplift_max_requirements": float(profile["auto_review_coverage_uplift_max_requirements"]),
        "experience_uplift_score_threshold": float(profile["auto_review_experience_uplift_score_threshold"]),
        "experience_uplift_experience_alignment": float(profile["auto_review_experience_uplift_experience_alignment"]),
        "experience_uplift_impact_evidence": float(profile["auto_review_experience_uplift_impact_evidence"]),
        "experience_uplift_capability_coverage": float(profile["auto_review_experience_uplift_capability_coverage"]),
    }


__all__ = [
    "DEFAULT_ROLE_FAMILY",
    "ROLE_PROFILE_ENV",
    "infer_role_family",
    "resolve_auto_review_thresholds",
    "resolve_eligibility_weights",
    "resolve_matching_weights",
    "resolve_role_profile",
    "sanitize_role_family",
]
