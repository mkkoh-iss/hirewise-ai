"""Strict shared-schema contract tests for additive hardening."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from shared.schemas import (
    AgentOutputEnvelope,
    AnalysisRuntime,
    EscalationDecision,
    FairnessAudit,
    FinalDecisionRecord,
    MatchingRequest,
    ScreeningResult,
)


def test_matching_request_rejects_unknown_nested_fields() -> None:
    with pytest.raises(ValidationError):
        MatchingRequest.model_validate(
            {
                "job_description": {
                    "title": "Backend Engineer",
                    "description": "Python services",
                    "mandatory_skills": ["Python"],
                    "unexpected": "nope",
                },
                "resume": {
                    "candidate_id": "cand_strict_contract",
                    "content": "Python engineer",
                    "skills": ["Python"],
                    "experience_years": 5,
                },
            }
        )


def test_screening_result_preserves_reasoning_trace_and_normalizes_action() -> None:
    result = ScreeningResult.model_validate(
        {
            "candidate_id": "cand_reasoning_trace",
            "job_id": "job_abc123def456ghi789jkl0",
            "action": "accept",
            "score": 88.0,
            "confidence": 0.91,
            "explanation": "Strong match.",
            "reasoning_trace": {
                "matching": {"skills": ["Python"]},
                "fairness_review": {"fairness_audit": {"flags": []}},
            },
            "should_escalate": False,
        }
    )

    assert result.action == "ACCEPT"
    assert result.reasoning_trace["matching"]["skills"] == ["Python"]


def test_agent_output_envelope_and_runtime_sync_version_metadata() -> None:
    runtime = AnalysisRuntime.model_validate(
        {
            "model": "gpt-5.4-2026-03-05",
            "reasoning_effort": "none",
            "provider": "openai",
            "latency_ms": 12,
            "status": "ok",
            "started_at": "2026-03-08T00:00:00+00:00",
            "completed_at": "2026-03-08T00:00:01+00:00",
        }
    )
    assert runtime.model_version == runtime.model

    envelope = AgentOutputEnvelope.model_validate(
        {
            "workflow_id": "wf-001",
            "candidate_id": "cand-001",
            "stage_name": "matching",
            "agent_name": "Matching Specialist",
            "canonical_status": "COMPLETED",
            "score": 84.0,
            "confidence": 0.88,
            "reason_codes": ["LOW_EVIDENCE_CONFIDENCE"],
            "flags": ["Experience duration could not be reliably inferred"],
            "structured_output": {"score": 84.0},
            "detailed_remarks": "Matching review completed.",
            "model_version": runtime.model_version,
            "persona_version": "matching_v1",
            "started_at": runtime.started_at,
            "completed_at": runtime.completed_at,
        }
    )
    assert envelope.canonical_status == "completed"


def test_fairness_audit_rejects_invalid_risk_and_normalizes_recommendation() -> None:
    with pytest.raises(ValidationError):
        FairnessAudit.model_validate(
            {
                "is_fair": True,
                "flags": [],
                "bias_detected": False,
                "recommendation": "accept",
                "fairness_risk": "mystery",
            }
        )

    normalized = FairnessAudit.model_validate(
        {
            "is_fair": False,
            "flags": ["needs-human-review"],
            "bias_detected": True,
            "recommendation": "reject",
            "fairness_risk": "critical",
        }
    )
    assert normalized.recommendation == "REJECT"
    assert normalized.fairness_risk == "CRITICAL"
    assert normalized.risk_level == "CRITICAL"
    assert normalized.needs_review is True
    assert normalized.fairness_risk_score == pytest.approx(100.0)


def test_fairness_audit_derives_numeric_risk_score_without_breaking_category() -> None:
    normalized = FairnessAudit.model_validate(
        {
            "is_fair": True,
            "flags": [],
            "bias_detected": False,
            "recommendation": "accept",
            "fairness_risk": "medium",
            "fairness_penalty_points": 6,
            "needs_review": False,
        }
    )

    assert normalized.recommendation == "ACCEPT"
    assert normalized.fairness_risk == "MEDIUM"
    assert normalized.risk_level == "MEDIUM"
    assert normalized.fairness_risk_score == pytest.approx(50.0)


def test_fairness_audit_does_not_inflate_single_penalty_point_to_critical_risk() -> None:
    normalized = FairnessAudit.model_validate(
        {
            "is_fair": True,
            "flags": [],
            "bias_detected": False,
            "recommendation": "accept",
            "fairness_risk": "low",
            "fairness_penalty_points": 1,
            "needs_review": False,
        }
    )

    assert normalized.recommendation == "ACCEPT"
    assert normalized.fairness_risk == "LOW"
    assert normalized.risk_level == "LOW"
    assert normalized.fairness_risk_score == pytest.approx(20.0)


def test_fairness_audit_derives_structured_protected_attributes_from_flags() -> None:
    normalized = FairnessAudit.model_validate(
        {
            "is_fair": False,
            "flags": [
                "Potential reference to protected criterion: age",
                "Potential educational prestige bias detected",
                "Counterfactual invariance risk: gendered pronouns appear in decision-influencing text",
            ],
            "bias_detected": True,
            "recommendation": "escalate",
            "fairness_risk": "high",
        }
    )

    assert normalized.detected_protected_attributes == [
        "age",
        "educational_prestige",
        "gender",
    ]


def test_final_decision_record_normalizes_action_and_rejects_unknown_fields() -> None:
    record = FinalDecisionRecord.model_validate(
        {
            "review_id": 1,
            "screening_id": 2,
            "job_id": 3,
            "candidate_id": "cand_final_contract",
            "final_action": "escalate",
            "final_reason": "Needs review",
            "final_summary": "Escalated for manual follow-up",
            "decided_by_user_id": 4,
            "created_at": "2026-03-06T00:00:00+00:00",
        }
    )
    assert record.final_action == "ESCALATE"

    with pytest.raises(ValidationError):
        FinalDecisionRecord.model_validate(
            {
                "review_id": 1,
                "screening_id": 2,
                "job_id": 3,
                "candidate_id": "cand_final_contract",
                "final_action": "ACCEPT",
                "final_reason": "Strong fit",
                "final_summary": "Approved",
                "decided_by_user_id": 4,
                "created_at": "2026-03-06T00:00:00+00:00",
                "unexpected": True,
            }
        )


def test_escalation_decision_derives_category_and_sla() -> None:
    decision = EscalationDecision.model_validate(
        {
            "action": "escalate",
            "confidence": 0.61,
            "reason": "Fairness review requires a human decision.",
            "reason_code": "fairness_review_required",
            "decision_path": ["fairness_auto_escalate"],
            "fairness_signal_available": True,
            "evidence_signal_available": False,
        }
    )

    assert decision.action == "ESCALATE"
    assert decision.reason_code == "FAIRNESS_REVIEW_REQUIRED"
    assert decision.category == "FAIRNESS"
    assert decision.fairness_routing_reason == "FAIRNESS_REVIEW_REQUIRED"
    assert decision.evidence_status == "MISSING"
    assert decision.sla.target_minutes == 120
    assert decision.sla.queue_tier == "PRIORITY"
