"""Quality-gate tests for deliberation depth enhancements.

Validates that the agent_prompts module, cross-domain challenge pairs, and
enriched schema fields meet structural and content expectations.
"""
from __future__ import annotations

import pytest

from services.sse.agent_prompts import (
    ASSESSMENT_PROMPTS,
    CHALLENGE_PAIRS,
    CHALLENGE_PROMPTS,
    get_assessment_prompt,
    get_challenge_prompt,
    get_consensus_prompt,
    get_rebuttal_prompt,
    get_score_revision_prompt,
)


# ---------------------------------------------------------------------------
# Agent prompts registry
# ---------------------------------------------------------------------------

_EXPECTED_AGENTS = [
    "job_requirement",
    "localization",
    "resume_analysis",
    "skill_normalization",
    "matching",
    "fairness",
    "explanation",
    "escalation",
]


class TestAssessmentPrompts:
    def test_all_agents_have_prompts(self):
        for agent in _EXPECTED_AGENTS:
            assert agent in ASSESSMENT_PROMPTS, f"Missing assessment prompt for {agent}"

    def test_prompts_are_nonempty_strings(self):
        for agent, prompt in ASSESSMENT_PROMPTS.items():
            assert isinstance(prompt, str) and len(prompt) > 100, (
                f"Prompt for {agent} is too short or not a string"
            )

    def test_prompts_mention_mandatory_dimensions(self):
        for agent, prompt in ASSESSMENT_PROMPTS.items():
            assert "EVIDENCE" in prompt.upper() or "evidence" in prompt.lower(), (
                f"Prompt for {agent} should mention evidence requirements"
            )

    def test_get_assessment_prompt_returns_specific_when_available(self):
        prompt = get_assessment_prompt("matching", "Matching Specialist")
        assert "Matching" in prompt or "matching" in prompt.lower()

    def test_get_assessment_prompt_returns_generic_for_unknown(self):
        prompt = get_assessment_prompt("unknown_agent", "Unknown Role")
        assert len(prompt) > 50


# ---------------------------------------------------------------------------
# Challenge pairs
# ---------------------------------------------------------------------------


class TestChallengePairs:
    def test_challenge_pairs_cover_all_agents(self):
        all_targets = set(CHALLENGE_PAIRS.keys())
        all_challengers = {ch for challengers in CHALLENGE_PAIRS.values() for ch in challengers}
        covered = all_targets | all_challengers
        for agent in _EXPECTED_AGENTS:
            assert agent in covered, f"Agent {agent} not involved in any challenge pair"

    def test_no_self_challenges(self):
        for target, challengers in CHALLENGE_PAIRS.items():
            assert target not in challengers, f"Agent {target} challenges itself"

    def test_cross_domain_has_more_pairs_than_circular(self):
        total_pairs = sum(len(challengers) for challengers in CHALLENGE_PAIRS.values())
        assert total_pairs > len(_EXPECTED_AGENTS), (
            f"Cross-domain should have more challenge pairs ({total_pairs}) "
            f"than circular ({len(_EXPECTED_AGENTS)})"
        )


# ---------------------------------------------------------------------------
# Challenge prompts
# ---------------------------------------------------------------------------


class TestChallengePrompts:
    def test_challenge_prompts_exist_for_pairs(self):
        for target, challengers in CHALLENGE_PAIRS.items():
            for ch in challengers:
                key = (ch, target)
                assert key in CHALLENGE_PROMPTS, (
                    f"Missing challenge prompt for pair {key}"
                )

    def test_get_challenge_prompt_returns_specific(self):
        first_pair = next(iter(CHALLENGE_PROMPTS))
        prompt = get_challenge_prompt(first_pair[0], first_pair[1])
        assert len(prompt) > 50


# ---------------------------------------------------------------------------
# Helper function prompts
# ---------------------------------------------------------------------------


class TestHelperPrompts:
    def test_rebuttal_prompt_nonempty(self):
        prompt = get_rebuttal_prompt()
        assert isinstance(prompt, str) and len(prompt) > 50

    def test_score_revision_prompt_nonempty(self):
        prompt = get_score_revision_prompt()
        assert isinstance(prompt, str) and len(prompt) > 50

    def test_consensus_prompt_nonempty(self):
        prompt = get_consensus_prompt()
        assert isinstance(prompt, str) and len(prompt) > 50

    def test_consensus_prompt_mentions_justification(self):
        prompt = get_consensus_prompt()
        assert "justification" in prompt.lower() or "justify" in prompt.lower()
