"""Skill taxonomy for synonym resolution and fuzzy matching.

Provides a canonical skill map and helper functions used by the matching
service and evaluation framework to normalise skill names before comparison.
"""
from __future__ import annotations

SKILL_SYNONYMS: dict[str, list[str]] = {
    "python": ["py", "python3", "python2"],
    "javascript": ["js", "ecmascript", "es6", "es2015"],
    "typescript": ["ts"],
    "machine learning": ["ml", "machine-learning"],
    "artificial intelligence": ["ai", "a.i."],
    "amazon web services": ["aws"],
    "google cloud platform": ["gcp", "google cloud"],
    "microsoft azure": ["azure"],
    "react": ["react.js", "reactjs"],
    "vue": ["vue.js", "vuejs"],
    "angular": ["angularjs"],
    "node": ["node.js", "nodejs"],
    "postgresql": ["postgres", "psql"],
    "mongodb": ["mongo"],
    "kubernetes": ["k8s"],
    "docker": ["containerization"],
    "ci/cd": ["continuous integration", "continuous deployment", "cicd"],
    "natural language processing": ["nlp"],
    "deep learning": ["dl"],
    "tensorflow": ["tf"],
    "scikit-learn": ["sklearn"],
    "apache spark": ["spark"],
    "rest api": ["restful", "rest apis", "restful api", "restful apis"],
}

# Build reverse map: alias -> canonical once at import time for O(1) lookup
_ALIAS_TO_CANONICAL: dict[str, str] = {}
for _canonical, _aliases in SKILL_SYNONYMS.items():
    for _alias in _aliases:
        _ALIAS_TO_CANONICAL[_alias.lower()] = _canonical


def normalize_skill(skill: str) -> str:
    """Normalise a skill string to its canonical form.

    Examples::

        normalize_skill("JS")          -> "javascript"
        normalize_skill("k8s")         -> "kubernetes"
        normalize_skill("sklearn")     -> "scikit-learn"
        normalize_skill("PostgreSQL")  -> "postgresql"
    """
    clean = skill.strip().lower()
    # Direct canonical match
    if clean in SKILL_SYNONYMS:
        return clean
    # Alias match
    if clean in _ALIAS_TO_CANONICAL:
        return _ALIAS_TO_CANONICAL[clean]
    return clean


def skills_match(candidate_skill: str, job_skill: str) -> bool:
    """Return True if two skills are semantically equivalent after normalisation.

    Examples::

        skills_match("JS", "JavaScript")   -> True
        skills_match("k8s", "Kubernetes")  -> True
        skills_match("Python", "Java")     -> False
    """
    return normalize_skill(candidate_skill) == normalize_skill(job_skill)
