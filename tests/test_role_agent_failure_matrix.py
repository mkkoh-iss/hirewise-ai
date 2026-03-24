"""Targeted repro coverage for role-agent failure buckets."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable
import types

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
from shared import openai_client
from shared.schemas import JobDescription, Resume

_PINNED_MODEL = "gpt-5.4-2026-03-05"
_INVALID_SCHEMA_MESSAGE = (
    "Error code: 400 - {'error': {'message': 'invalid_json_schema', 'param': 'text.format.schema'}}"
)


@pytest.fixture(autouse=True)
def _disable_real_openai_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_MODEL", _PINNED_MODEL)
    monkeypatch.setenv("OPENAI_REQUIRED_MODEL", _PINNED_MODEL)


@dataclass(frozen=True)
class StageCase:
    name: str
    module: Any
    invoke: Callable[[], Awaitable[dict[str, Any]]]


class _IncompleteDetails:
    reason = "max_output_tokens"


def _completed_response(raw_text: str) -> types.SimpleNamespace:
    return types.SimpleNamespace(status="completed", output_text=raw_text)


def _incomplete_response() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        status="incomplete",
        incomplete_details=_IncompleteDetails(),
        output_text="",
    )


async def _invoke_job_requirement() -> dict[str, Any]:
    return await JobRequirementAgent().execute(
        {
            "job_description": JobDescription(
                title="Backend Engineer",
                description="Python FastAPI SQL",
            )
        }
    )


async def _invoke_resume_analysis() -> dict[str, Any]:
    return await ResumeAnalysisAgent().execute(
        {
            "resume": Resume(
                candidate_id="cand-role-failure",
                content="Python FastAPI SQL",
                skills=[],
                experience_years=0.0,
            )
        }
    )


async def _invoke_matching() -> dict[str, Any]:
    return await matching_nodes.matching_node(
        {
            "candidate_profile": {
                "candidate_id": "cand-role-failure",
                "skills": ["python", "fastapi"],
                "experience_summary": "Built Python APIs.",
                "experience_years": 4.0,
                "education_level": "bachelor",
                "school": "",
                "proficiency_levels": {"python": "advanced"},
            },
            "structured_job_requirements": {
                "mandatory_skills": ["python", "fastapi"],
                "preferred_skills": ["docker"],
                "nice_to_have": [],
                "experience_level": "mid",
                "position": "Backend Engineer",
                "summary": "Need Python and FastAPI delivery experience.",
                "seniority": "mid",
            },
            "job_requirement_review": {"review": "jr"},
            "resume_analysis_review": {"review": "rr"},
            "messages": [],
        }
    )


async def _invoke_fairness() -> dict[str, Any]:
    return await FairnessAgent().execute(
        {
            "matching_score": {
                "score": 82.0,
                "reasoning": "Strong Python and FastAPI fit.",
                "evidence": ["Strong backend fit"],
                "matched_skills": {"python": "primary"},
            },
            "candidate_profile": {
                "candidate_id": "cand-role-failure",
                "skills": ["python", "fastapi"],
                "experience_summary": "Built Python APIs.",
                "experience_years": 4.0,
            },
            "matching_remarks": "Strong backend fit.",
            "job_requirement_remarks": "Role needs Python delivery.",
            "resume_analysis_remarks": "Resume shows direct evidence.",
        }
    )


async def _invoke_explanation() -> dict[str, Any]:
    return await ExplanationAgent().execute(
        {
            "matching_score": {
                "score": 82.0,
                "confidence": 0.81,
                "reasoning": "Strong Python and FastAPI fit.",
                "evidence": ["Strong backend fit"],
                "matched_skills": {"python": "primary"},
            },
            "fairness_audit": {
                "recommendation": "ACCEPT",
                "fairness_risk": "LOW",
                "needs_review": False,
                "bias_detected": False,
                "flags": [],
            },
            "candidate_profile": {
                "skills": ["python", "fastapi"],
                "experience_years": 4.0,
                "experience_summary": "Built Python APIs.",
                "education_level": "bachelor",
                "school": "",
            },
        }
    )


async def _invoke_escalation() -> dict[str, Any]:
    return await EscalationAgent().execute(
        {
            "adjusted_score": 82.0,
            "matching_score": {
                "score": 82.0,
                "confidence": 0.81,
                "reasoning": "Strong Python and FastAPI fit.",
                "matched_skills": {"python": "primary"},
                "role_family": "engineering",
            },
            "fairness_audit": {
                "recommendation": "ACCEPT",
                "fairness_risk": "LOW",
                "needs_review": False,
                "bias_detected": False,
                "flags": [],
            },
            "explanation": {"summary": "Strong fit."},
        }
    )


STAGE_CASES = (
    StageCase("job_requirement", job_requirement_agent_module, _invoke_job_requirement),
    StageCase("resume_analysis", resume_analysis_agent_module, _invoke_resume_analysis),
    StageCase("matching", matching_nodes, _invoke_matching),
    StageCase("fairness", fairness_agent_module, _invoke_fairness),
    StageCase("explanation", explanation_agent_module, _invoke_explanation),
    StageCase("escalation", escalation_agent_module, _invoke_escalation),
)


def _patch_stage_module(
    monkeypatch: pytest.MonkeyPatch,
    stage_case: StageCase,
    create_model_response_impl: Callable[..., Awaitable[Any]],
) -> None:
    monkeypatch.setattr(stage_case.module, "require_openai_client", lambda: object())
    monkeypatch.setattr(stage_case.module, "get_openai_settings", lambda: {"model": _PINNED_MODEL})
    monkeypatch.setattr(stage_case.module, "create_model_response", create_model_response_impl)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage_case", STAGE_CASES, ids=lambda case: case.name)
async def test_role_agents_reproduce_invalid_schema_request(
    monkeypatch: pytest.MonkeyPatch,
    stage_case: StageCase,
) -> None:
    async def _raise_invalid_schema(**_kwargs: Any) -> Any:
        raise openai_client.OpenAIError(_INVALID_SCHEMA_MESSAGE)

    _patch_stage_module(monkeypatch, stage_case, _raise_invalid_schema)

    result = await stage_case.invoke()

    assert result["review"]["status"] in ("degraded", "fallback")
    assert result["analysis_runtime"]["status"] in ("degraded", "fallback")
    assert result["analysis_runtime"]["error_code"] == "MODEL_SCHEMA_INVALID"
    assert result["analysis_runtime"]["failure_bucket"] == "invalid_request_schema"
    assert "invalid_json_schema" in result["analysis_runtime"]["error_detail"]
    assert result["analysis_runtime"].get("response_status", "") == ""
    assert result["analysis_runtime"].get("incomplete_reason", "") == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("stage_case", STAGE_CASES, ids=lambda case: case.name)
async def test_role_agents_reproduce_accepted_but_non_parseable_output(
    monkeypatch: pytest.MonkeyPatch,
    stage_case: StageCase,
) -> None:
    async def _return_unparseable_output(**_kwargs: Any) -> Any:
        return _completed_response('{"broken_json": ')

    _patch_stage_module(monkeypatch, stage_case, _return_unparseable_output)

    result = await stage_case.invoke()

    assert result["review"]["status"] in ("degraded", "fallback")
    assert result["analysis_runtime"]["status"] in ("degraded", "fallback")
    assert result["analysis_runtime"]["error_code"] == "MODEL_SCHEMA_INVALID"
    assert result["analysis_runtime"]["failure_bucket"] == "accepted_unparseable_output"
    assert result["analysis_runtime"]["response_status"] == "completed"
    assert result["analysis_runtime"].get("incomplete_reason", "") == ""
    assert "raw_output='{\"broken_json\":'" in result["analysis_runtime"]["error_detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stage_case", STAGE_CASES, ids=lambda case: case.name)
async def test_role_agents_reproduce_incomplete_max_output_tokens_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
    stage_case: StageCase,
) -> None:
    async def _raise_incomplete_response(**_kwargs: Any) -> Any:
        response = _incomplete_response()
        openai_client._raise_for_incomplete_response(response)
        return response

    _patch_stage_module(monkeypatch, stage_case, _raise_incomplete_response)

    result = await stage_case.invoke()

    assert result["review"]["status"] in ("degraded", "fallback")
    assert result["analysis_runtime"]["status"] in ("degraded", "fallback")
    assert result["analysis_runtime"]["error_code"] == "MODEL_RUNTIME_MISCONFIG"
    assert result["analysis_runtime"]["failure_bucket"] == "incomplete_response"
    assert result["analysis_runtime"]["response_status"] == "incomplete"
    assert result["analysis_runtime"]["incomplete_reason"] == "max_output_tokens"
    assert "max_output_tokens" in result["analysis_runtime"]["error_detail"]
