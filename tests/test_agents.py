"""Unit tests for GPT-driven screening agents."""
from __future__ import annotations

import pytest

from services.escalation.agent import EscalationAgent
from services.explanation.agent import ExplanationAgent
from services.fairness.agent import FairnessAgent
from services.job_requirement.agent import JobRequirementAgent
from services.matching.agent import MatchingAgent
from services.resume_analysis.agent import ResumeAnalysisAgent
from shared.schemas import AgentReview, Explanation, JobDescription, Resume


@pytest.fixture(autouse=True)
def _disable_real_openai_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "false")


@pytest.mark.asyncio
async def test_job_requirement_agent_success_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = JobRequirementAgent()

    async def _fake_call_llm(_prompt: str):
        return {
            "mandatory_skills": ["Python"],
            "preferred_skills": ["FastAPI"],
            "nice_to_have": [],
            "experience_level": "mid",
            "position": "Backend Engineer",
            "summary": "Backend role.",
            "seniority": "mid",
            "ambiguous_terms": [],
            "cultural_fit": {},
            "prompt_version": "v1",
            "metadata": {},
            "review": {
                "summary": "Clear role.",
                "detailed_remarks": "Technical requirements are mostly explicit.",
                "strengths": ["Clear stack"],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": ["job_description"],
                "confidence": 0.9,
            },
        }

    monkeypatch.setattr(agent, "_call_llm", _fake_call_llm)
    result = await agent.execute({"job_description": JobDescription(title="Backend Engineer", description="Python FastAPI")})
    assert result["review"]["status"] == "ok"
    assert result["analysis_runtime"]["status"] == "ok"


@pytest.mark.asyncio
async def test_resume_analysis_agent_success_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ResumeAnalysisAgent()

    async def _fake_analyze(candidate_id: str, _content: str):
        return {
            "candidate_name": "",
            "skills": ["python", "aws"],
            "experience_summary": "Built cloud APIs.",
            "experience_years": 5,
            "education_level": "bachelor",
            "school": "",
            "proficiency_levels": {"python": "senior"},
            "review": {
                "summary": "Resume contains relevant backend evidence.",
                "detailed_remarks": "The candidate shows repeat Python and AWS delivery work.",
                "strengths": ["Relevant cloud stack"],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": [candidate_id],
                "confidence": 0.84,
            },
        }

    monkeypatch.setattr(agent, "_analyze_with_gpt", _fake_analyze)
    result = await agent.execute({"resume": Resume(candidate_id="cand-1", content="Python AWS", skills=[], experience_years=0.0)})
    assert result["candidate_profile"]["skills"] == ["aws", "python"]
    assert result["review"]["status"] == "ok"
    assert result["analysis_runtime"]["status"] == "ok"


@pytest.mark.asyncio
async def test_resume_analysis_redacts_pii() -> None:
    agent = ResumeAnalysisAgent()
    result = await agent.execute(
        {
            "resume": Resume(
                candidate_id="cand-2",
                content="Email jane.doe@example.com or call +1 (415) 555-1234.",
                skills=[],
                experience_years=0.0,
            )
        }
    )
    assert "[REDACTED_EMAIL]" in result["redacted_resume"]
    assert "[REDACTED_PHONE]" in result["redacted_resume"]


@pytest.mark.asyncio
async def test_matching_agent_returns_review_and_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = MatchingAgent()

    async def _fake_invoke(state):
        return {
            **state,
            "score": 79.0,
            "reasoning": "Strong backend fit.",
            "score_components": {
                "skills_mandatory": {"score": 45.0, "weight": 45.0},
                "skills_preferred": {"score": 14.0, "weight": 20.0},
                "experience": {"score": 15.0, "weight": 20.0},
                "education": {"score": 5.0, "weight": 15.0},
            },
            "eligibility_components": {},
            "criteria_version": "eligibility_v1",
            "missing_skills": {"mandatory": [], "preferred": ["kubernetes"]},
            "matched_skills": {"python": "primary", "docker": "additional"},
            "matched_evidence": ["python: primary"],
            "evidence": ["Strong backend fit."],
            "confidence": 0.8,
            "evidence_confidence": 0.8,
            "role_family": "engineering",
            "scoring_profile": "engineering",
            "review": {
                "persona_role": "Matching",
                "summary": "Strong merit match.",
                "detailed_remarks": "Mandatory skills are covered and evidence is concrete.",
                "strengths": ["Mandatory skills"],
                "weaknesses": ["One preferred gap"],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": ["job_requirement_review", "resume_analysis_review"],
                "confidence": 0.8,
                "status": "ok",
            },
            "analysis_runtime": {
                "model": "gpt-5.4-2026-03-05",
                "reasoning_effort": "xhigh",
                "provider": "openai",
                "latency_ms": 42,
                "status": "ok",
                "error_code": "",
            },
        }

    monkeypatch.setattr("services.matching.agent.graph.ainvoke", _fake_invoke)
    result = await agent.execute(
        {
            "candidate_profile": {"candidate_id": "cand-1", "skills": ["python", "docker"]},
            "structured_job_requirements": {"mandatory_skills": ["python"], "preferred_skills": ["docker", "kubernetes"]},
        }
    )
    assert result["matching_score"]["score"] == 79.0
    assert result["review"]["status"] == "ok"
    assert result["analysis_runtime"]["status"] == "ok"


@pytest.mark.asyncio
async def test_fairness_agent_penalty_and_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = FairnessAgent()

    async def _fake_analyze_with_gpt(**_kwargs):
        return {
            "is_fair": False,
            "flags": ["gendered_language"],
            "bias_detected": True,
            "recommendation": "ESCALATE",
            "fairness_risk": "HIGH",
            "fairness_penalty_points": 12,
            "needs_review": True,
            "review": {
                "summary": "Protected-trait risk found.",
                "detailed_remarks": "The evaluation contains fairness-sensitive language and must be reviewed.",
                "strengths": [],
                "weaknesses": ["Bias signal present"],
                "risks": ["Unsafe automation"],
                "ambiguities": [],
                "evidence_refs": ["matching_review"],
                "confidence": 0.9,
            },
        }

    monkeypatch.setattr(agent, "_analyze_with_gpt", _fake_analyze_with_gpt)
    result = await agent.execute({"matching_score": {"score": 82.0, "reasoning": "He should advance.", "evidence": ["Strong fit"]}})
    assert result["fairness_audit"]["fairness_risk"] == "HIGH"
    assert result["fairness_audit"]["fairness_penalty_points"] == 12
    assert result["fairness_audit"]["needs_review"] is True
    assert result["review"]["status"] == "ok"


@pytest.mark.asyncio
async def test_explanation_agent_success_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ExplanationAgent()

    async def _fake_generate(*_args, **_kwargs):
        return (
            Explanation(
                summary="Strong backend candidate.",
                detailed_explanation="The candidate covers the core stack and has relevant delivery evidence.",
                key_points=["Strong Python evidence"],
                evidence_citations=["matching_review"],
            ),
            AgentReview(
                persona_role="Explanation",
                summary="Explanation is complete.",
                detailed_remarks="Narrative stays close to the evidence.",
                strengths=["Readable summary"],
                weaknesses=[],
                risks=[],
                ambiguities=[],
                evidence_refs=["matching_review"],
                confidence=0.86,
                status="ok",
            ),
        )

    monkeypatch.setattr(agent, "_generate_with_llm", _fake_generate)
    result = await agent.execute({"matching_score": {}, "fairness_audit": {}, "candidate_profile": {}})
    assert result["explanation"]["summary"] == "Strong backend candidate."
    assert result["review"]["status"] == "ok"
    assert result["analysis_runtime"]["status"] == "ok"


@pytest.mark.asyncio
async def test_escalation_agent_applies_policy_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        return {
            "action": "ACCEPT",
            "confidence": 0.91,
            "reason": "Clear fit.",
            "reason_code": "READY",
            "decision_path": ["council_accept"],
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 83.0,
            "matching_score": {"score": 83.0},
            "fairness_audit": {"fairness_risk": "LOW", "needs_review": False},
            "explanation": {"summary": "Strong fit"},
            "sse_deliberation": {"council_recommendation": "ACCEPT", "council_confidence": 0.91},
        }
    )
    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert result["review"]["status"] == "ok"
    assert result["analysis_runtime"]["status"] == "ok"


@pytest.mark.asyncio
async def test_escalation_agent_forces_escalate_on_fairness_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        return {
            "action": "ACCEPT",
            "confidence": 0.95,
            "reason": "Would accept absent fairness concerns.",
            "reason_code": "READY",
            "decision_path": ["council_accept"],
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 90.0,
            "matching_score": {"score": 90.0},
            "fairness_audit": {"fairness_risk": "HIGH", "needs_review": True},
            "explanation": {"summary": "Strong fit"},
            "sse_deliberation": {"council_recommendation": "ACCEPT", "council_confidence": 0.95},
        }
    )
    assert result["escalation_decision"]["action"] == "ESCALATE"
