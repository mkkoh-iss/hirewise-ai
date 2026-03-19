"""Tests for role-family scoring profile helpers."""
from __future__ import annotations

import json

import pytest

from shared import scoring_profiles


@pytest.fixture(autouse=True)
def _reset_profile_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(scoring_profiles.ROLE_PROFILE_ENV, raising=False)
    scoring_profiles._load_env_role_profiles.cache_clear()
    yield
    scoring_profiles._load_env_role_profiles.cache_clear()


def test_sanitize_role_family_normalizes_symbols_and_empty_values():
    assert scoring_profiles.sanitize_role_family("  Data & Analytics  ") == "data_analytics"
    assert scoring_profiles.sanitize_role_family("") == scoring_profiles.DEFAULT_ROLE_FAMILY
    assert scoring_profiles.sanitize_role_family(None) == scoring_profiles.DEFAULT_ROLE_FAMILY


def test_infer_role_family_prefers_explicit_role_family():
    inferred = scoring_profiles.infer_role_family(
        explicit_role_family="Go-To-Market",
        title="Senior Backend Engineer",
        summary="Platform services",
    )
    assert inferred == "go_to_market"


def test_infer_role_family_from_keyword_corpus():
    inferred = scoring_profiles.infer_role_family(
        title="Senior Backend Engineer",
        summary="Build distributed APIs and developer platform systems",
        mandatory="python, aws",
    )
    assert inferred == "engineering"


def test_resolve_role_profile_applies_family_defaults():
    profile = scoring_profiles.resolve_role_profile("engineering")
    assert profile["role_family"] == "engineering"
    assert profile["skills_mandatory"] == 48.0
    assert profile["skills_preferred"] == 18.0
    assert profile["accept_threshold"] == 50.0
    assert profile["near_accept_margin"] == 0.0
    assert profile["mandatory_ratio_gamma"] == 0.92
    assert profile["auto_review_apply_score_threshold"] == 0.42
    assert profile["auto_review_coverage_uplift_max_requirements"] == 2.0


def test_resolve_role_profile_applies_env_override_and_bounds(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(
        scoring_profiles.ROLE_PROFILE_ENV,
        json.dumps(
            {
                "engineering": {
                    "skills_mandatory": 53.0,
                    "min_evidence_confidence": 1.5,
                    "hard_mandatory_min_ratio": -0.4,
                    "accept_threshold": 59.5,
                    "auto_review_apply_score_threshold": 1.2,
                }
            }
        ),
    )
    scoring_profiles._load_env_role_profiles.cache_clear()

    profile = scoring_profiles.resolve_role_profile("engineering")
    assert profile["skills_mandatory"] == 53.0
    assert profile["accept_threshold"] == 59.5
    # Bounded to the configured min/max range.
    assert profile["min_evidence_confidence"] == 1.0
    assert profile["hard_mandatory_min_ratio"] == 0.0
    assert profile["auto_review_apply_score_threshold"] == 1.0

    weights = scoring_profiles.resolve_matching_weights("engineering")
    assert weights["skills_mandatory"] == 53.0
    assert weights["experience"] == profile["experience"]


def test_resolve_auto_review_thresholds_uses_role_profile_defaults():
    thresholds = scoring_profiles.resolve_auto_review_thresholds("data")
    assert thresholds["apply_score_threshold"] == 0.42
    assert thresholds["borderline_score_threshold"] == 0.36
    assert thresholds["coverage_uplift_max_requirements"] == 2.0
