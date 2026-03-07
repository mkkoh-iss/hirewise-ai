"""Strict shared-schema contract tests for additive hardening."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from shared.schemas import FairnessAudit, FinalDecisionRecord, MatchingRequest, ScreeningResult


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
