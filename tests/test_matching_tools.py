"""Tests for optional dependency handling in matching tools."""
from __future__ import annotations

from services.matching import tools


def test_get_university_ranking_returns_minus_one_when_ddgs_missing(monkeypatch):
    monkeypatch.setattr(tools, "DDGS", None)
    monkeypatch.setattr(tools, "get_cached_ranking", lambda _name: None)
    assert tools.get_university_ranking("Example University") == -1


def test_get_university_ranking_handles_ddgs_runtime_failure(monkeypatch):
    class BrokenDDGS:
        def __enter__(self):
            raise RuntimeError("network unavailable")

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(tools, "DDGS", BrokenDDGS)
    monkeypatch.setattr(tools, "get_cached_ranking", lambda _name: None)
    assert tools.get_university_ranking("Example University") == -1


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
    assert result["source"] == "heuristic_fallback"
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


def test_final_score_applies_bounded_experience_recovery(monkeypatch):
    monkeypatch.setenv("MATCHING_EXPERIENCE_RECOVERY_MAX", "8.0")
    result = tools.final_score.invoke(
        {
            "mandatory": 20.0,
            "preferred": 5.0,
            "experience": 24.0,
            "education": 8.0,
        }
    )

    assert result["components"]["experience_recovery_bonus"] > 0.0
    assert result["total_score"] > 57.0
    assert result["total_score"] <= 100.0


def test_final_score_limits_recovery_for_severe_mandatory_gaps(monkeypatch):
    monkeypatch.setenv("MATCHING_EXPERIENCE_RECOVERY_MAX", "8.0")
    result = tools.final_score.invoke(
        {
            "mandatory": 4.0,
            "preferred": 2.0,
            "experience": 25.0,
            "education": 8.0,
        }
    )

    assert result["components"]["experience_recovery_bonus"] <= 1.5
