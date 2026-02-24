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
    "education": 10.0,
    "accept_threshold": 57.0,
    "reject_threshold": 28.0,
    "min_evidence_confidence": 0.30,
    "min_reject_confidence": 0.88,
    "min_reject_mandatory_gaps": 3.0,
    "hard_mandatory_min_ratio": 0.35,
    "hard_mandatory_penalty_max": 0.12,
    "hard_mandatory_accept_floor": 0.15,
    "near_accept_margin": 8.0,
    "near_accept_max_mandatory_gaps": 2.0,
    "near_accept_min_confidence": 0.48,
    "mandatory_ratio_gamma": 0.88,
    "preferred_ratio_gamma": 0.80,
}

_ROLE_FAMILY_DEFAULTS: Dict[str, Dict[str, float]] = {
    "engineering": {
        "skills_mandatory": 48.0,
        "skills_preferred": 18.0,
        "experience": 26.0,
        "education": 8.0,
        "accept_threshold": 57.0,
        "hard_mandatory_min_ratio": 0.40,
        "hard_mandatory_accept_floor": 0.24,
        "near_accept_margin": 5.0,
        "near_accept_max_mandatory_gaps": 1.0,
        "near_accept_min_confidence": 0.55,
        "mandatory_ratio_gamma": 0.92,
        "preferred_ratio_gamma": 0.84,
    },
    "data": {
        "skills_mandatory": 44.0,
        "skills_preferred": 21.0,
        "experience": 27.0,
        "education": 8.0,
        "accept_threshold": 56.0,
        "hard_mandatory_min_ratio": 0.35,
        "hard_mandatory_accept_floor": 0.20,
        "near_accept_margin": 6.0,
        "near_accept_max_mandatory_gaps": 2.0,
        "near_accept_min_confidence": 0.52,
        "mandatory_ratio_gamma": 0.90,
        "preferred_ratio_gamma": 0.82,
    },
    "product": {
        "skills_mandatory": 40.0,
        "skills_preferred": 24.0,
        "experience": 28.0,
        "education": 8.0,
        "accept_threshold": 55.0,
        "hard_mandatory_min_ratio": 0.30,
        "near_accept_margin": 7.0,
        "near_accept_max_mandatory_gaps": 2.0,
        "near_accept_min_confidence": 0.50,
        "mandatory_ratio_gamma": 0.86,
        "preferred_ratio_gamma": 0.78,
    },
    "operations": {
        "skills_mandatory": 42.0,
        "skills_preferred": 22.0,
        "experience": 28.0,
        "education": 8.0,
        "accept_threshold": 54.0,
        "hard_mandatory_min_ratio": 0.30,
        "near_accept_margin": 7.0,
        "near_accept_max_mandatory_gaps": 2.0,
        "near_accept_min_confidence": 0.50,
        "mandatory_ratio_gamma": 0.88,
        "preferred_ratio_gamma": 0.80,
    },
    "go_to_market": {
        "skills_mandatory": 38.0,
        "skills_preferred": 26.0,
        "experience": 28.0,
        "education": 8.0,
        "accept_threshold": 52.0,
        "hard_mandatory_min_ratio": 0.25,
        "hard_mandatory_accept_floor": 0.12,
        "near_accept_margin": 9.0,
        "near_accept_max_mandatory_gaps": 2.0,
        "near_accept_min_confidence": 0.46,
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
    }


__all__ = [
    "DEFAULT_ROLE_FAMILY",
    "ROLE_PROFILE_ENV",
    "infer_role_family",
    "resolve_matching_weights",
    "resolve_role_profile",
    "sanitize_role_family",
]
