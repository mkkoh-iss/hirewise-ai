"""Unit tests for HireWise-AI agents."""
import pytest
import asyncio

import services.explanation.agent as explanation_agent
import services.escalation.agent as escalation_agent
from services.job_requirement.agent import JobRequirementAgent
from services.resume_analysis.agent import ResumeAnalysisAgent
from services.matching.agent import MatchingAgent
from services.fairness.agent import FairnessAgent
from services.explanation.agent import ExplanationAgent
from services.escalation.agent import EscalationAgent
from shared.schemas import JobDescription, Resume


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

    monkeypatch.setattr(explanation_agent, "get_openai_client", lambda: DummyClient())
    monkeypatch.setattr(explanation_agent, "get_openai_settings", lambda: {"model": "gpt-5"})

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
    monkeypatch.setattr(explanation_agent, "get_openai_client", lambda: None)
    monkeypatch.setattr(explanation_agent, "get_openai_settings", lambda: {"model": "gpt-5"})

    agent = ExplanationAgent()
    input_data = {
        "matching_score": {"score": 88.0, "matched_skills": {"python": "mandatory"}, "evidence": []},
        "fairness_audit": {"is_fair": True, "flags": [], "bias_detected": False, "recommendation": "ACCEPT"},
        "candidate_profile": {"experience_summary": "5 years Python"},
    }

    result = await agent.execute(input_data)
    assert "python" in result["explanation"]["summary"].lower()


@pytest.mark.asyncio
async def test_escalation_agent_llm(monkeypatch):
    class DummyResponse:
        output_text = '{"action": "ACCEPT", "confidence": 0.9, "reason": "LLM"}'

    class DummyResponses:
        async def create(self, **kwargs):
            return DummyResponse()

    class DummyClient:
        responses = DummyResponses()

    monkeypatch.setattr(escalation_agent, "get_openai_client", lambda: DummyClient())
    monkeypatch.setattr(escalation_agent, "get_openai_settings", lambda: {"model": "gpt-5"})

    agent = EscalationAgent()
    input_data = {
        "matching_score": {"score": 92.0, "matched_skills": {}, "evidence": []},
        "fairness_audit": {"is_fair": True, "bias_detected": False, "recommendation": "ACCEPT"},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ACCEPT"


@pytest.mark.asyncio
async def test_escalation_agent_fallback(monkeypatch):
    monkeypatch.setattr(escalation_agent, "get_openai_client", lambda: None)
    monkeypatch.setattr(escalation_agent, "get_openai_settings", lambda: {"model": "gpt-5"})

    agent = EscalationAgent()
    input_data = {
        "matching_score": {"score": 90.0, "matched_skills": {}, "evidence": []},
        "fairness_audit": {"is_fair": True, "bias_detected": False, "recommendation": "ACCEPT"},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ACCEPT"
