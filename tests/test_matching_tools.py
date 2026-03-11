"""Tests for optional dependency handling in matching tools."""
from __future__ import annotations

from services.matching import tools
from shared.skill_matching import match_skills, normalize_skill, transferable_group, transferable_pair_group


def test_experience_score_uses_deterministic_fallback_without_llm(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result = tools.experience_score.invoke(
        {
            "candidate_years": 8,
            "exp_summary": "Led backend platform work, shipped reliability improvements, and mentored engineers.",
            "job_seniority": "senior",
            "job_summary": "Own backend services and reliability outcomes.",
            "job_position": "Senior Backend Engineer",
        }
    )
    assert result["source"] == "deterministic"
    assert result["score"] > 0.0


def test_skill_score_does_not_penalize_missing_extracted_requirements():
    result = tools.skill_score.invoke({"candidate": "python,fastapi", "job_skills": "", "mandatory": True})
    assert result["available"] is False
    assert result["score"] == float(tools.BASE_WEIGHTS["skills_mandatory"])


def test_skill_score_applies_alias_and_transferable_credit(monkeypatch):
    monkeypatch.setenv("MATCHING_TRANSFERABLE_CREDIT", "0.55")
    result = tools.skill_score.invoke(
        {
            "candidate": "amazon web services,mysql",
            "job_skills": "aws,postgresql",
            "mandatory": True,
        }
    )

    assert result["available"] is True
    assert result["exact_matches"] == 1
    assert result["transferable_matches"] == 1
    assert result["matched"] == 2
    assert result["score"] > 30.0


def test_skill_score_applies_proficiency_multiplier_to_exact_matches():
    result = tools.skill_score.invoke(
        {
            "candidate": "python,fastapi",
            "job_skills": "python,fastapi",
            "mandatory": True,
            "proficiency_map": {"python": "beginner", "fastapi": "expert"},
        }
    )

    assert result["exact_matches"] == 2
    assert result["transferable_matches"] == 0
    assert result["match_points"] == 1.55
    assert result["score"] < float(tools.BASE_WEIGHTS["skills_mandatory"])


def test_nice_to_have_score_applies_proficiency_multiplier(monkeypatch):
    monkeypatch.setattr(
        tools,
        "get_preferences",
        lambda role_family=None: {
            "skills_mandatory": 45.0,
            "skills_preferred": 20.0,
            "experience": 25.0,
            "education": 5.0,
            "nice_to_have": 5.0,
        },
    )

    advanced = tools.nice_to_have_score.invoke(
        {
            "candidate": "figma",
            "job_skills": "figma",
            "proficiency_map": {"figma": "advanced"},
        }
    )
    learning = tools.nice_to_have_score.invoke(
        {
            "candidate": "figma",
            "job_skills": "figma",
            "proficiency_map": {"figma": "learning"},
        }
    )

    assert advanced["score"] == 4.75
    assert learning["score"] == 2.25
    assert advanced["score"] > learning["score"]


def test_frameworks_normalize_to_frameworks_not_base_languages() -> None:
    assert normalize_skill("rails") == "rails"
    assert normalize_skill("ruby on rails") == "rails"
    assert normalize_skill("laravel") == "laravel"
    assert normalize_skill("phoenix") == "phoenix"
    assert normalize_skill("rails") != "ruby"
    assert normalize_skill("laravel") != "php"
    assert normalize_skill("phoenix") != "elixir"


def test_backend_frameworks_keep_transferable_credit_after_framework_split() -> None:
    assert transferable_group("rails") == "backend_frameworks"
    assert transferable_pair_group("rails", "django") == "backend_frameworks"


def test_pubsub_uses_canonical_transferable_group_name() -> None:
    assert transferable_group("pub/sub") == "streaming_queue"
    assert transferable_pair_group("pub/sub", "kafka") == "streaming_queue"

    result = match_skills(
        requirements=["pub/sub"],
        candidate_skills=["kafka"],
    )

    assert result["exact_matches"] == []
    assert len(result["transferable_matches"]) == 1
    assert result["transferable_matches"][0]["group"] == "streaming_queue"


def test_skill_score_boosts_partial_overlap_with_bounded_concave_transform(monkeypatch):
    monkeypatch.setattr(
        tools,
        "resolve_role_profile",
        lambda _role_family: {
            "hard_mandatory_min_ratio": 0.0,
            "hard_mandatory_penalty_max": 0.0,
            "mandatory_ratio_gamma": 0.5,
            "preferred_ratio_gamma": 0.5,
        },
    )
    monkeypatch.setattr(
        tools,
        "get_preferences",
        lambda role_family=None: {
            "skills_mandatory": 40.0,
            "skills_preferred": 20.0,
            "experience": 25.0,
            "education": 10.0,
        },
    )

    result = tools.skill_score.invoke(
        {
            "candidate": "python",
            "job_skills": "python,aws,terraform,kubernetes",
            "mandatory": True,
            "role_family": "engineering",
        }
    )

    assert result["raw_coverage_ratio"] == 0.25
    assert result["coverage_ratio"] > result["raw_coverage_ratio"]
    assert result["score"] > 10.0  # Linear ratio would be 10.0 with 40-point weight.


def test_final_score_returns_eligibility_components_and_version():
    result = tools.final_score.invoke(
        {
            "mandatory": 20.0,
            "preferred": 5.0,
            "experience": 24.0,
            "education": 8.0,
            "mandatory_match_points": 2.2,
            "preferred_match_points": 0.8,
            "mandatory_total": 3,
            "preferred_total": 2,
            "mandatory_transferable_matches": 1,
            "preferred_transferable_matches": 1,
            "mandatory_exact_matches": 2,
            "preferred_exact_matches": 0,
        }
    )

    assert result["criteria_version"] == tools.ELIGIBILITY_CRITERIA_VERSION
    eligibility = result["eligibility_components"]
    assert set(eligibility.keys()) == {
        "capability_coverage",
        "transferable_readiness",
        "experience_alignment",
        "impact_evidence",
        "learnability_signal",
        "collaboration_signal",
    }
    assert result["components"]["experience_recovery_bonus"] == 0.0
    assert result["total_score"] <= 100.0


def test_final_score_uses_fallback_ratios_when_requirements_unavailable():
    result = tools.final_score.invoke(
        {
            "mandatory": 4.0,
            "preferred": 2.0,
            "experience": 25.0,
            "education": 8.0,
        }
    )

    assert result["components"]["requirement_total"] == 0
    assert result["eligibility_components"]["capability_coverage"]["ratio"] > 0.0


def test_get_preferences_uses_role_family_defaults_when_redis_unavailable(monkeypatch):
    def _boom():
        raise RuntimeError("redis unavailable")

    monkeypatch.setattr(tools, "get_redis_client", _boom)
    prefs = tools.get_preferences(role_family="go_to_market")
    assert prefs["skills_mandatory"] == 38.0
    assert prefs["skills_preferred"] == 26.0


def test_skill_score_reports_hard_coverage_without_applying_penalty():
    result = tools.skill_score.invoke(
        {
            "candidate": "python",
            "job_skills": "python,aws",
            "hard_job_skills": "python,aws,terraform",
            "mandatory": True,
            "role_family": "engineering",
        }
    )

    assert result["mandatory"] is True
    assert result["role_family"] == "engineering"
    assert result["hard_required_total"] == 0
    assert result["hard_coverage_ratio"] == 1.0
    assert result["hard_floor_applied"] is False
    assert result["hard_penalty"] == 0.0


def test_final_score_keeps_hard_penalty_fields_for_compatibility(monkeypatch):
    monkeypatch.setattr(
        tools,
        "get_preferences",
        lambda role_family=None: {
            "skills_mandatory": 40.0,
            "skills_preferred": 20.0,
            "experience": 25.0,
            "education": 10.0,
        },
    )

    result = tools.final_score.invoke(
        {
            "mandatory": 32.0,
            "preferred": 18.0,
            "experience": 20.0,
            "education": 8.0,
            "role_family": "engineering",
            "mandatory_hard_ratio": 0.0,
        }
    )

    assert result["role_family"] == "engineering"
    assert result["components"]["mandatory_hard_ratio"] == 0.0
    assert result["components"]["hard_floor_penalty"] == 0.0
    assert result["components"]["hard_floor_penalty_total"] == 0.0


def test_final_score_preserves_prior_hard_penalty_for_audit(monkeypatch):
    monkeypatch.setattr(
        tools,
        "get_preferences",
        lambda role_family=None: {
            "skills_mandatory": 40.0,
            "skills_preferred": 20.0,
            "experience": 25.0,
            "education": 10.0,
        },
    )

    result = tools.final_score.invoke(
        {
            "mandatory": 32.0,
            "preferred": 18.0,
            "experience": 20.0,
            "education": 8.0,
            "mandatory_hard_ratio": 0.0,
            "mandatory_hard_penalty": 8.0,
        }
    )

    assert result["components"]["prior_hard_penalty"] == 8.0
    assert result["components"]["hard_floor_penalty_total"] == 0.0
    assert result["components"]["hard_floor_penalty"] == 0.0
    assert result["total_score"] <= 100.0
