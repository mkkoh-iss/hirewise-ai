"""Unit tests for GPT-driven screening agents."""
from __future__ import annotations

import json
import types

import pytest

import services.explanation.agent as explanation_agent_module
import services.matching.nodes as matching_nodes
from services.escalation.agent import EscalationAgent
from services.explanation.agent import ExplanationAgent
from services.fairness.agent import FairnessAgent
from services.job_requirement.agent import JobRequirementAgent
from services.matching.agent import MatchingAgent
from services.matching.graph import graph as matching_graph
from services.resume_analysis.agent import ResumeAnalysisAgent
from shared import openai_client
from shared.schemas import AgentReview, AnalysisRuntime, Explanation, JobDescription, Resume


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
            "cultural_fit_scores": {
                "teamwork": 0.5,
                "ownership": 1.0,
                "communication": 0.0,
            },
            "prompt_version": "v1",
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
    assert result["review"]["persona_version"] == "job_requirement_v1"
    assert result["analysis_runtime"]["status"] == "ok"
    assert result["analysis_runtime"]["reasoning_effort"] == "none"
    assert result["analysis_runtime"]["model_version"] == result["analysis_runtime"]["model"]
    assert result["analysis_runtime"]["started_at"]
    assert result["analysis_runtime"]["completed_at"]
    assert result["analysis_runtime"]["output_source"] == "openai"
    assert result["analysis_runtime"]["fallback_used"] is False
    assert result["analysis_runtime"]["provider_status"] == "ok"
    assert result["structured_job_requirements"]["cultural_fit"] == {
        "teamwork": 0.5,
        "ownership": 1.0,
        "communication": 0.0,
    }


@pytest.mark.asyncio
async def test_job_requirement_agent_degrades_on_model_runtime_misconfig(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = JobRequirementAgent()

    async def _fake_call_llm(_prompt: str):
        raise openai_client.OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "Model response was incomplete because max_output_tokens was exhausted",
        )

    monkeypatch.setattr(agent, "_call_llm", _fake_call_llm)
    result = await agent.execute(
        {"job_description": JobDescription(title="Backend Engineer", description="Python FastAPI SQL")}
    )
    assert result["review"]["status"] == "degraded"
    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["analysis_runtime"]["error_code"] == "MODEL_RUNTIME_MISCONFIG"
    assert "max_output_tokens" in result["analysis_runtime"]["error_detail"]
    assert result["analysis_runtime"]["response_status"] == "incomplete"
    assert result["analysis_runtime"]["incomplete_reason"] == "max_output_tokens"


@pytest.mark.asyncio
async def test_job_requirement_agent_preserves_provider_invalid_schema_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = JobRequirementAgent()

    async def _fake_call_llm(_prompt: str):
        raise openai_client.OpenAIError(
            "Error code: 400 - {'error': {'message': 'invalid_json_schema', 'param': 'text.format.schema'}}"
        )

    monkeypatch.setattr(agent, "_call_llm", _fake_call_llm)
    result = await agent.execute(
        {"job_description": JobDescription(title="Backend Engineer", description="Python FastAPI SQL")}
    )

    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["analysis_runtime"]["error_code"] == "MODEL_SCHEMA_INVALID"
    assert "invalid_json_schema" in result["analysis_runtime"]["error_detail"]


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
            "proficiency_signals": [
                {"skill": "python", "level": "senior"},
                {"skill": "aws", "level": "intermediate"},
            ],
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
    assert result["candidate_profile"]["proficiency_levels"] == {
        "python": "senior",
        "aws": "intermediate",
    }
    assert result["review"]["status"] == "ok"
    assert result["review"]["persona_version"] == "resume_analysis_v1"
    assert result["analysis_runtime"]["status"] == "ok"
    assert result["analysis_runtime"]["reasoning_effort"] == "none"
    assert result["analysis_runtime"]["started_at"]
    assert result["analysis_runtime"]["completed_at"]


@pytest.mark.asyncio
async def test_resume_analysis_agent_degrades_on_model_runtime_misconfig(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = ResumeAnalysisAgent()

    async def _fake_analyze(_candidate_id: str, _content: str):
        raise openai_client.OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "Model response was incomplete because max_output_tokens was exhausted",
        )

    monkeypatch.setattr(agent, "_analyze_with_gpt", _fake_analyze)
    result = await agent.execute(
        {"resume": Resume(candidate_id="cand-runtime", content="Python AWS", skills=[], experience_years=0.0)}
    )
    assert result["review"]["status"] == "degraded"
    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["analysis_runtime"]["error_code"] == "MODEL_RUNTIME_MISCONFIG"
    assert result["analysis_runtime"]["output_source"] == "degraded_payload"
    assert result["analysis_runtime"]["fallback_used"] is False
    assert result["analysis_runtime"]["provider_status"] == "failed"
    assert "max_output_tokens" in result["analysis_runtime"]["error_detail"]
    assert result["analysis_runtime"]["response_status"] == "incomplete"
    assert result["analysis_runtime"]["incomplete_reason"] == "max_output_tokens"
    assert result["candidate_profile"]["skills"] == []
    assert result["candidate_profile"]["proficiency_levels"] == {}


@pytest.mark.asyncio
async def test_resume_analysis_agent_preserves_invalid_json_excerpt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = ResumeAnalysisAgent()

    async def _fake_analyze(_candidate_id: str, _content: str):
        raise ValueError(
            openai_client.model_schema_invalid_detail(
                raw_text='{"candidate_name":"Alex" trailing',
            )
        )

    monkeypatch.setattr(agent, "_analyze_with_gpt", _fake_analyze)
    result = await agent.execute(
        {"resume": Resume(candidate_id="cand-invalid-json", content="Python AWS", skills=[], experience_years=0.0)}
    )

    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["analysis_runtime"]["error_code"] == "MODEL_SCHEMA_INVALID"
    assert "raw_output='{\"candidate_name\":\"Alex\" trailing'" in result["analysis_runtime"]["error_detail"]


@pytest.mark.asyncio
async def test_resume_analysis_agent_does_not_use_deterministic_fallback_when_model_degrades(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = ResumeAnalysisAgent()

    async def _fake_analyze(_candidate_id: str, _content: str):
        raise openai_client.OpenAIRuntimeError("MODEL_RUNTIME_MISCONFIG", "budget exhausted")

    monkeypatch.setattr(agent, "_analyze_with_gpt", _fake_analyze)
    result = await agent.execute(
        {
            "resume": Resume(
                candidate_id="cand-fallback",
                content="Experience section unavailable.",
                skills=["Kafka", "Python", "python"],
                experience_years=4.0,
            )
        }
    )

    assert result["review"]["status"] == "degraded"
    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["analysis_runtime"]["output_source"] == "degraded_payload"
    assert result["analysis_runtime"]["fallback_used"] is False
    assert result["analysis_runtime"]["provider_status"] == "failed"
    assert result["candidate_profile"]["skills"] == []
    assert result["candidate_profile"]["experience_years"] == 0.0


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
async def test_resume_analysis_does_not_redact_entire_free_text_resume_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = ResumeAnalysisAgent()
    seen: dict[str, str] = {}

    async def _fake_analyze(_candidate_id: str, content: str):
        seen["content"] = content
        return {
            "candidate_name": "",
            "skills": ["python", "fastapi", "aws"],
            "experience_summary": "Built production backend services.",
            "experience_years": 8,
            "education_level": "",
            "school": "",
            "proficiency_signals": [],
            "review": {
                "summary": "Resume contains direct backend evidence.",
                "detailed_remarks": "The candidate shows direct experience with the required stack.",
                "strengths": ["Backend stack present"],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": ["resume_text"],
                "confidence": 0.82,
            },
        }

    monkeypatch.setattr(agent, "_analyze_with_gpt", _fake_analyze)
    result = await agent.execute(
        {
            "resume": Resume(
                candidate_id="cand-free-text",
                content=(
                    "Backend engineer with 8 years experience in Python FastAPI SQL Docker AWS "
                    "Redis CI/CD and mentoring teams in production systems."
                ),
                skills=[],
                experience_years=0.0,
            )
        }
    )

    assert seen["content"].startswith("Backend engineer with 8 years experience")
    assert "[REDACTED_NAME]" not in seen["content"]
    assert result["redacted_resume"].startswith("Backend engineer with 8 years experience")
    assert result["candidate_profile"]["skills"] == ["aws", "fastapi", "python"]


def test_resume_analysis_extracts_plausible_candidate_name_only() -> None:
    agent = ResumeAnalysisAgent()

    assert agent._extract_candidate_name("Jordan Kim\nSenior Backend Engineer") == "Jordan Kim"
    assert (
        agent._extract_candidate_name(
            "Backend engineer with 8 years experience in Python FastAPI SQL Docker AWS."
        )
        == ""
    )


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
            "score_divergence": {
                "gpt_score": 79.0,
                "deterministic_score": 61.0,
                "delta": 18.0,
                "flagged": True,
            },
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
                "reasoning_effort": "none",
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
    assert AgentReview.model_validate(result["review"]).status == "ok"
    assert result["review"]["persona_version"] == "matching_v1"
    assert AnalysisRuntime.model_validate(result["analysis_runtime"]).status == "ok"
    assert result["analysis_runtime"]["reasoning_effort"] == "none"
    assert result["analysis_runtime"]["started_at"]
    assert result["analysis_runtime"]["completed_at"]
    assert result["matching_score"]["score_divergence"]["flagged"] is True
    assert any("Score divergence detected" in item for item in result["matching_score"]["evidence"])


@pytest.mark.asyncio
async def test_matching_graph_preserves_review_and_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_matching_assessment(**_kwargs):
        return {
            "score": 88.0,
            "confidence": 0.92,
            "reasoning": "Candidate covers the core backend stack with concrete delivery evidence.",
            "evidence": ["Python and Docker evidence found."],
            "missing_mandatory": [],
            "missing_preferred": ["kubernetes"],
            "matched_primary": ["python"],
            "matched_additional": ["docker"],
            "review": {
                "summary": "Strong merit match.",
                "detailed_remarks": "Mandatory skills are covered and the candidate shows credible backend delivery evidence.",
                "domain_lens": "Direct fit, transferable fit, and evidence sufficiency",
                "strengths": ["Core stack is matched"],
                "weaknesses": ["One preferred gap remains"],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["job_requirement_review", "resume_analysis_review"],
                "confidence": 0.92,
                "recommendation": "ACCEPT",
                "rationale": "The candidate meets the primary requirements with strong supporting evidence.",
                "unresolved_concerns": [],
            },
        }

    monkeypatch.setattr(matching_nodes, "_gpt_matching_assessment", _fake_matching_assessment)
    initial_state = {
        "candidate_profile": {
            "candidate_id": "cand-graph",
            "skills": ["python", "docker"],
            "experience_summary": "Built backend APIs in Python and Dockerized services.",
            "experience_years": 6.0,
            "education_level": "bachelor",
            "school": "NUS",
            "proficiency_levels": {"python": "senior"},
        },
        "structured_job_requirements": {
            "mandatory_skills": ["python"],
            "preferred_skills": ["docker", "kubernetes"],
            "nice_to_have": [],
            "experience_level": "mid",
            "position": "Backend Engineer",
            "summary": "Need Python and Docker experience.",
            "seniority": "mid",
        },
        "job_requirement_remarks": "Requirements review complete.",
        "resume_analysis_remarks": "Resume review complete.",
        "messages": [],
    }

    node_result = await matching_nodes.matching_node(dict(initial_state))
    graph_result = await matching_graph.ainvoke(dict(initial_state))

    assert AgentReview.model_validate(node_result["review"]).status == "ok"
    assert AnalysisRuntime.model_validate(node_result["analysis_runtime"]).status == "ok"
    assert AgentReview.model_validate(graph_result["review"]).status == "ok"
    assert AnalysisRuntime.model_validate(graph_result["analysis_runtime"]).status == "ok"
    assert isinstance(node_result.get("score"), (int, float))
    assert isinstance(node_result.get("matched_skills"), dict)
    assert isinstance(graph_result.get("score"), (int, float))
    assert isinstance(graph_result.get("matched_skills"), dict)


@pytest.mark.asyncio
async def test_matching_agent_synthesizes_degraded_review_when_graph_omits_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = MatchingAgent()

    async def _fake_invoke(state):
        return {
            **state,
            "score": 64.0,
            "reasoning": "Partial merit signal available but graph state omitted the structured review.",
            "score_components": {
                "skills_mandatory": {"score": 35.0, "weight": 45.0},
                "skills_preferred": {"score": 9.0, "weight": 20.0},
                "experience": {"score": 12.0, "weight": 20.0},
                "education": {"score": 8.0, "weight": 15.0},
            },
            "eligibility_components": {},
            "criteria_version": "eligibility_v1",
            "missing_skills": {"mandatory": ["aws"], "preferred": ["kubernetes"]},
            "role_family": "engineering",
            "scoring_profile": "engineering",
        }

    monkeypatch.setattr("services.matching.agent.graph.ainvoke", _fake_invoke)
    result = await agent.execute(
        {
            "candidate_profile": {"candidate_id": "cand-2", "skills": ["python", "docker"]},
            "structured_job_requirements": {"mandatory_skills": ["python", "aws"], "preferred_skills": ["docker", "kubernetes"]},
        }
    )

    review = AgentReview.model_validate(result["review"])
    runtime = AnalysisRuntime.model_validate(result["analysis_runtime"])
    assert review.status == "degraded"
    assert review.recommendation == "ESCALATE"
    assert runtime.status == "degraded"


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
    assert result["review"]["persona_version"] == "fairness_v1"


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
    assert result["review"]["persona_version"] == "explanation_v1"
    assert result["analysis_runtime"]["status"] == "ok"
    assert result["analysis_runtime"]["reasoning_effort"] == "none"
    assert result["analysis_runtime"]["started_at"]
    assert result["analysis_runtime"]["completed_at"]


@pytest.mark.asyncio
async def test_explanation_agent_truncates_verbose_payload_to_concise_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = ExplanationAgent()
    verbose_payload = {
        "summary": "S" * 400,
        "detailed_explanation": "D" * 2000,
        "key_points": [f"point-{idx}" for idx in range(20)],
        "evidence_citations": [f"evidence-{idx}" for idx in range(30)],
        "review": {
            "domain_lens": "decision narrative clarity and evidence fidelity",
            "summary": "R" * 400,
            "detailed_remarks": "Q" * 2000,
            "strengths": [f"strength-{idx}" for idx in range(10)],
            "weaknesses": [f"weakness-{idx}" for idx in range(10)],
            "risks": [f"risk-{idx}" for idx in range(10)],
            "tradeoffs": [f"tradeoff-{idx}" for idx in range(10)],
            "ambiguities": [f"ambiguity-{idx}" for idx in range(10)],
            "evidence_refs": [f"ref-{idx}" for idx in range(30)],
            "recommendation": "ACCEPT",
            "rationale": "Y" * 2500,
            "unresolved_concerns": [f"concern-{idx}" for idx in range(10)],
            "confidence": 0.91,
        },
    }

    async def _fake_create_model_response(**_kwargs):
        return types.SimpleNamespace(output_text=json.dumps(verbose_payload))

    monkeypatch.setattr(explanation_agent_module, "require_openai_client", lambda: object())
    monkeypatch.setattr(
        explanation_agent_module,
        "get_openai_settings",
        lambda: {"model": "gpt-5.4-2026-03-05"},
    )
    monkeypatch.setattr(explanation_agent_module, "create_model_response", _fake_create_model_response)

    explanation, review = await agent._generate_with_llm(
        {
            "score": 88.0,
            "reasoning": "Strong backend fit.",
            "evidence": ["Primary matched skills: 2"],
            "matched_skills": {"python": "primary"},
        },
        {"recommendation": "ACCEPT", "fairness_risk": "LOW", "needs_review": False},
        {"experience_summary": "5 years building Python services.", "skills": ["python", "fastapi"]},
    )

    assert explanation is not None
    assert review is not None
    assert len(explanation.summary) == 240
    assert len(explanation.detailed_explanation) == 1200
    assert len(explanation.key_points) == 16
    assert len(explanation.evidence_citations) == 24
    assert len(review.summary) == 240
    assert len(review.detailed_remarks) == 1200
    assert len(review.strengths) == 8
    assert len(review.unresolved_concerns) == 8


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
            "matching_score": {
                "score": 83.0,
                "reasoning": "Strong backend fit.",
                "evidence": ["Primary matched skills: 3", "No primary-skill gaps detected"],
                "missing_skills": {"mandatory": [], "preferred": []},
                "evidence_confidence": 0.91,
                "insufficient_evidence_reasons": [],
            },
            "fairness_audit": {"fairness_risk": "LOW", "needs_review": False, "fairness_risk_score": 20.0},
            "explanation": {"summary": "Strong fit"},
        }
    )
    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert result["escalation_decision"]["reason_code"] == "STRONG_CANDIDATE_AUTO_APPROVED"
    assert "strong_candidate_auto_approve" in result["escalation_decision"]["decision_path"]
    assert result["escalation_decision"]["auto_approve_eligible"] is True
    assert result["escalation_decision"]["auto_approve_blockers"] == []
    assert result["escalation_decision"]["fairness_routing_reason"] == "FAIRNESS_CLEAR"
    assert result["escalation_decision"]["evidence_status"] == "SUFFICIENT"
    assert result["review"]["status"] == "ok"
    assert result["review"]["persona_version"] == "escalation_v1"
    assert result["analysis_runtime"]["status"] == "ok"
    assert result["analysis_runtime"]["reasoning_effort"] == "none"
    assert result["analysis_runtime"]["started_at"]
    assert result["analysis_runtime"]["completed_at"]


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
        }
    )
    assert result["escalation_decision"]["action"] == "ESCALATE"
    assert result["escalation_decision"]["category"] == "FAIRNESS"
    assert result["escalation_decision"]["sla"]["target_minutes"] == 120


@pytest.mark.asyncio
async def test_escalation_agent_short_circuits_high_risk_fairness_before_gpt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = EscalationAgent()

    async def _boom(**_kwargs):
        raise AssertionError("GPT arbitration should not run when the fairness hard gate applies")

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _boom)
    result = await agent.execute(
        {
            "adjusted_score": 91.0,
            "matching_score": {"score": 91.0, "reasoning": "Strong fit."},
            "fairness_audit": {"fairness_risk": "HIGH", "needs_review": True},
            "explanation": {"summary": "Strong fit"},
        }
    )

    assert result["escalation_decision"]["action"] == "ESCALATE"
    assert result["escalation_decision"]["reason_code"] == "FAIRNESS_HIGH_MANDATORY"
    assert result["escalation_decision"]["fairness_hard_gate_applied"] is True
    assert result["escalation_decision"]["fairness_routing_reason"] == "FAIRNESS_HIGH_MANDATORY"
    assert "fairness_hard_gate" in result["escalation_decision"]["decision_path"]


@pytest.mark.asyncio
async def test_escalation_agent_rejects_with_blocking_gap_and_strong_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        return {
            "action": "ACCEPT",
            "confidence": 0.82,
            "reason": "Council would accept.",
            "reason_code": "COUNCIL_ACCEPT",
            "decision_path": ["council_accept"],
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 54.0,
            "matching_score": {
                "score": 54.0,
                "reasoning": "Candidate lacks a required platform skill.",
                "evidence": ["Primary-skill gaps (compatibility list): aws"],
                "matched_evidence": ["python: primary"],
                "missing_skills": {"mandatory": ["aws"], "preferred": []},
                "evidence_confidence": 0.82,
                "insufficient_evidence_reasons": [],
            },
            "fairness_audit": {"fairness_risk": "LOW", "needs_review": False},
            "explanation": {"summary": "Required platform experience missing"},
        }
    )

    assert result["escalation_decision"]["action"] == "REJECT"
    assert result["escalation_decision"]["reason_code"] == "SPEC_POLICY_REJECT"
    assert "spec_auto_reject" in result["escalation_decision"]["decision_path"]
    assert result["should_escalate"] is False


@pytest.mark.asyncio
async def test_escalation_agent_rejects_sparse_low_score_when_fairness_review_rejects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        return {
            "action": "ESCALATE",
            "confidence": 0.95,
            "reason": "Insufficient traceability for automated routing.",
            "reason_code": "MANUAL_REVIEW_BAND",
            "decision_path": ["council_escalate"],
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 8.0,
            "matching_score": {
                "score": 8.0,
                "matched_skills": {},
                "evidence": [],
            },
            "fairness_audit": {
                "is_fair": True,
                "bias_detected": False,
                "recommendation": "REJECT",
            },
        }
    )

    assert result["escalation_decision"]["action"] == "REJECT"
    assert result["escalation_decision"]["reason_code"] == "SPARSE_SIGNAL_REJECT"
    assert "legacy_sparse_reject_alignment" in result["escalation_decision"]["decision_path"]


@pytest.mark.asyncio
async def test_escalation_agent_accepts_sparse_high_score_with_evidence_and_clear_fairness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        return {
            "action": "ESCALATE",
            "confidence": 0.91,
            "reason": "Mandatory-gap payload is absent in this legacy request.",
            "reason_code": "MANDATORY_GAP_SIGNAL_MISSING",
            "decision_path": ["council_escalate"],
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 87.0,
            "matching_score": {
                "score": 87.0,
                "matched_skills": {"java": "mandatory", "spring": "mandatory"},
                "evidence": ["Strong technical background"],
            },
            "fairness_audit": {
                "is_fair": True,
                "bias_detected": False,
                "recommendation": "ACCEPT",
            },
        }
    )

    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert result["escalation_decision"]["reason_code"] == "SPARSE_SIGNAL_ACCEPT"
    assert "legacy_sparse_accept_alignment" in result["escalation_decision"]["decision_path"]


@pytest.mark.asyncio
async def test_escalation_agent_accepts_when_gpt_returns_accept_with_low_risk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With GPT-authoritative escalation, a high-score low-risk ACCEPT is honored."""
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        return {
            "action": "ACCEPT",
            "confidence": 0.9,
            "reason": "Strong fit with evidence.",
            "reason_code": "READY",
            "decision_path": ["council_accept"],
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 92.0,
            "matching_score": {
                "score": 92.0,
                "reasoning": "Strong fit but explicit confidence is missing.",
                "evidence": ["Primary matched skills: 4"],
                "missing_skills": {"mandatory": [], "preferred": []},
                "insufficient_evidence_reasons": [],
            },
            "fairness_audit": {"fairness_risk": "LOW", "needs_review": False},
            "explanation": {"summary": "Strong fit"},
        }
    )

    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert "strong_candidate_auto_approve" in result["escalation_decision"]["decision_path"]
    assert result["escalation_decision"]["auto_approve_eligible"] is True


@pytest.mark.asyncio
async def test_escalation_agent_does_not_auto_escalate_on_medium_fairness_risk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        return {
            "action": "ACCEPT",
            "confidence": 0.88,
            "reason": "Would accept absent fairness policy.",
            "reason_code": "READY",
            "decision_path": ["council_accept"],
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 88.0,
            "matching_score": {
                "score": 88.0,
                "reasoning": "Strong fit.",
                "evidence": ["Primary matched skills: 3"],
                "missing_skills": {"mandatory": [], "preferred": []},
                "evidence_confidence": 0.88,
                "insufficient_evidence_reasons": [],
            },
            "fairness_audit": {"fairness_risk": "MEDIUM", "needs_review": False, "fairness_penalty_points": 6},
            "explanation": {"summary": "Strong fit"},
        }
    )

    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert result["escalation_decision"]["reason_code"] in {"READY", "SPEC_POLICY_ACCEPT"}
    assert result["escalation_decision"]["category"] in {"READY", "POLICY"}
    assert result["escalation_decision"]["fairness_hard_gate_applied"] is False
    assert result["escalation_decision"]["auto_approve_eligible"] is False
    assert "FAIRNESS_SCORE_TOO_HIGH" in result["escalation_decision"]["auto_approve_blockers"]
    assert result["escalation_decision"]["fairness_routing_reason"] == "FAIRNESS_CLEAR"


@pytest.mark.asyncio
async def test_escalation_agent_auto_accepts_strong_candidate_with_low_fairness_penalty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        return {
            "action": "ACCEPT",
            "confidence": 0.88,
            "reason": "Strong candidate should proceed automatically.",
            "reason_code": "READY",
            "decision_path": ["council_accept"],
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 84.0,
            "matching_score": {
                "score": 84.0,
                "reasoning": "Strong fit against the mandatory skills.",
                "evidence": ["Primary matched skills: 4"],
                "missing_skills": {"mandatory": [], "preferred": []},
                "evidence_confidence": 0.88,
                "insufficient_evidence_reasons": [],
            },
            "fairness_audit": {
                "fairness_risk": "LOW",
                "needs_review": False,
                "fairness_penalty_points": 1,
                "recommendation": "ACCEPT",
            },
            "explanation": {"summary": "Strong fit with low fairness risk."},
        }
    )

    assert result["escalation_decision"]["action"] == "ACCEPT"
    assert result["escalation_decision"]["reason_code"] == "STRONG_CANDIDATE_AUTO_APPROVED"
    assert result["escalation_decision"]["fairness_risk_score"] == pytest.approx(20.0)
    assert result["escalation_decision"]["auto_approve_eligible"] is True
    assert "strong_candidate_auto_approve" in result["escalation_decision"]["decision_path"]
    assert result["escalation_decision"]["fairness_routing_reason"] == "FAIRNESS_CLEAR"


@pytest.mark.asyncio
async def test_escalation_agent_records_blockers_for_high_score_manual_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        return {
            "action": "ACCEPT",
            "confidence": 0.7,
            "reason": "Promising candidate but confidence is still limited.",
            "reason_code": "READY",
            "decision_path": ["council_accept"],
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 92.0,
            "matching_score": {
                "score": 92.0,
                "reasoning": "Strong fit with some verification gaps.",
                "evidence": ["Primary matched skills: 4"],
                "missing_skills": {"mandatory": [], "preferred": []},
                "evidence_confidence": 0.7,
                "insufficient_evidence_reasons": [],
            },
            "fairness_audit": {"fairness_risk": "LOW", "needs_review": False, "fairness_risk_score": 20.0},
            "explanation": {"summary": "Strong fit but evidence confidence is still maturing."},
        }
    )

    assert result["escalation_decision"]["action"] == "ESCALATE"
    assert result["escalation_decision"]["reason_code"] == "MANUAL_REVIEW_BAND"
    assert result["escalation_decision"]["auto_approve_eligible"] is False
    assert "LOW_CONFIDENCE" in result["escalation_decision"]["auto_approve_blockers"]
    assert result["escalation_decision"]["evidence_status"] == "SUFFICIENT"


@pytest.mark.asyncio
async def test_fairness_agent_degrades_on_model_runtime_misconfig(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = FairnessAgent()

    async def _fake_analyze_with_gpt(**_kwargs):
        raise openai_client.OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "Model response was incomplete because max_output_tokens was exhausted",
        )

    monkeypatch.setattr(agent, "_analyze_with_gpt", _fake_analyze_with_gpt)
    result = await agent.execute({"matching_score": {"score": 82.0, "reasoning": "Strong fit.", "evidence": ["Strong fit"]}})
    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["analysis_runtime"]["error_code"] == "MODEL_RUNTIME_MISCONFIG"
    assert "max_output_tokens" in result["analysis_runtime"]["error_detail"]
    assert result["analysis_runtime"]["response_status"] == "incomplete"
    assert result["analysis_runtime"]["incomplete_reason"] == "max_output_tokens"


def test_fairness_agent_ignores_benign_pronouns_in_experience_evidence() -> None:
    agent = FairnessAgent()

    flags = agent._check_for_bias(
        "He built a scalable API and reduced latency by 30%.",
        ["She led the migration to Kubernetes."],
        matching_score={"score_components": {}},
        candidate_profile={},
    )

    assert not any("gendered pronouns" in flag.lower() for flag in flags)


def test_fairness_agent_flags_pronouns_only_in_decision_influencing_context() -> None:
    agent = FairnessAgent()

    flags = agent._check_for_bias(
        "Prefer he/him candidates for this role.",
        [],
        matching_score={"score_components": {}},
        candidate_profile={},
    )

    assert any("gendered pronouns" in flag.lower() for flag in flags)


@pytest.mark.parametrize(
    "reasoning",
    [
        "Recommend him for the next interview.",
        "Reject her from the pipeline.",
        "Advance her to the onsite round.",
    ],
)
def test_fairness_agent_flags_action_before_pronoun_decision_language(reasoning: str) -> None:
    agent = FairnessAgent()

    flags = agent._check_for_bias(
        reasoning,
        [],
        matching_score={"score_components": {}},
        candidate_profile={},
    )

    assert any("gendered pronouns" in flag.lower() for flag in flags)


@pytest.mark.asyncio
async def test_explanation_agent_degrades_on_model_runtime_misconfig(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ExplanationAgent()

    async def _fake_generate(*_args, **_kwargs):
        raise openai_client.OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "Model response was incomplete because max_output_tokens was exhausted",
        )

    monkeypatch.setattr(agent, "_generate_with_llm", _fake_generate)
    result = await agent.execute({"matching_score": {}, "fairness_audit": {}, "candidate_profile": {}})
    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["analysis_runtime"]["error_code"] == "MODEL_RUNTIME_MISCONFIG"
    assert "max_output_tokens" in result["analysis_runtime"]["error_detail"]
    assert result["analysis_runtime"]["response_status"] == "incomplete"
    assert result["analysis_runtime"]["incomplete_reason"] == "max_output_tokens"


@pytest.mark.asyncio
async def test_escalation_agent_degrades_on_model_runtime_misconfig(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = EscalationAgent()

    async def _fake_arbitrate_with_gpt(**_kwargs):
        raise openai_client.OpenAIRuntimeError(
            "MODEL_RUNTIME_MISCONFIG",
            "Model response was incomplete because max_output_tokens was exhausted",
        )

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _fake_arbitrate_with_gpt)
    result = await agent.execute(
        {
            "adjusted_score": 83.0,
            "matching_score": {"score": 83.0},
            "fairness_audit": {"fairness_risk": "LOW", "needs_review": False},
            "explanation": {"summary": "Strong fit"},
        }
    )
    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["analysis_runtime"]["error_code"] == "MODEL_RUNTIME_MISCONFIG"
    assert "max_output_tokens" in result["analysis_runtime"]["error_detail"]
    assert result["analysis_runtime"]["response_status"] == "incomplete"
    assert result["analysis_runtime"]["incomplete_reason"] == "max_output_tokens"
