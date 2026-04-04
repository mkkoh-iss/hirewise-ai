"""Deterministic explanation and escalation contract tests.

These tests replace the old live-LLM hallucination suite with local coverage
for the behavior that matters: evidence alignment, fairness routing, and safe
degraded fallbacks.
"""
from __future__ import annotations

import pytest

import services.escalation.agent as escalation_agent_module
import services.explanation.agent as explanation_agent_module
from services.escalation.agent import EscalationAgent
from services.explanation.agent import ExplanationAgent
from shared.openai_client import OpenAIRuntimeError


def _fake_model_response(payload: dict[str, object]) -> object:
    return type("FakeResponse", (), {"output_text": payload})()


@pytest.mark.asyncio
async def test_explanation_uses_structured_model_output(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ExplanationAgent()

    async def _create_model_response(**_: object) -> object:
        return _fake_model_response(
            {
                "summary": "Candidate meets the core backend requirements with clear evidence.",
                "detailed_explanation": "Python and FastAPI experience align with the role. Evidence is specific and consistent.",
                "key_points": ["Python APIs delivered", "FastAPI experience shown"],
                "evidence_citations": ["matching_score.reasoning"],
                "review": {
                    "summary": "Explanation is evidence aligned.",
                    "detailed_remarks": "The narrative stays within the upstream facts.",
                    "strengths": ["Clear evidence chain"],
                    "weaknesses": [],
                    "risks": [],
                    "tradeoffs": [],
                    "ambiguities": [],
                    "evidence_refs": ["matching_score.reasoning"],
                    "recommendation": "ACCEPT",
                    "rationale": "The explanation mirrors the structured evidence.",
                    "unresolved_concerns": [],
                    "confidence": 0.91,
                },
            }
        )

    monkeypatch.setattr(explanation_agent_module, "require_openai_client", lambda: object())
    monkeypatch.setattr(explanation_agent_module, "create_model_response", _create_model_response)
    monkeypatch.setattr(
        explanation_agent_module,
        "extract_response_text",
        lambda response: response.output_text,
    )
    monkeypatch.setattr(
        explanation_agent_module,
        "safe_json_loads",
        lambda payload: payload,
    )

    result = await agent.execute(
        {
            "matching_score": {
                "score": 88.0,
                "reasoning": "Strong Python and FastAPI alignment.",
                "matched_skills": {"python": "mandatory", "fastapi": "mandatory"},
                "evidence": ["5 years backend delivery"],
            },
            "fairness_audit": {
                "recommendation": "ACCEPT",
                "fairness_risk": "LOW",
                "flags": [],
                "bias_detected": False,
            },
            "candidate_profile": {
                "skills": ["python", "fastapi"],
                "experience_summary": "Backend engineer",
            },
        }
    )

    assert result["analysis_runtime"]["status"] == "ok"
    assert result["review"]["status"] == "ok"
    assert result["explanation"]["summary"] == "Candidate meets the core backend requirements with clear evidence."
    assert result["explanation"]["key_points"] == ["Python APIs delivered", "FastAPI experience shown"]


@pytest.mark.asyncio
async def test_explanation_degrades_safely_on_model_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ExplanationAgent()

    async def _raise_model_failure(**_: object) -> object:
        raise OpenAIRuntimeError("MODEL_UNAVAILABLE", "model unavailable")

    monkeypatch.setattr(explanation_agent_module, "require_openai_client", lambda: object())
    monkeypatch.setattr(explanation_agent_module, "create_model_response", _raise_model_failure)

    result = await agent.execute(
        {
            "matching_score": {"score": 15.0, "reasoning": "Poor match", "matched_skills": {}, "evidence": []},
            "fairness_audit": {"recommendation": "REJECT", "fairness_risk": "LOW", "flags": []},
            "candidate_profile": {"skills": [], "experience_summary": "Different domain"},
        }
    )

    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["review"]["status"] == "degraded"
    assert result["review"]["recommendation"] == "ESCALATE"
    assert "Manual review required" in result["explanation"]["summary"]
    assert result["explanation"]["key_points"] == ["Explanation model degraded"]


@pytest.mark.asyncio
async def test_escalation_rejects_clear_low_score_with_blocking_gaps(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = EscalationAgent()

    async def _gpt_reject(**_: object) -> dict[str, object]:
        return {
            "action": "REJECT",
            "confidence": 0.91,
            "reason": "Mandatory skills are missing.",
            "reason_code": "LOW_MATCH",
            "decision_path": ["gpt_low_score"],
            "review": {},
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _gpt_reject)

    result = await agent.execute(
        {
            "matching_score": {
                "score": 22.0,
                "confidence": 0.91,
                "matched_skills": {"docker": "preferred"},
                "missing_skills": {"mandatory": ["python", "fastapi"], "preferred": []},
                "evidence": ["Only preferred tooling overlap"],
            },
            "fairness_audit": {
                "fairness_risk": "LOW",
                "bias_detected": False,
                "recommendation": "REJECT",
                "flags": [],
            },
        }
    )

    decision = result["escalation_decision"]
    assert decision["action"] == "REJECT"
    assert decision["reason_code"] in {"LOW_MATCH", "SPEC_POLICY_REJECT"}
    assert "python" in decision["blocking_mandatory_gaps"]
    assert decision["fairness_hard_gate_applied"] is False


@pytest.mark.asyncio
async def test_escalation_escalates_when_evidence_is_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = EscalationAgent()

    async def _gpt_accept(**_: object) -> dict[str, object]:
        return {
            "action": "ACCEPT",
            "confidence": 0.82,
            "reason": "Looks acceptable.",
            "reason_code": "GPT_ACCEPT",
            "decision_path": ["gpt_accept"],
            "review": {},
        }

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _gpt_accept)

    result = await agent.execute(
        {
            "matching_score": {
                "score": 68.0,
                "confidence": 0.82,
                "matched_skills": {"python": "mandatory"},
                "missing_skills": {"mandatory": [], "preferred": ["docker"]},
                "evidence": [],
            },
            "fairness_audit": {
                "fairness_risk": "LOW",
                "bias_detected": False,
                "recommendation": "ESCALATE",
                "flags": [],
            },
        }
    )

    decision = result["escalation_decision"]
    assert decision["action"] == "ESCALATE"
    assert decision["reason_code"] in {"INSUFFICIENT_EVIDENCE", "EVIDENCE_SIGNAL_MISSING"}
    assert decision["evidence_status"] != "sufficient"


@pytest.mark.asyncio
async def test_escalation_fairness_hard_gate_forces_manual_review() -> None:
    agent = EscalationAgent()

    result = await agent.execute(
        {
            "matching_score": {
                "score": 92.0,
                "confidence": 0.95,
                "matched_skills": {"python": "mandatory"},
                "missing_skills": {"mandatory": [], "preferred": []},
                "evidence": ["Strong backend evidence"],
            },
            "fairness_audit": {
                "fairness_risk": "HIGH",
                "bias_detected": True,
                "recommendation": "ESCALATE",
                "flags": ["Potential age discrimination detected"],
            },
        }
    )

    decision = result["escalation_decision"]
    assert decision["action"] == "ESCALATE"
    assert decision["fairness_hard_gate_applied"] is True
    assert decision["reason_code"] == "FAIRNESS_HIGH_MANDATORY"
    assert "fairness risk is HIGH" in decision["reason"]
    assert decision["fairness_routing_reason"] == "FAIRNESS_HIGH_MANDATORY"


@pytest.mark.asyncio
async def test_escalation_degrades_to_manual_review_without_upstream_signal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = EscalationAgent()

    async def _raise_model_failure(**_: object) -> dict[str, object]:
        raise OpenAIRuntimeError("MODEL_UNAVAILABLE", "model unavailable")

    monkeypatch.setattr(agent, "_arbitrate_with_gpt", _raise_model_failure)

    result = await agent.execute(
        {
            "matching_score": {
                "score": 0.0,
                "confidence": 0.0,
                "matched_skills": {},
                "missing_skills": {},
                "evidence": [],
            },
            "fairness_audit": {},
        }
    )

    decision = result["escalation_decision"]
    assert result["analysis_runtime"]["status"] == "degraded"
    assert result["review"]["status"] == "degraded"
    assert decision["action"] == "ESCALATE"
    assert decision["reason_code"] == "MODEL_STAGE_DEGRADED"
    assert "manual review" in decision["reason"].lower()
