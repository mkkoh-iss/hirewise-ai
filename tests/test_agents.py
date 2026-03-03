"""Unit tests for HireWise-AI agents."""
import asyncio

import pytest

import services.explanation.agent as explanation_agent
import services.matching.nodes as matching_nodes
from services.job_requirement.agent import JobRequirementAgent
from services.resume_analysis.agent import ResumeAnalysisAgent
from services.matching.agent import MatchingAgent
from services.fairness.agent import FairnessAgent
from services.explanation.agent import ExplanationAgent
from services.escalation.agent import EscalationAgent
from shared.schemas import JobDescription, Resume


@pytest.fixture(autouse=True)
def _disable_real_openai_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep unit tests deterministic and offline."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_GPT52_REQUIRED", "false")


@pytest.mark.asyncio
async def test_job_requirement_agent():
    """Test job requirement interpretation agent."""
    agent = JobRequirementAgent()
    job_desc = JobDescription(
        title="Senior Python Developer",
        description="Must have: Python, AWS. Preferred: Kubernetes, Docker",
        mandatory_skills=[],
        preferred_skills=[]
    )
    
    result = await agent.execute({"job_description": job_desc})
    
    assert "structured_job_requirements" in result
    assert "python" in [s.lower() for s in result["structured_job_requirements"]["mandatory_skills"]]


@pytest.mark.asyncio
async def test_resume_analysis_agent():
    """Test resume analysis agent."""
    agent = ResumeAnalysisAgent()
    resume = Resume(
        candidate_id="test_001",
        content="I have 5 years of Python experience and AWS expertise. Strong in Docker and Kubernetes.",
        skills=[],
        experience_years=5.0
    )
    
    result = await agent.execute({"resume": resume})
    
    assert "candidate_profile" in result
    assert "python" in [s.lower() for s in result["candidate_profile"]["skills"]]


@pytest.mark.asyncio
async def test_resume_analysis_redacts_pii():
    agent = ResumeAnalysisAgent()
    resume = Resume(
        candidate_id="test_002",
        content="Email me at jane.doe@example.com or call +1 (415) 555-1234.",
        skills=[],
        experience_years=3.0,
    )

    result = await agent.execute({"resume": resume})

    assert "[REDACTED_EMAIL]" in result["redacted_resume"]
    assert "[REDACTED_PHONE]" in result["redacted_resume"]


@pytest.mark.asyncio
async def test_matching_agent():
    """Test candidate matching agent."""
    agent = MatchingAgent()
    input_data = {
        "candidate_profile": {
            "candidate_id": "test_001",
            "skills": ["python", "aws", "docker"],
            "experience_summary": "Senior developer with 8 years experience",
            "proficiency_levels": {"python": "expert", "aws": "senior"}
        },
        "structured_job_requirements": {
            "mandatory_skills": ["python", "aws"],
            "preferred_skills": ["docker", "kubernetes"],
            "nice_to_have": [],
            "experience_level": "senior"
        }
    }
    
    result = await agent.execute(input_data)
    
    assert "matching_score" in result
    assert result["matching_score"]["score"] >= 0


@pytest.mark.asyncio
async def test_scoring_policy_does_not_force_all_candidates_to_non_accept(monkeypatch):
    matching_agent = MatchingAgent()
    escalation_agent_instance = EscalationAgent()
    job_requirements = {
        "mandatory_skills": ["python", "aws", "postgresql"],
        "preferred_skills": ["docker", "redis"],
        "hard_mandatory_skills": ["python", "aws"],
        "position": "Backend Engineer",
        "summary": "Own backend APIs and cloud data services.",
        "seniority": "mid",
    }
    candidates = [
        {
            "candidate_id": "cand_high_fit",
            "skills": ["python", "aws", "postgresql", "docker", "redis"],
            "experience_years": 7.0,
            "experience_summary": "Built backend services on AWS and PostgreSQL with strong delivery outcomes.",
            "education_level": "bachelor",
            "school": "Northlake University",
        },
        {
            "candidate_id": "cand_partial_fit",
            "skills": ["python", "aws", "mysql"],
            "experience_years": 4.0,
            "experience_summary": "Developed APIs in Python and managed cloud workloads.",
            "education_level": "bachelor",
            "school": "",
        },
        {
            "candidate_id": "cand_low_fit",
            "skills": ["excel", "tableau"],
            "experience_years": 2.0,
            "experience_summary": "Analyst work with reporting dashboards.",
            "education_level": "",
            "school": "",
        },
    ]

    actions: list[str] = []
    for candidate_profile in candidates:
        matching_result = await matching_agent.execute(
            {
                "candidate_profile": candidate_profile,
                "structured_job_requirements": job_requirements,
                "messages": [],
            }
        )
        decision = await escalation_agent_instance.execute(
            {
                "matching_score": matching_result["matching_score"],
                "fairness_audit": {
                    "is_fair": True,
                    "flags": [],
                    "bias_detected": False,
                    "risk_level": "LOW",
                    "needs_review": False,
                },
            }
        )
        actions.append(decision["escalation_decision"]["action"])

    assert "ACCEPT" in actions


@pytest.mark.asyncio
async def test_fairness_agent():
    """Test fairness review agent."""
    agent = FairnessAgent()
    input_data = {
        "matching_score": {
            "score": 85.0,
            "reasoning": "Strong match on technical skills",
            "evidence": ["Python expert", "AWS senior level"],
            "matched_skills": {"python": "mandatory", "aws": "mandatory"}
        }
    }
    
    result = await agent.execute(input_data)
    
    assert "fairness_audit" in result
    assert "audit_passed" in result


@pytest.mark.asyncio
async def test_fairness_agent_avoids_age_false_positive_from_management_word():
    agent = FairnessAgent()
    input_data = {
        "matching_score": {
            "score": 88.0,
            "reasoning": "Strong management and leadership track record.",
            "evidence": ["Managed team delivery and improved reliability."],
            "matched_skills": {"python": "mandatory"},
        }
    }

    result = await agent.execute(input_data)
    flags = result["fairness_audit"]["flags"]
    assert not any("protected criterion: age" in str(flag).lower() for flag in flags)


@pytest.mark.asyncio
async def test_fairness_agent_flags_candidate_name_and_protected_feature_keys():
    agent = FairnessAgent()
    input_data = {
        "matching_score": {
            "score": 82.0,
            "reasoning": "Jordan should advance to onsite due to strong evidence.",
            "evidence": ["Good outcome forecast."],
            "score_components": {
                "gender_signal": {"score": 1.0},
                "skills_mandatory": {"score": 40.0},
            },
        },
        "candidate_profile": {
            "candidate_name": "Jordan",
        },
    }

    result = await agent.execute(input_data)
    audit = result["fairness_audit"]
    assert audit["is_fair"] is False
    assert audit["needs_review"] is True
    assert any("candidate name" in flag.lower() for flag in audit["flags"])
    assert any("feature audit flag" in flag.lower() for flag in audit["flags"])


@pytest.mark.asyncio
async def test_fairness_agent_gendered_pronoun_becomes_high_risk():
    agent = FairnessAgent()
    input_data = {
        "matching_score": {
            "score": 82.0,
            "reasoning": "She demonstrates strong ownership in backend delivery.",
            "evidence": ["Strong technical outcomes and reliable execution."],
        }
    }

    result = await agent.execute(input_data)
    audit = result["fairness_audit"]
    assert audit["is_fair"] is False
    assert audit["risk_level"] == "HIGH"
    assert audit["needs_review"] is True
    assert any("gendered pronouns" in flag.lower() for flag in audit["flags"])


@pytest.mark.asyncio
async def test_explanation_agent():
    """Test explanation agent."""
    agent = ExplanationAgent()
    input_data = {
        "matching_score": {
            "score": 85.0,
            "matched_skills": {"python": "mandatory", "aws": "mandatory"},
            "evidence": ["Python expert", "AWS senior level"]
        },
        "fairness_audit": {
            "is_fair": True,
            "flags": [],
            "bias_detected": False,
            "recommendation": "ACCEPT"
        },
        "candidate_profile": {
            "experience_summary": "Senior developer with 8 years experience"
        }
    }
    
    result = await agent.execute(input_data)
    
    assert "explanation" in result
    assert "summary" in result["explanation"]


@pytest.mark.asyncio
async def test_escalation_agent():
    """Test escalation agent."""
    agent = EscalationAgent()
    input_data = {
        "matching_score": {
            "score": 75.0,
            "matched_skills": {},
            "evidence": []
        },
        "fairness_audit": {
            "is_fair": True,
            "bias_detected": False,
            "recommendation": "ESCALATE"
        }
    }
    
    result = await agent.execute(input_data)
    
    assert "escalation_decision" in result
    assert result["escalation_decision"]["action"] in ["ACCEPT", "REJECT", "ESCALATE"]


@pytest.mark.asyncio
async def test_explanation_agent_llm(monkeypatch):
    class DummyResponse:
        output_text = (
            '{"summary": "LLM summary", "key_points": ["k1"], "evidence_citations": []}'
        )

    class DummyResponses:
        async def create(self, **kwargs):
            return DummyResponse()

    class DummyClient:
        responses = DummyResponses()

    monkeypatch.setattr(explanation_agent, "require_openai_client", lambda: DummyClient())
    monkeypatch.setattr(
        explanation_agent,
        "get_openai_settings",
        lambda: {"model": "gpt-5.2-2025-12-11", "reasoning_effort": "xhigh", "analysis_strict": False},
    )

    agent = ExplanationAgent()
    input_data = {
        "matching_score": {"score": 90.0, "matched_skills": {}, "evidence": []},
        "fairness_audit": {"is_fair": True, "flags": [], "bias_detected": False, "recommendation": "ACCEPT"},
        "candidate_profile": {"experience_summary": ""},
    }

    result = await agent.execute(input_data)
    assert result["explanation"]["summary"] == "LLM summary"


@pytest.mark.asyncio
async def test_explanation_agent_fallback(monkeypatch):
    def _raise_missing_client():
        raise RuntimeError("MODEL_UNAVAILABLE")

    monkeypatch.setattr(explanation_agent, "require_openai_client", _raise_missing_client)
    monkeypatch.setattr(
        explanation_agent,
        "get_openai_settings",
        lambda: {"model": "gpt-5.2-2025-12-11", "reasoning_effort": "xhigh", "analysis_strict": False},
    )

    agent = ExplanationAgent()
    input_data = {
        "matching_score": {"score": 88.0, "matched_skills": {"python": "mandatory"}, "evidence": []},
        "fairness_audit": {"is_fair": True, "flags": [], "bias_detected": False, "recommendation": "ACCEPT"},
        "candidate_profile": {"experience_summary": "5 years Python"},
    }

    result = await agent.execute(input_data)
    assert "python" in result["explanation"]["summary"].lower()


@pytest.mark.asyncio
async def test_escalation_agent_balanced_accept():
    agent = EscalationAgent()
    input_data = {
        "matching_score": {"score": 92.0, "matched_skills": {}, "evidence": [], "confidence": 0.9},
        "fairness_audit": {"is_fair": True, "bias_detected": False, "risk_level": "LOW", "needs_review": False},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert result["escalation_decision"]["reason_code"] == "ACCEPT_THRESHOLD_MET"
    assert result["escalation_decision"]["decision_path"][-1] == "accept"


@pytest.mark.asyncio
async def test_escalation_agent_low_confidence_routes_to_escalate():
    agent = EscalationAgent()
    input_data = {
        "matching_score": {"score": 90.0, "matched_skills": {}, "evidence": [], "confidence": 0.2},
        "fairness_audit": {"is_fair": True, "bias_detected": False, "risk_level": "LOW", "needs_review": False},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ESCALATE"
    assert result["escalation_decision"]["reason_code"] == "LOW_EVIDENCE_CONFIDENCE"


@pytest.mark.asyncio
async def test_escalation_agent_does_not_escalate_for_low_risk_soft_fairness_flags():
    agent = EscalationAgent()
    input_data = {
        "matching_score": {"score": 92.0, "matched_skills": {}, "evidence": [], "confidence": 0.9},
        "fairness_audit": {
            "is_fair": True,
            "bias_detected": False,
            "risk_level": "LOW",
            "needs_review": False,
            "flags": ["Counterfactual invariance risk: gendered pronouns appear in decision rationale"],
        },
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ACCEPT"


@pytest.mark.asyncio
async def test_escalation_agent_default_policy_disables_auto_reject(monkeypatch):
    monkeypatch.delenv("ESCALATION_ENABLE_AUTO_REJECT", raising=False)
    agent = EscalationAgent()
    input_data = {
        "matching_score": {
            "score": 20.0,
            "confidence": 0.95,
            "evidence_confidence": 0.95,
            "missing_skills": {"mandatory": ["python", "aws", "postgresql"], "preferred": []},
        },
        "fairness_audit": {"is_fair": True, "bias_detected": False, "risk_level": "LOW", "needs_review": False},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ESCALATE"
    assert result["escalation_decision"]["reason_code"] == "LOW_SCORE_CONSERVATIVE_ESCALATE"


@pytest.mark.asyncio
async def test_escalation_agent_can_auto_reject_when_opted_in(monkeypatch):
    monkeypatch.setenv("ESCALATION_ENABLE_AUTO_REJECT", "true")
    agent = EscalationAgent()
    input_data = {
        "matching_score": {
            "score": 20.0,
            "confidence": 0.95,
            "evidence_confidence": 0.95,
            "missing_skills": {"mandatory": ["python", "aws", "postgresql"], "preferred": []},
        },
        "fairness_audit": {"is_fair": True, "bias_detected": False, "risk_level": "LOW", "needs_review": False},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "REJECT"
    assert result["escalation_decision"]["reason_code"] == "REJECT_THRESHOLD_MET_HIGH_CONFIDENCE"


@pytest.mark.asyncio
async def test_escalation_agent_uses_role_family_thresholds():
    agent = EscalationAgent()
    input_data = {
        "matching_score": {
            "score": 60.0,
            "confidence": 0.80,
            "evidence_confidence": 0.80,
            "role_family": "go_to_market",
            "missing_skills": {"mandatory": [], "preferred": []},
        },
        "fairness_audit": {"is_fair": True, "bias_detected": False, "risk_level": "LOW", "needs_review": False},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert "go_to_market" in result["escalation_decision"]["reason"]
    assert "accept_threshold_gate" in result["escalation_decision"]["decision_path"]


@pytest.mark.asyncio
async def test_escalation_agent_ignores_hard_mandatory_ratio_as_blocker():
    agent = EscalationAgent()
    input_data = {
        "matching_score": {
            "score": 95.0,
            "confidence": 0.95,
            "evidence_confidence": 0.95,
            "role_family": "engineering",
            "score_components": {
                "skills_mandatory": {
                    "hard_coverage_ratio": 0.10,
                }
            },
            "missing_skills": {"mandatory": [], "preferred": []},
        },
        "fairness_audit": {"is_fair": True, "bias_detected": False, "risk_level": "LOW", "needs_review": False},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert "accept threshold" in result["escalation_decision"]["reason"].lower()


@pytest.mark.asyncio
async def test_escalation_agent_supports_threshold_overrides(monkeypatch):
    monkeypatch.setenv("ESCALATION_ACCEPT_THRESHOLD", "95")
    monkeypatch.setenv("ESCALATION_NEAR_ACCEPT_MARGIN", "0")
    agent = EscalationAgent()
    input_data = {
        "matching_score": {
            "score": 92.0,
            "confidence": 0.90,
            "evidence_confidence": 0.90,
            "role_family": "go_to_market",
            "missing_skills": {"mandatory": [], "preferred": []},
        },
        "fairness_audit": {"is_fair": True, "bias_detected": False, "risk_level": "LOW", "needs_review": False},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ESCALATE"
    assert result["escalation_decision"]["reason_code"] == "MANUAL_REVIEW_BAND"


@pytest.mark.asyncio
async def test_escalation_agent_can_accept_near_threshold_candidates():
    agent = EscalationAgent()
    input_data = {
        "matching_score": {
            "score": 50.5,
            "confidence": 0.72,
            "evidence_confidence": 0.72,
            "role_family": "go_to_market",
            "missing_skills": {"mandatory": ["crm"], "preferred": []},
        },
        "fairness_audit": {"is_fair": True, "bias_detected": False, "risk_level": "LOW", "needs_review": False},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert "accept threshold" in result["escalation_decision"]["reason"].lower()
