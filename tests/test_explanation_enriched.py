"""Unit tests for the enriched _generate_summary in ExplanationAgent.

Verifies that missing-skills sections and score breakdowns appear in the
output, and that score thresholds drive the correct action phrase.
"""
from __future__ import annotations

import pytest

from services.explanation.agent import ExplanationAgent


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def agent():
    return ExplanationAgent()


_MATCHED = {"Python": 1.0, "Docker": 0.9}

_MISSING = {
    "mandatory": "Kubernetes, Terraform",
    "preferred": "AWS Lambda",
}

_SCORE_COMPONENTS = {
    "skills": {"score": 55.0, "weight": 60},
    "experience": {"score": 20.0, "weight": 25},
    "education": {"score": 10.0, "weight": 15},
}


# ---------------------------------------------------------------------------
# Action-phrase threshold tests
# ---------------------------------------------------------------------------

class TestActionPhrases:
    """Score thresholds must produce correct action phrases."""

    def test_score_above_80_strongly_recommended(self, agent):
        summary = agent._generate_summary(85.0, _MATCHED, {})
        assert "strongly recommended for interview" in summary

    def test_score_exactly_80_strongly_recommended(self, agent):
        summary = agent._generate_summary(80.0, _MATCHED, {})
        assert "strongly recommended for interview" in summary

    def test_score_60_to_79_recommended_for_review(self, agent):
        summary = agent._generate_summary(70.0, _MATCHED, {})
        assert "recommended for human review" in summary

    def test_score_exactly_60_recommended_for_review(self, agent):
        summary = agent._generate_summary(60.0, _MATCHED, {})
        assert "recommended for human review" in summary

    def test_score_below_60_not_recommended(self, agent):
        summary = agent._generate_summary(45.0, _MATCHED, {})
        assert "not recommended at this time" in summary

    def test_score_zero_not_recommended(self, agent):
        summary = agent._generate_summary(0.0, {}, {})
        assert "not recommended at this time" in summary


# ---------------------------------------------------------------------------
# Score value in summary
# ---------------------------------------------------------------------------

class TestScoreValueInSummary:
    def test_score_value_appears_in_summary(self, agent):
        summary = agent._generate_summary(72.5, _MATCHED, {})
        assert "72.5" in summary

    def test_score_100_appears(self, agent):
        summary = agent._generate_summary(100.0, _MATCHED, {})
        assert "100.0" in summary


# ---------------------------------------------------------------------------
# Missing-skills section
# ---------------------------------------------------------------------------

class TestMissingSkillsInSummary:
    """When missing_skills is provided, mandatory/preferred sections appear."""

    def test_mandatory_missing_listed(self, agent):
        summary = agent._generate_summary(55.0, _MATCHED, {}, missing_skills=_MISSING)
        assert "Kubernetes" in summary
        assert "Terraform" in summary

    def test_preferred_missing_listed(self, agent):
        summary = agent._generate_summary(55.0, _MATCHED, {}, missing_skills=_MISSING)
        assert "AWS Lambda" in summary

    def test_missing_skills_absent_when_not_provided(self, agent):
        summary = agent._generate_summary(55.0, _MATCHED, {})
        assert "Missing mandatory" not in summary
        assert "Missing preferred" not in summary

    def test_only_mandatory_when_preferred_absent(self, agent):
        only_mandatory = {"mandatory": "GraphQL"}
        summary = agent._generate_summary(55.0, _MATCHED, {}, missing_skills=only_mandatory)
        assert "GraphQL" in summary
        assert "Missing preferred" not in summary

    def test_only_preferred_when_mandatory_absent(self, agent):
        only_preferred = {"preferred": "Redis"}
        summary = agent._generate_summary(55.0, _MATCHED, {}, missing_skills=only_preferred)
        assert "Redis" in summary
        assert "Missing mandatory" not in summary

    def test_empty_missing_skills_dict_graceful(self, agent):
        summary = agent._generate_summary(55.0, _MATCHED, {}, missing_skills={})
        assert isinstance(summary, str)
        assert len(summary) > 0


# ---------------------------------------------------------------------------
# Score-components breakdown
# ---------------------------------------------------------------------------

class TestScoreComponentsInSummary:
    """When score_components is provided, a breakdown should appear."""

    def test_breakdown_header_in_summary(self, agent):
        summary = agent._generate_summary(
            58.0, _MATCHED, {}, score_components=_SCORE_COMPONENTS
        )
        assert "Score breakdown" in summary

    def test_component_names_in_summary(self, agent):
        summary = agent._generate_summary(
            58.0, _MATCHED, {}, score_components=_SCORE_COMPONENTS
        )
        assert "skills" in summary
        assert "experience" in summary
        assert "education" in summary

    def test_component_scores_in_summary(self, agent):
        summary = agent._generate_summary(
            58.0, _MATCHED, {}, score_components=_SCORE_COMPONENTS
        )
        assert "55.0" in summary  # skills score
        assert "20.0" in summary  # experience score

    def test_no_breakdown_when_not_provided(self, agent):
        summary = agent._generate_summary(58.0, _MATCHED, {})
        assert "Score breakdown" not in summary

    def test_empty_score_components_dict_graceful(self, agent):
        summary = agent._generate_summary(58.0, _MATCHED, {}, score_components={})
        assert isinstance(summary, str)
        assert "Score breakdown" not in summary


# ---------------------------------------------------------------------------
# Combined missing_skills + score_components
# ---------------------------------------------------------------------------

class TestCombinedEnrichment:
    """All optional enrichment fields together should produce a coherent string."""

    def test_full_enriched_summary_contains_all_sections(self, agent):
        summary = agent._generate_summary(
            62.0,
            _MATCHED,
            {"experience_summary": "5 years in ML"},
            score_components=_SCORE_COMPONENTS,
            missing_skills=_MISSING,
        )
        # Action phrase
        assert "recommended for human review" in summary
        # Matched skills
        assert "Python" in summary
        # Missing skills
        assert "Kubernetes" in summary
        assert "AWS Lambda" in summary
        # Score breakdown
        assert "Score breakdown" in summary

    def test_returns_string(self, agent):
        summary = agent._generate_summary(
            75.0, _MATCHED, {}, score_components=_SCORE_COMPONENTS, missing_skills=_MISSING
        )
        assert isinstance(summary, str)
        assert len(summary) > 10
