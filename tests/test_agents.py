"""Unit tests for HireWise-AI agents."""
import asyncio
import json
import sqlite3

import pytest

import services.explanation.agent as explanation_agent
import services.escalation.agent as escalation_agent
import services.localization.agent as localization_agent
from services.job_requirement.agent import JobRequirementAgent
from services.resume_analysis.agent import ResumeAnalysisAgent
from services.matching.agent import MatchingAgent
from services.fairness.agent import FairnessAgent
from services.explanation.agent import ExplanationAgent
from services.escalation.agent import EscalationAgent
from services.localization.agent import LocalizationAgent
from services.skill_normalization.agent import SkillNormalizationAgent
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

    assert "[REDACTED_PII]" in result["redacted_resume"]
    # The phone number should also be redacted to [REDACTED_PII]
    assert result["redacted_resume"].count("[REDACTED_PII]") == 2


@pytest.mark.asyncio
async def test_resume_analysis_semantic_extraction():
    """Test that the agent performs semantic extraction, not just keyword matching."""
    agent = ResumeAnalysisAgent()
    resume = Resume(
        candidate_id="test_semantic_001",
        content="Built scalable backend web APIs using Django and FastAPI. Processed large datasets utilizing Pandas and NumPy for machine learning pipelines.",
        skills=[],
        experience_years=3.0
    )
    
    result = await agent.execute({"resume": resume})
    
    assert "candidate_profile" in result
    profile = result["candidate_profile"]
    
    # Assert Semantic Meaning: 'python' should be inferred from Django/FastAPI/Pandas/NumPy
    skills = [s.lower() for s in profile["skills"]]
    assert "python" in skills, "Agent failed to semantically infer 'python' from the frameworks."
    
    # Assert Structured "Bento Box" Output
    assert "proficiency_levels" in profile
    assert "python" in profile["proficiency_levels"], "Agent failed to assign a proficiency level for the inferred skill."
    
    # Assert Chain of Thought (Glass Box requirement)
    # Note: In our new implementation, the reasoning is stored in audit_trail["reasoning"]
    assert "audit_trail" in result
    assert "reasoning" in result["audit_trail"]
    assert len(result["audit_trail"]["reasoning"]) > 20, "Agent failed to provide a sufficient Chain-of-Thought reasoning."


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
async def test_fairness_agent_no_false_positive_on_package():
    """FairnessAgent must NOT flag 'age' when it appears inside other words.

    Words such as 'package', 'stage', and 'percentage' contain the substring
    'age' but must not trigger a protected-attribute flag.  This verifies the
    word-boundary regex fix.
    """
    agent = FairnessAgent()
    input_data = {
        "matching_score": {
            "score": 78.0,
            "reasoning": (
                "The compensation package is competitive. "
                "At this stage of evaluation the percentage match looks strong."
            ),
            "evidence": ["Good salary package", "High stage completion percentage"],
            "matched_skills": {"python": "mandatory"},
        }
    }
    result = await agent.execute(input_data)
    audit = result["fairness_audit"]
    # 'package', 'stage', 'percentage' must NOT trigger an age-related flag
    age_flags = [f for f in audit.get("flags", []) if "age" in f.lower()]
    assert age_flags == [], (
        f"False-positive age flags triggered by non-age words: {age_flags}"
    )
    assert audit["audit_passed"] if "audit_passed" in result else not audit["bias_detected"]


@pytest.mark.asyncio
async def test_fairness_agent_detects_explicit_age():
    """FairnessAgent MUST flag an explicit reference to 'age' as a standalone word."""
    agent = FairnessAgent()
    input_data = {
        "matching_score": {
            "score": 60.0,
            "reasoning": "Candidate's age may be a concern for long-term commitment.",
            "evidence": [],
            "matched_skills": {},
        }
    }
    result = await agent.execute(input_data)
    audit = result["fairness_audit"]
    assert audit["bias_detected"], "Expected bias_detected=True for explicit 'age' reference"
    assert any("age" in f.lower() for f in audit.get("flags", [])), (
        "Expected a flag mentioning 'age'"
    )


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
    monkeypatch.setattr(explanation_agent, "get_openai_settings", lambda: {"model": "gpt-4o"})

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
    monkeypatch.setattr(explanation_agent, "get_openai_settings", lambda: {"model": "gpt-4o"})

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
    monkeypatch.setattr(escalation_agent, "get_openai_settings", lambda: {"model": "gpt-4o"})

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
    monkeypatch.setattr(escalation_agent, "get_openai_settings", lambda: {"model": "gpt-4o"})

    agent = EscalationAgent()
    input_data = {
        "matching_score": {"score": 90.0, "matched_skills": {}, "evidence": []},
        "fairness_audit": {"is_fair": True, "bias_detected": False, "recommendation": "ACCEPT"},
    }

    result = await agent.execute(input_data)
    assert result["escalation_decision"]["action"] == "ACCEPT"


@pytest.mark.asyncio
async def test_localization_agent_detects_english(monkeypatch):
    monkeypatch.setenv("LOCALIZATION_TRANSLATION_MODE", "disabled")
    agent = LocalizationAgent()
    resume = Resume(
        candidate_id="test_local_01",
        content="The engineer worked with the team on the system and the project.",
        skills=[],
        experience_years=4.0,
    )

    result = await agent.execute({"resume": resume})
    localization = result["localization_result"]

    assert localization["detected_language"] == "en"
    assert localization["translation_applied"] is False


@pytest.mark.asyncio
async def test_localization_agent_detects_spanish(monkeypatch):
    monkeypatch.setenv("LOCALIZATION_TRANSLATION_MODE", "disabled")
    agent = LocalizationAgent()
    resume = Resume(
        candidate_id="test_local_02",
        content="El ingeniero trabaja en el sistema y en la nube para la empresa.",
        skills=[],
        experience_years=6.0,
    )

    result = await agent.execute({"resume": resume})
    localization = result["localization_result"]

    assert localization["detected_language"] == "es"


@pytest.mark.asyncio
async def test_skill_normalization_agent():
    agent = SkillNormalizationAgent()
    input_data = {
        "candidate_profile": {
            "candidate_id": "test_003",
            "skills": ["JS", "JavaScript", "Node.js", "C Plus Plus", "Fortran"],
            "experience_summary": "Full stack engineer",
            "proficiency_levels": {"JS": "junior", "JavaScript": "senior"},
        },
        "structured_job_requirements": {
            "mandatory_skills": ["JavaScript", "ReactJS"],
            "preferred_skills": ["JS", "React"],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    }

    result = await agent.execute(input_data)
    normalized = result["skill_normalization"]

    candidate_skills = normalized["normalized_candidate_profile"]["skills"]
    assert "javascript" in candidate_skills
    assert "node.js" in candidate_skills
    assert "c++" in candidate_skills

    proficiency = normalized["normalized_candidate_profile"]["proficiency_levels"]
    assert proficiency["javascript"] == "senior"

    mandatory = normalized["normalized_job_requirements"]["mandatory_skills"]
    preferred = normalized["normalized_job_requirements"]["preferred_skills"]
    assert "javascript" in mandatory
    assert "react" in mandatory
    assert "javascript" not in preferred

    assert "fortran" in normalized["unknown_skills"]


@pytest.mark.asyncio
async def test_localization_agent_empty_text(monkeypatch):
    monkeypatch.setenv("LOCALIZATION_TRANSLATION_MODE", "disabled")
    agent = LocalizationAgent()
    resume = Resume(
        candidate_id="test_local_03",
        content="",
        skills=[],
        experience_years=0.0,
    )

    result = await agent.execute({"resume": resume})
    localization = result["localization_result"]

    assert localization["detected_language"] == "unknown"
    assert localization["normalized_text"] == ""
    assert localization["translation_applied"] is False


@pytest.mark.asyncio
async def test_localization_agent_translation_missing_key(monkeypatch):
    monkeypatch.setenv("LOCALIZATION_TRANSLATION_MODE", "openai")
    monkeypatch.setenv("LOCALIZATION_TARGET_LANGUAGE", "en")
    monkeypatch.setattr(localization_agent, "get_openai_client", lambda: None)

    agent = LocalizationAgent()
    resume = Resume(
        candidate_id="test_local_04",
        content="El ingeniero trabaja en el sistema y en la nube para la empresa.",
        skills=[],
        experience_years=3.0,
    )

    result = await agent.execute({"resume": resume})
    localization = result["localization_result"]

    assert localization["translation_applied"] is False
    assert "translation_missing_api_key" in localization["notes"]


@pytest.mark.asyncio
async def test_localization_agent_translation_skips_oversize(monkeypatch):
    monkeypatch.setenv("LOCALIZATION_TRANSLATION_MODE", "openai")
    monkeypatch.setenv("LOCALIZATION_TARGET_LANGUAGE", "en")
    monkeypatch.setenv("LOCALIZATION_MAX_CHARS", "10")

    agent = LocalizationAgent()
    resume = Resume(
        candidate_id="test_local_05",
        content="El ingeniero trabaja en el sistema y en la nube para la empresa.",
        skills=[],
        experience_years=3.0,
    )

    result = await agent.execute({"resume": resume})
    localization = result["localization_result"]

    assert localization["translation_applied"] is False
    assert "translation_skipped_too_long" in localization["notes"]


@pytest.mark.asyncio
async def test_skill_normalization_truncates_long_skill(monkeypatch):
    monkeypatch.setenv("SKILL_NORMALIZATION_MAX_CHARS", "10")
    agent = SkillNormalizationAgent()
    input_data = {
        "candidate_profile": {
            "candidate_id": "test_004",
            "skills": ["SuperLongSkillName"],
            "experience_summary": "",
            "proficiency_levels": {},
        },
        "structured_job_requirements": {
            "mandatory_skills": [],
            "preferred_skills": [],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    }

    result = await agent.execute(input_data)
    normalized = result["skill_normalization"]["normalized_candidate_profile"]["skills"]

    assert normalized
    assert len(normalized[0]) <= 10


@pytest.mark.asyncio
async def test_skill_normalization_handles_empty_lists():
    agent = SkillNormalizationAgent()
    input_data = {
        "candidate_profile": {
            "candidate_id": "test_005",
            "skills": [],
            "experience_summary": "",
            "proficiency_levels": {},
        },
        "structured_job_requirements": {
            "mandatory_skills": [],
            "preferred_skills": [],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    }

    result = await agent.execute(input_data)
    normalized = result["skill_normalization"]

    assert normalized["normalized_candidate_profile"]["skills"] == []
    assert normalized["normalized_job_requirements"]["mandatory_skills"] == []


@pytest.mark.asyncio
async def test_skill_normalization_loads_custom_taxonomy(tmp_path, monkeypatch):
    taxonomy_path = tmp_path / "taxonomy.json"
    taxonomy_path.write_text(json.dumps({"elixir": ["ex"]}), encoding="utf-8")
    monkeypatch.setenv("SKILL_TAXONOMY_PATH", str(taxonomy_path))

    agent = SkillNormalizationAgent()
    input_data = {
        "candidate_profile": {
            "candidate_id": "test_006",
            "skills": ["ex"],
            "experience_summary": "",
            "proficiency_levels": {},
        },
        "structured_job_requirements": {
            "mandatory_skills": [],
            "preferred_skills": [],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    }

    result = await agent.execute(input_data)
    normalized = result["skill_normalization"]["normalized_candidate_profile"]["skills"]

    assert "elixir" in normalized


@pytest.mark.asyncio
async def test_skill_normalization_loads_db_taxonomy(tmp_path, monkeypatch):
    db_path = tmp_path / "taxonomy.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE skill_taxonomy (canonical TEXT, aliases TEXT)")
    conn.execute("INSERT INTO skill_taxonomy (canonical, aliases) VALUES (?, ?)", ("elixir", '["ex"]'))
    conn.commit()
    conn.close()

    monkeypatch.setenv("SKILL_TAXONOMY_DB_PATH", str(db_path))
    monkeypatch.setenv("SKILL_TAXONOMY_PATH", str(tmp_path / "missing.json"))

    agent = SkillNormalizationAgent()
    input_data = {
        "candidate_profile": {
            "candidate_id": "test_007",
            "skills": ["ex"],
            "experience_summary": "",
            "proficiency_levels": {},
        },
        "structured_job_requirements": {
            "mandatory_skills": [],
            "preferred_skills": [],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    }

    result = await agent.execute(input_data)
    normalized = result["skill_normalization"]["normalized_candidate_profile"]["skills"]

    assert "elixir" in normalized


# ============================================================================
# Hallucination Detection Tests
# ============================================================================

@pytest.mark.asyncio
async def test_explanation_no_hallucination_low_score():
    """Test that explanation doesn't hallucinate positive assessment for low scores.
    
    Regression test for issue where explanation service generated 'strong technical match'
    for a candidate with 6/100 score (AI specialist vs Java backend developer).
    """
    agent = ExplanationAgent()
    input_data = {
        "matching_score": {
            "score": 6.0,  # Very low score - AI specialist vs Java backend role
            "matched_skills": {"docker": "preferred"},  # Only 1 minor skill matched
            "evidence": [],
            "reasoning": "Candidate lacks all mandatory backend skills"
        },
        "fairness_audit": {
            "is_fair": True,
            "flags": [],
            "bias_detected": False,
            "recommendation": "REJECT"
        },
        "candidate_profile": {
            "experience_summary": "AI/ML specialist with Python focus",
            "skills": "python, pytorch, tensorflow, transformers"
        }
    }

    result = await agent.execute(input_data)
    summary = result["explanation"]["summary"].lower()
    
    # These phrases should NEVER appear for a 6/100 score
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
            f"🚨 HALLUCINATION DETECTED: '{phrase}' found in explanation for 6/100 score.\n"
            f"This indicates the LLM is fabricating positive assessments.\n"
            f"Full summary: {summary}"
        )


@pytest.mark.asyncio
async def test_escalation_no_hallucination_low_score():
    """Test that escalation makes appropriate decision for very low scores."""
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
    
    # Very low score must result in REJECT
    assert result["escalation_decision"]["action"] == "REJECT", (
        f"Score 6/100 should result in REJECT, got {result['escalation_decision']['action']}"
    )


@pytest.mark.asyncio
async def test_explanation_llm_hallucination_prevention(monkeypatch):
    """Test that LLM explanation system prompt prevents hallucinations."""
    
    prompt_verified = False
    
    class DummyResponse:
        output_text = '{"summary": "Not recommended due to low score", "key_points": [], "evidence_citations": []}'

    class DummyResponses:
        async def create(self, **kwargs):
            nonlocal prompt_verified
            system_prompt = kwargs.get("system_prompt", "")
            
            # Verify improved prompt is being used
            assert "score below 50 is NOT" in system_prompt, (
                "System prompt should include explicit hallucination prevention guidance"
            )
            prompt_verified = True
            return DummyResponse()

    class DummyClient:
        responses = DummyResponses()

    monkeypatch.setattr(explanation_agent, "get_openai_client", lambda: DummyClient())
    monkeypatch.setattr(explanation_agent, "get_openai_settings", lambda: {"model": "gpt-4o"})

    agent = ExplanationAgent()
    input_data = {
        "matching_score": {"score": 6.0, "matched_skills": {}, "evidence": []},
        "fairness_audit": {"is_fair": True, "flags": [], "bias_detected": False, "recommendation": "REJECT"},
        "candidate_profile": {"experience_summary": ""}
    }

    await agent.execute(input_data)
    assert prompt_verified, "System prompt should have been verified"
