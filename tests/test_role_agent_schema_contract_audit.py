"""Audit probes for current role-agent structured-output contracts."""
from __future__ import annotations

from dataclasses import dataclass
import json
import types
from typing import Any, Awaitable, Callable

import pytest

import services.escalation.agent as escalation_agent_module
import services.explanation.agent as explanation_agent_module
import services.fairness.agent as fairness_agent_module
import services.job_requirement.agent as job_requirement_agent_module
import services.matching.nodes as matching_nodes
import services.resume_analysis.agent as resume_analysis_agent_module
from services.escalation.agent import EscalationAgent
from services.explanation.agent import ExplanationAgent
from services.fairness.agent import FairnessAgent
from services.job_requirement.agent import JobRequirementAgent
from services.resume_analysis.agent import ResumeAnalysisAgent

_PINNED_MODEL = "gpt-5.4-2026-03-05"


@dataclass(frozen=True)
class ContractCase:
    name: str
    module: Any
    invoke: Callable[[], Awaitable[Any]]
    response_payload: dict[str, Any]
    schema_name: str
    max_output_tokens: int


async def _invoke_job_requirement() -> dict[str, Any]:
    return await JobRequirementAgent()._call_llm("Job Title: Backend Engineer\nJob Description: Python FastAPI SQL")


async def _invoke_resume_analysis() -> dict[str, Any]:
    return await ResumeAnalysisAgent()._analyze_with_gpt("cand-audit", "Python FastAPI SQL")


async def _invoke_matching() -> dict[str, Any]:
    return await matching_nodes._gpt_matching_assessment(
        candidate_extract={
            "skills": "python, fastapi",
            "education_level": "bachelor",
            "school": "NUS",
            "experience_years": 5.0,
            "experience_summary": "Built Python APIs.",
        },
        job_extract={
            "position": "Backend Engineer",
            "summary": "Need Python and FastAPI delivery experience.",
            "mandatory": "python, fastapi",
            "preferred": "docker",
            "seniority": "mid",
        },
        role_family="engineering",
        state={
            "job_requirement_remarks": "Requirements review complete.",
            "resume_analysis_remarks": "Resume review complete.",
        },
    )


async def _invoke_fairness() -> dict[str, Any]:
    return await FairnessAgent()._analyze_with_gpt(
        matching_score={"score": 82.0, "reasoning": "Strong fit.", "evidence": ["Strong fit"]},
        candidate_profile={"skills": ["python", "fastapi"], "experience_years": 5.0},
    )


async def _invoke_explanation() -> tuple[Any, Any]:
    return await ExplanationAgent()._generate_with_llm(
        {
            "score": 82.0,
            "confidence": 0.81,
            "reasoning": "Strong Python and FastAPI fit.",
            "missing_skills": {"mandatory": [], "preferred": ["docker"]},
            "matched_skills": {"python": "primary"},
            "evidence": ["Strong backend fit"],
        },
        {
            "recommendation": "ACCEPT",
            "fairness_risk": "LOW",
            "needs_review": False,
            "bias_detected": False,
            "flags": [],
        },
        {
            "skills": ["python", "fastapi"],
            "experience_years": 5.0,
            "experience_summary": "Built Python APIs.",
            "education_level": "bachelor",
            "school": "NUS",
        },
    )


async def _invoke_escalation() -> dict[str, Any]:
    return await EscalationAgent()._arbitrate_with_gpt(
        adjusted_score=82.0,
        matching_score={"score": 82.0, "confidence": 0.81, "reasoning": "Strong fit."},
        fairness_audit={"fairness_risk": "LOW", "needs_review": False, "bias_detected": False},
        role_family="engineering",
        explanation={"summary": "Strong fit."},
    )


CONTRACT_CASES = (
    ContractCase(
        name="job_requirement",
        module=job_requirement_agent_module,
        invoke=_invoke_job_requirement,
        response_payload={
            "mandatory_skills": ["python"],
            "preferred_skills": ["fastapi"],
            "nice_to_have": [],
            "experience_level": "mid",
            "position": "Backend Engineer",
            "summary": "Backend role.",
            "seniority": "mid",
            "review": {
                "summary": "Clear role.",
                "detailed_remarks": "Technical requirements are mostly explicit.",
                "domain_lens": "Requirement interpretation",
                "strengths": ["Clear stack"],
                "weaknesses": [],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["job_description"],
                "confidence": 0.9,
                "recommendation": "ESCALATE",
                "rationale": "Review completed.",
                "unresolved_concerns": [],
            },
            "ambiguous_terms": [],
            "cultural_fit_scores": {"teamwork": 0.5, "ownership": 0.6, "communication": 0.7},
            "prompt_version": "v1",
        },
        schema_name="job_requirement_v2",
        max_output_tokens=1200,
    ),
    ContractCase(
        name="resume_analysis",
        module=resume_analysis_agent_module,
        invoke=_invoke_resume_analysis,
        response_payload={
            "candidate_name": "",
            "skills": ["python", "fastapi"],
            "experience_summary": "Built backend APIs.",
            "experience_years": 5.0,
            "education_level": "bachelor",
            "school": "NUS",
            "proficiency_signals": [{"skill": "python", "level": "advanced"}],
            "review": {
                "summary": "Resume contains relevant backend evidence.",
                "detailed_remarks": "The candidate shows repeat Python delivery work.",
                "domain_lens": "Resume credibility",
                "strengths": ["Relevant cloud stack"],
                "weaknesses": [],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["resume_text"],
                "confidence": 0.84,
                "recommendation": "ESCALATE",
                "rationale": "Review completed.",
                "unresolved_concerns": [],
            },
        },
        schema_name="resume_analysis_v2",
        max_output_tokens=1200,
    ),
    ContractCase(
        name="matching",
        module=matching_nodes,
        invoke=_invoke_matching,
        response_payload={
            "score": 82.0,
            "confidence": 0.81,
            "reasoning": "Strong Python and FastAPI fit.",
            "evidence": ["Strong backend fit"],
            "missing_mandatory": [],
            "missing_preferred": ["docker"],
            "matched_primary": ["python"],
            "matched_additional": ["fastapi"],
            "review": {
                "summary": "Strong merit match.",
                "detailed_remarks": "Mandatory skills are covered.",
                "domain_lens": "Direct fit",
                "strengths": ["Mandatory skills"],
                "weaknesses": [],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["job_requirement_review", "resume_analysis_review"],
                "confidence": 0.81,
                "recommendation": "ACCEPT",
                "rationale": "The candidate meets the core requirements.",
                "unresolved_concerns": [],
            },
        },
        schema_name="matching_assessment",
        max_output_tokens=1800,
    ),
    ContractCase(
        name="fairness",
        module=fairness_agent_module,
        invoke=_invoke_fairness,
        response_payload={
            "is_fair": True,
            "flags": [],
            "bias_detected": False,
            "recommendation": "ACCEPT",
            "fairness_risk": "LOW",
            "fairness_penalty_points": 0,
            "needs_review": False,
            "review": {
                "summary": "No fairness issue found.",
                "detailed_remarks": "The evaluation avoids protected criteria.",
                "domain_lens": "fairness and anti-bias audit",
                "strengths": ["No protected-trait evidence"],
                "weaknesses": [],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["matching_review"],
                "confidence": 0.9,
                "recommendation": "ACCEPT",
                "rationale": "Review completed.",
                "unresolved_concerns": [],
            },
        },
        schema_name="fairness_v2",
        max_output_tokens=1200,
    ),
    ContractCase(
        name="explanation",
        module=explanation_agent_module,
        invoke=_invoke_explanation,
        response_payload={
            "summary": "Strong backend candidate.",
            "detailed_explanation": "The candidate covers the core stack and has relevant delivery evidence.",
            "key_points": ["Strong Python evidence"],
            "evidence_citations": ["matching_review"],
            "review": {
                "summary": "Explanation is complete.",
                "detailed_remarks": "Narrative stays close to the evidence.",
                "domain_lens": "decision narrative clarity and evidence fidelity",
                "strengths": ["Readable summary"],
                "weaknesses": [],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["matching_review"],
                "confidence": 0.86,
                "recommendation": "ACCEPT",
                "rationale": "Review completed.",
                "unresolved_concerns": [],
            },
        },
        schema_name="explanation",
        max_output_tokens=1800,
    ),
    ContractCase(
        name="escalation",
        module=escalation_agent_module,
        invoke=_invoke_escalation,
        response_payload={
            "action": "ACCEPT",
            "confidence": 0.91,
            "reason": "Clear fit.",
            "reason_code": "READY",
            "decision_path": ["council_accept"],
            "review": {
                "summary": "Final disposition is acceptable.",
                "detailed_remarks": "Routing cleared the policy gates.",
                "domain_lens": "disposition policy",
                "strengths": ["High confidence"],
                "weaknesses": [],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["decision_path"],
                "confidence": 0.91,
                "recommendation": "ACCEPT",
                "rationale": "Review completed.",
                "unresolved_concerns": [],
            },
        },
        schema_name="escalation_v2",
        max_output_tokens=1200,
    ),
)


async def _capture_contract(monkeypatch: pytest.MonkeyPatch, case: ContractCase) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    async def _fake_create_model_response(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return types.SimpleNamespace(status="completed", output_text=json.dumps(case.response_payload))

    monkeypatch.setattr(case.module, "require_openai_client", lambda: object())
    monkeypatch.setattr(case.module, "get_openai_settings", lambda: {"model": _PINNED_MODEL})
    monkeypatch.setattr(case.module, "create_model_response", _fake_create_model_response)

    await case.invoke()
    return captured


def _case_by_name(name: str) -> ContractCase:
    return next(case for case in CONTRACT_CASES if case.name == name)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CONTRACT_CASES, ids=lambda case: case.name)
async def test_role_agent_contract_budgets_are_captured(
    monkeypatch: pytest.MonkeyPatch,
    case: ContractCase,
) -> None:
    captured = await _capture_contract(monkeypatch, case)

    assert captured["schema_name"] == case.schema_name
    assert captured["max_output_tokens"] == case.max_output_tokens


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CONTRACT_CASES, ids=lambda case: case.name)
async def test_role_agent_contracts_keep_optional_bounded_review_objects(
    monkeypatch: pytest.MonkeyPatch,
    case: ContractCase,
) -> None:
    captured = await _capture_contract(monkeypatch, case)
    schema = captured["schema"]
    review = schema["properties"]["review"]

    assert "review" in schema["required"]
    assert review["type"] == "object"
    for field_name in ("summary", "detailed_remarks", "rationale"):
        assert review["properties"][field_name]["maxLength"] > 0
    for field_name in (
        "strengths",
        "weaknesses",
        "risks",
        "tradeoffs",
        "ambiguities",
        "evidence_refs",
        "unresolved_concerns",
    ):
        assert review["properties"][field_name]["maxItems"] > 0
    assert review["properties"]["confidence"]["minimum"] == 0.0
    assert review["properties"]["confidence"]["maximum"] == 1.0


@pytest.mark.asyncio
async def test_job_requirement_resume_matching_and_fairness_bound_key_schema_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_contract = await _capture_contract(monkeypatch, _case_by_name("job_requirement"))
    resume_contract = await _capture_contract(monkeypatch, _case_by_name("resume_analysis"))
    matching_contract = await _capture_contract(monkeypatch, _case_by_name("matching"))
    fairness_contract = await _capture_contract(monkeypatch, _case_by_name("fairness"))

    assert "prompt_version" not in job_contract["schema"]["properties"]
    assert job_contract["schema"]["properties"]["ambiguous_terms"]["maxItems"] == 6
    assert resume_contract["schema"]["properties"]["proficiency_signals"]["maxItems"] == 16
    assert matching_contract["schema"]["properties"]["evidence"]["maxItems"] == 8
    assert matching_contract["schema"]["properties"]["confidence"]["minimum"] == 0.0
    assert matching_contract["schema"]["properties"]["confidence"]["maximum"] == 1.0
    assert fairness_contract["schema"]["properties"]["fairness_risk"]["enum"] == [
        "LOW",
        "MEDIUM",
        "HIGH",
        "CRITICAL",
    ]
    assert fairness_contract["schema"]["properties"]["flags"]["maxItems"] == 8


@pytest.mark.asyncio
async def test_explanation_and_escalation_bound_surface_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    explanation_contract = await _capture_contract(monkeypatch, _case_by_name("explanation"))
    escalation_contract = await _capture_contract(monkeypatch, _case_by_name("escalation"))

    assert "review" in explanation_contract["schema"]["required"]
    assert explanation_contract["schema"]["properties"]["key_points"]["maxItems"] == 4
    assert explanation_contract["schema"]["properties"]["evidence_citations"]["maxItems"] == 8
    assert escalation_contract["schema"]["properties"]["action"]["enum"] == ["ACCEPT", "REJECT", "ESCALATE"]
    assert escalation_contract["schema"]["properties"]["decision_path"]["maxItems"] == 6
