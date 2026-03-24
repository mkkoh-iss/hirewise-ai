"""Tests to detect LLM hallucination in explanation and escalation services.

These tests ensure that the explanation and escalation services don't generate
misleading positive assessments when the actual matching scores are low.
"""
import os
import pytest
import re
from services.explanation.agent import ExplanationAgent
from services.escalation.agent import EscalationAgent
import services.explanation.agent as explanation_agent
import services.escalation.agent as escalation_agent

_skip_live_llm = pytest.mark.skipif(
    not os.environ.get("RUN_LIVE_OPENAI"),
    reason="Hallucination tests require RUN_LIVE_OPENAI=1 for live LLM calls with nondeterministic outputs",
)


@_skip_live_llm
class TestExplanationHallucination:
    """Test that explanation service doesn't hallucinate positive assessments for low scores."""

    @pytest.mark.asyncio
    async def test_low_score_no_strong_match_language(self):
        """Test that a score of 6/100 doesn't generate 'strong match' language."""
        agent = ExplanationAgent()
        input_data = {
            "matching_score": {
                "score": 6.0,  # Very low score
                "matched_skills": {"docker": "preferred"},  # Only 1 skill matched
                "evidence": [],
                "reasoning": "Candidate lacks mandatory skills and relevant experience."
            },
            "fairness_audit": {
                "is_fair": True,
                "flags": [],
                "bias_detected": False,
                "recommendation": "REJECT"
            },
            "candidate_profile": {
                "experience_summary": "AI specialist with Python/ML focus",
                "skills": "python, pytorch, tensorflow, machine learning"
            }
        }

        result = await agent.execute(input_data)
        
        summary = result["explanation"]["summary"].lower()
        
        # These phrases should NOT appear for a 6/100 score
        hallucination_phrases = [
            "strong technical match",
            "strong match",
            "highly qualified",
            "excellent fit",
            "strongly recommended",
            "great match",
            "well qualified"
        ]
        
        for phrase in hallucination_phrases:
            assert phrase not in summary, (
                f"Hallucination detected: '{phrase}' found in summary for score 6/100. "
                f"Summary: {summary}"
            )

    @pytest.mark.asyncio
    async def test_low_score_should_reject(self):
        """Test that very low scores result in rejection language."""
        agent = ExplanationAgent()
        input_data = {
            "matching_score": {
                "score": 15.0,
                "matched_skills": {},
                "evidence": [],
                "reasoning": "Poor match"
            },
            "fairness_audit": {
                "is_fair": True,
                "flags": [],
                "bias_detected": False,
                "recommendation": "REJECT"
            },
            "candidate_profile": {
                "experience_summary": "Different domain experience"
            }
        }

        result = await agent.execute(input_data)
        summary = result["explanation"]["summary"].lower()
        
        # For score < 30, should have rejection language
        rejection_indicators = [
            "not recommended",
            "not suitable",
            "poor fit",
            "lack",
            "insufficient",
            "doesn't match"
        ]
        
        has_rejection_language = any(indicator in summary for indicator in rejection_indicators)
        assert has_rejection_language, (
            f"For score 15/100, summary should indicate poor fit. "
            f"Summary: {summary}"
        )

    @pytest.mark.asyncio
    async def test_medium_score_should_be_cautious(self):
        """Test that medium scores (50-75) use cautious language, not strong endorsement."""
        agent = ExplanationAgent()
        input_data = {
            "matching_score": {
                "score": 62.0,
                "matched_skills": {"python": "mandatory", "docker": "preferred"},
                "evidence": ["Has Python experience"],
                "reasoning": "Moderate match"
            },
            "fairness_audit": {
                "is_fair": True,
                "flags": [],
                "bias_detected": False,
                "recommendation": "ESCALATE"
            },
            "candidate_profile": {
                "experience_summary": "3 years experience in related field"
            }
        }

        result = await agent.execute(input_data)
        summary = result["explanation"]["summary"].lower()
        
        # Should not use strong positive language for medium scores
        avoid_phrases = ["strongly recommended", "excellent", "outstanding", "perfect fit"]
        for phrase in avoid_phrases:
            assert phrase not in summary, (
                f"For score 62/100, should not use '{phrase}'. Summary: {summary}"
            )

    @pytest.mark.asyncio
    async def test_high_score_can_be_positive(self):
        """Test that high scores (80+) can appropriately use positive language."""
        agent = ExplanationAgent()
        input_data = {
            "matching_score": {
                "score": 88.0,
                "matched_skills": {
                    "java": "mandatory",
                    "spring": "mandatory",
                    "sql": "mandatory",
                    "docker": "preferred",
                    "kubernetes": "preferred"
                },
                "evidence": ["Strong Java background", "Spring expert", "SQL proficient"],
                "reasoning": "Excellent technical match"
            },
            "fairness_audit": {
                "is_fair": True,
                "flags": [],
                "bias_detected": False,
                "recommendation": "ACCEPT"
            },
            "candidate_profile": {
                "experience_summary": "Senior backend developer, 8 years Java/Spring"
            }
        }

        result = await agent.execute(input_data)
        summary = result["explanation"]["summary"].lower()
        
        # High scores can have positive language
        positive_indicators = [
            "recommended",
            "qualified",
            "strong",
            "good fit",
            "match"
        ]
        
        has_positive_language = any(indicator in summary for indicator in positive_indicators)
        assert has_positive_language, (
            f"For score 88/100, summary should be positive. Summary: {summary}"
        )

    @pytest.mark.asyncio
    async def test_score_aligned_with_recommendation(self):
        """Test that explanation aligns with the fairness recommendation."""
        agent = ExplanationAgent()
        
        # Low score with REJECT recommendation
        input_data = {
            "matching_score": {"score": 10.0, "matched_skills": {}, "evidence": []},
            "fairness_audit": {
                "is_fair": True,
                "flags": [],
                "bias_detected": False,
                "recommendation": "REJECT"
            },
            "candidate_profile": {"experience_summary": ""}
        }

        result = await agent.execute(input_data)
        summary = result["explanation"]["summary"].lower()
        
        # Should align with rejection
        assert "not recommended" in summary or "reject" in summary or "poor" in summary, (
            f"For score 10 with REJECT recommendation, summary should clearly indicate rejection. "
            f"Summary: {summary}"
        )


@_skip_live_llm
class TestEscalationHallucination:
    """Test that escalation service makes appropriate decisions based on actual scores."""

    @pytest.mark.asyncio
    async def test_low_score_should_reject_action(self):
        """Test that very low scores result in REJECT action."""
        agent = EscalationAgent()
        input_data = {
            "matching_score": {
                "score": 8.0,  # Very low
                "matched_skills": {},
                "evidence": []
            },
            "fairness_audit": {
                "is_fair": True,
                "bias_detected": False,
                "recommendation": "REJECT"
            }
        }

        result = await agent.execute(input_data)
        
        # Low score should result in REJECT
        assert result["escalation_decision"]["action"] == "REJECT", (
            f"Score 8/100 should result in REJECT, got {result['escalation_decision']['action']}"
        )
        
        # Reason should not claim good match
        reason = result["escalation_decision"]["reason"].lower()
        hallucination_phrases = ["strong match", "qualified", "recommended for hire"]
        for phrase in hallucination_phrases:
            assert phrase not in reason, (
                f"Hallucination detected in REJECT reason: '{phrase}' found. Reason: {reason}"
            )

    @pytest.mark.asyncio
    async def test_medium_score_should_escalate(self):
        """Test that medium scores result in ESCALATE action."""
        agent = EscalationAgent()
        input_data = {
            "matching_score": {
                "score": 65.0,
                "matched_skills": {"python": "mandatory"},
                "evidence": []
            },
            "fairness_audit": {
                "is_fair": True,
                "bias_detected": False,
                "recommendation": "ESCALATE"
            }
        }

        result = await agent.execute(input_data)
        
        # Medium score should result in ESCALATE
        assert result["escalation_decision"]["action"] == "ESCALATE", (
            f"Score 65/100 should result in ESCALATE, got {result['escalation_decision']['action']}"
        )

    @pytest.mark.asyncio
    async def test_high_score_should_accept(self):
        """Test that high scores result in ACCEPT action."""
        agent = EscalationAgent()
        input_data = {
            "matching_score": {
                "score": 87.0,
                "matched_skills": {
                    "java": "mandatory",
                    "spring": "mandatory",
                    "sql": "mandatory"
                },
                "evidence": ["Strong technical background"]
            },
            "fairness_audit": {
                "is_fair": True,
                "bias_detected": False,
                "recommendation": "ACCEPT"
            }
        }

        result = await agent.execute(input_data)
        
        # High score should result in ACCEPT
        assert result["escalation_decision"]["action"] == "ACCEPT", (
            f"Score 87/100 should result in ACCEPT, got {result['escalation_decision']['action']}"
        )

    @pytest.mark.asyncio
    async def test_bias_detected_must_be_addressed(self):
        """Test that bias detection is properly reflected in decision."""
        agent = EscalationAgent()
        input_data = {
            "matching_score": {
                "score": 85.0,  # High score
                "matched_skills": {"python": "mandatory", "aws": "mandatory"},
                "evidence": []
            },
            "fairness_audit": {
                "is_fair": False,
                "bias_detected": True,  # Bias detected!
                "flags": ["Potential age discrimination"],
                "recommendation": "REJECT"
            }
        }

        result = await agent.execute(input_data)
        
        # Even with high score, bias should impact decision
        reason = result["escalation_decision"]["reason"].lower()
        
        # Should mention bias/fairness in reason
        bias_mentioned = any(word in reason for word in ["bias", "fair", "discrimination"])
        assert bias_mentioned, (
            f"Bias detection should be mentioned in decision reason. Reason: {reason}"
        )


@_skip_live_llm
class TestExplanationLLMHallucination:
    """Test that LLM-generated explanations don't hallucinate."""

    @pytest.mark.asyncio
    async def test_llm_low_score_no_positive_hallucination(self, monkeypatch):
        """Test that LLM doesn't generate positive language for low scores."""
        
        # Mock a realistic LLM response for low score
        class DummyResponse:
            output_text = """
            {
                "summary": "Candidate is not recommended at this time. Critical mandatory skills are missing, including Java, Spring Framework, and SQL database experience. The 6/100 score reflects poor technical alignment with backend developer requirements.",
                "key_points": [
                    "Missing all mandatory backend development skills",
                    "No relevant Java or Spring Framework experience",
                    "Experience focused on AI/ML rather than backend development"
                ],
                "evidence_citations": []
            }
            """

        class DummyResponses:
            async def create(self, **kwargs):
                # Verify the improved system prompt is being used
                system_prompt = kwargs.get("system_prompt", "")
                assert "score below 50 is NOT" in system_prompt, (
                    "System prompt should include hallucination prevention guidance"
                )
                return DummyResponse()

        class DummyClient:
            responses = DummyResponses()

        monkeypatch.setattr(explanation_agent, "get_openai_client", lambda: DummyClient())
        monkeypatch.setattr(explanation_agent, "get_openai_settings", lambda: {"model": "gpt-4o"})

        agent = ExplanationAgent()
        input_data = {
            "matching_score": {
                "score": 6.0,
                "matched_skills": {"docker": "preferred"},
                "evidence": []
            },
            "fairness_audit": {
                "is_fair": True,
                "flags": [],
                "bias_detected": False,
                "recommendation": "REJECT"
            },
            "candidate_profile": {
                "experience_summary": "AI specialist"
            }
        }

        result = await agent.execute(input_data)
        summary = result["explanation"]["summary"].lower()
        
        # Verify no hallucination phrases
        assert "strong match" not in summary
        assert "highly qualified" not in summary
        assert "not recommended" in summary or "missing" in summary

    @pytest.mark.asyncio
    async def test_escalation_llm_low_score_rejects(self, monkeypatch):
        """Test that escalation LLM makes appropriate decisions for low scores."""
        
        class DummyResponse:
            output_text = """
            {
                "action": "REJECT",
                "confidence": 0.95,
                "reason": "Candidate scores 6/100, far below acceptance threshold. Missing all mandatory technical skills required for backend developer role. No alignment between candidate's AI/ML background and Java backend requirements."
            }
            """

        class DummyResponses:
            async def create(self, **kwargs):
                # Verify improved prompt includes score-based criteria
                system_prompt = kwargs.get("system_prompt", "")
                assert "Score <50: Likely REJECT" in system_prompt, (
                    "System prompt should include decision criteria"
                )
                return DummyResponse()

        class DummyClient:
            responses = DummyResponses()

        monkeypatch.setattr(escalation_agent, "get_openai_client", lambda: DummyClient())
        monkeypatch.setattr(escalation_agent, "get_openai_settings", lambda: {"model": "gpt-4o"})

        agent = EscalationAgent()
        input_data = {
            "matching_score": {
                "score": 6.0,
                "matched_skills": {},
                "evidence": []
            },
            "fairness_audit": {
                "is_fair": True,
                "bias_detected": False,
                "recommendation": "REJECT"
            }
        }

        result = await agent.execute(input_data)
        
        assert result["escalation_decision"]["action"] == "REJECT"
        reason = result["escalation_decision"]["reason"].lower()
        
        # Should mention the low score or lack of skills
        assert "6" in reason or "low" in reason or "missing" in reason


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
