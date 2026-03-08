"""Contract validation tests for orchestrator agentic normalization."""
from __future__ import annotations

import pytest

from services.orchestrator import agentic


def test_matching_flat_payload_is_normalized_to_matching_score():
    data: dict[str, object] = {"workflow_id": "wf-123", "candidate_id": "cand-123"}
    output = {
        "score": 81.5,
        "score_components": {"skills_mandatory": {"score": 0.7, "weight": 0.6}},
        "missing_skills": {"mandatory": [], "preferred": ["docker"]},
        "reasoning": "Strong alignment on mandatory skills.",
        "matched_skills": {"python": "mandatory"},
        "evidence": ["Python listed in resume and profile."],
        "review": {
            "persona_role": "Matching",
            "persona_version": "matching_v1",
            "summary": "Matching review completed.",
            "detailed_remarks": "Matching review completed.",
            "strengths": ["Strong mandatory alignment"],
            "weaknesses": [],
            "risks": [],
            "ambiguities": [],
            "evidence_refs": ["resume"],
            "confidence": 0.81,
        },
        "analysis_runtime": {
            "model": "gpt-5.4-2026-03-05",
            "reasoning_effort": "none",
            "provider": "openai",
            "latency_ms": 15,
            "status": "ok",
            "started_at": "2026-03-08T00:00:00+00:00",
            "completed_at": "2026-03-08T00:00:01+00:00",
        },
    }

    normalized = agentic._update_data("matching", output, data)

    assert "matching_score" in normalized
    assert data["matching_score"]["score"] == pytest.approx(81.5)
    assert data["matching_score"]["evidence"]
    envelope = normalized["agent_output_envelope"]
    assert envelope["workflow_id"] == "wf-123"
    assert envelope["candidate_id"] == "cand-123"
    assert envelope["stage_name"] == "matching"
    assert envelope["model_version"] == "gpt-5.4-2026-03-05"
    assert envelope["persona_version"] == "matching_v1"
    assert envelope["canonical_status"] == "completed"
    assert data["agent_output_envelopes"]["matching"]["structured_output"]["score"] == pytest.approx(81.5)


def test_matching_payload_missing_evidence_raises_contract_error():
    data: dict[str, object] = {}
    output = {
        "matching_score": {
            "score": 70.0,
            "score_components": {},
            "missing_skills": {"mandatory": [], "preferred": []},
            "reasoning": "Borderline fit.",
            "matched_skills": {},
            "evidence": [],
        },
        "review": {
            "summary": "Matching review completed.",
            "detailed_remarks": "Matching review completed.",
            "strengths": [],
            "weaknesses": ["Evidence missing"],
            "risks": ["Manual review required"],
            "ambiguities": [],
            "evidence_refs": ["resume"],
            "confidence": 0.4,
        },
    }

    with pytest.raises(agentic.DownstreamContractError, match="missing evidence"):
        agentic._update_data("matching", output, data)


def test_escalation_missing_confidence_raises_contract_error():
    data: dict[str, object] = {}
    output = {
        "escalation_decision": {
            "action": "ACCEPT",
            "reason": "All checks passed.",
        },
        "review": {
            "summary": "Escalation review completed.",
            "detailed_remarks": "Escalation review completed.",
            "strengths": [],
            "weaknesses": [],
            "risks": [],
            "ambiguities": [],
            "evidence_refs": [],
            "confidence": 0.7,
        },
    }

    with pytest.raises(agentic.DownstreamContractError, match="confidence"):
        agentic._update_data("escalation", output, data)


def test_escalation_optional_reason_code_and_path_are_normalized():
    data: dict[str, object] = {"workflow_id": "wf-234", "candidate_id": "cand-234"}
    output = {
        "escalation_decision": {
            "action": "escalate",
            "confidence": 78,
            "reason": "Fairness review requires manual decision",
            "reason_code": "fairness_review_required",
            "decision_path": ["fairness_gate", "fairness_escalate"],
        },
        "review": {
            "summary": "Escalation review completed.",
            "detailed_remarks": "Escalation review completed.",
            "strengths": [],
            "weaknesses": [],
            "risks": [],
            "ambiguities": [],
            "evidence_refs": [],
            "confidence": 0.78,
        },
    }

    normalized = agentic._update_data("escalation", output, data)
    decision = normalized["escalation_decision"]
    assert decision["action"] == "ESCALATE"
    assert decision["confidence"] == pytest.approx(0.78)
    assert decision["reason_code"] == "FAIRNESS_REVIEW_REQUIRED"
    assert decision["decision_path"] == ["fairness_gate", "fairness_escalate"]
    assert decision["category"] == "FAIRNESS"
    assert decision["sla"]["target_minutes"] == 120
    assert decision["sla"]["queue_tier"] == "PRIORITY"
    envelope = normalized["agent_output_envelope"]
    assert envelope["reason_codes"] == ["FAIRNESS_REVIEW_REQUIRED", "FAIRNESS_GATE", "FAIRNESS_ESCALATE"]
    assert envelope["persona_version"] == "escalation_v1"
