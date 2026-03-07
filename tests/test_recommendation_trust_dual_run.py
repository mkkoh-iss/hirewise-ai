from __future__ import annotations

from typing import Any, Dict

import pytest

import services.orchestrator.recommendation_trust as rt


def _screening_result() -> Dict[str, Any]:
    review = {
        "summary": "ok",
        "detailed_remarks": "ok",
        "domain_lens": "test",
        "strengths": [],
        "weaknesses": [],
        "risks": [],
        "tradeoffs": [],
        "ambiguities": [],
        "evidence_refs": [],
        "confidence": 0.8,
        "recommendation": "ACCEPT",
        "rationale": "ok",
        "unresolved_concerns": [],
    }
    return {
        "job_id": "10",
        "candidate_id": "cand-1",
        "score": 82.0,
        "reasoning_trace": {
            "job_requirement_review": {"structured_job_requirements": {"mandatory_skills": ["python"]}, "review": dict(review, summary="jr")},
            "resume_analysis_review": {"candidate_profile": {"skills": ["python"]}, "review": dict(review, summary="rr")},
            "matching_review": {"matching_score": {"score": 82.0}, "review": dict(review, summary="mr")},
            "fairness_review": {"fairness_audit": {"fairness_risk": "LOW", "fairness_penalty_points": 0}, "review": dict(review, summary="fr")},
            "explanation_review": {"explanation": {"summary": "Strong fit"}, "review": dict(review, summary="er")},
        },
    }


def _package(*, decision: str = "ACCEPT", confidence: float = 0.88) -> Dict[str, Any]:
    deliberation_v3 = {
        "model_version": "gpt-5.4-2026-03-05",
        "reasoning_effort": "xhigh",
        "rounds": [
            {"round_index": 1, "phase": "initial_analysis", "started_at": "t1", "ended_at": "t2", "status": "COMPLETED"},
            {"round_index": 2, "phase": "challenge_round_1", "started_at": "t3", "ended_at": "t4", "status": "COMPLETED"},
            {"round_index": 3, "phase": "rebuttal_and_revision", "started_at": "t5", "ended_at": "t6", "status": "COMPLETED"},
            {"round_index": 4, "phase": "conflict_resolution", "started_at": "t7", "ended_at": "t8", "status": "COMPLETED"},
            {"round_index": 5, "phase": "consensus", "started_at": "t9", "ended_at": "t10", "status": "COMPLETED"},
        ],
        "council_assessments": [
            {"assessment_id": "a1", "agent": "job_requirement", "role": "Job Requirement", "phase": "initial_analysis", "domain_lens": "requirements", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-1"], "recommendation": decision, "score_snapshot": 82.0, "confidence_snapshot": confidence, "remarks_summary": "Requirements review.", "rationale": "Requirements support the package.", "unresolved_concerns": []},
            {"assessment_id": "a2", "agent": "resume_analysis", "role": "Resume Analysis", "phase": "initial_analysis", "domain_lens": "resume", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-2"], "recommendation": decision, "score_snapshot": 82.0, "confidence_snapshot": confidence, "remarks_summary": "Resume review.", "rationale": "Resume supports the package.", "unresolved_concerns": []},
            {"assessment_id": "a3", "agent": "matching", "role": "Matching", "phase": "initial_analysis", "domain_lens": "matching", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-3"], "recommendation": decision, "score_snapshot": 82.0, "confidence_snapshot": confidence, "remarks_summary": "Matching review.", "rationale": "Matching supports the package.", "unresolved_concerns": []},
            {"assessment_id": "a4", "agent": "fairness", "role": "Fairness", "phase": "initial_analysis", "domain_lens": "fairness", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-4"], "recommendation": decision, "score_snapshot": 82.0, "confidence_snapshot": confidence, "remarks_summary": "Fairness review.", "rationale": "Fairness supports the package.", "unresolved_concerns": []},
            {"assessment_id": "a5", "agent": "explanation", "role": "Explanation", "phase": "initial_analysis", "domain_lens": "explanation", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-5"], "recommendation": decision, "score_snapshot": 82.0, "confidence_snapshot": confidence, "remarks_summary": "Explanation review.", "rationale": "Explanation supports the package.", "unresolved_concerns": []},
            {"assessment_id": "a6", "agent": "escalation", "role": "Escalation", "phase": "initial_analysis", "domain_lens": "routing", "strengths": [], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-6"], "recommendation": decision, "score_snapshot": 82.0, "confidence_snapshot": confidence, "remarks_summary": "Escalation review.", "rationale": "Routing supports the package.", "unresolved_concerns": []},
        ],
        "challenges": [],
        "rebuttals": [],
        "recommendation_revisions": [],
        "conflicts": [],
        "consensus": {"decision": decision, "confidence": confidence, "consensus_summary": "Consensus reached.", "agreement_points": [], "supporting_assessment_ids": ["a1", "a2", "a3", "a4", "a5", "a6"], "unresolved_conflict_ids": [], "justification_refs": [], "accept_justification": None, "reject_justification": None, "escalate_justification": None, "persistent_tensions": [], "next_step": "Proceed."},
        "timeline_cursor": None,
        "shadow_comparison": {},
    }
    return {
        "package_id": "pkg-1",
        "job_id": 10,
        "candidate_id": "cand-1",
        "stage": "APPLICATION",
        "decision": decision,
        "council_recommendation": decision,
        "council_confidence": confidence,
        "score_components": {"merit_score": 82.0, "fairness_penalty_points": 0.0, "adjusted_score": 82.0, "confidence_score": confidence},
        "evidence_ledger": [],
        "unknowns": [],
        "counterfactuals": {
            "requirement_removal": "text",
            "learnability_assumption": "text",
            "role_emphasis_shift": "text",
        },
        "fairness_flags": [],
        "override_hints": [],
        "decision_summary": {
            "paragraph": f"Decision {decision} is supported by deliberation.",
            "claim_refs": [],
            "unknown_refs": [],
            "fairness_refs": [],
            "policy_ref": "verifier-audit",
            "summary_source": "derived_model",
            "generated_at": "2026-03-01T00:00:00+00:00",
        },
        "deliberation_v2": {
            "model_version": "gpt-5.4-2026-03-05",
            "reasoning_effort": "xhigh",
            "rounds": [
                {"round_index": 1, "phase": "initial_analysis", "started_at": "t1", "ended_at": "t2", "status": "COMPLETED"},
                {"round_index": 2, "phase": "challenge_rebuttal", "started_at": "t3", "ended_at": "t4", "status": "COMPLETED"},
                {"round_index": 3, "phase": "recommendation_revision", "started_at": "t5", "ended_at": "t6", "status": "COMPLETED"},
            ],
            "agent_assessments": [],
            "challenges": [],
            "rebuttals": [],
            "recommendation_revisions": [],
            "disagreements": [],
            "consensus": {"decision": decision, "confidence": confidence, "consensus_summary": "Consensus reached.", "supporting_assessment_ids": [], "unresolved_disagreement_ids": [], "justification_refs": []},
            "timeline_cursor": None,
            "shadow_comparison": {},
        },
        "deliberation_v3": deliberation_v3,
        "verifier_refs": ["evt-audit-1"],
        "timeline_events": [],
        "created_at": "2026-03-01T00:00:00+00:00",
    }


async def _fake_get_json(_url: str, **_kwargs) -> Dict[str, Any]:
    return {}


@pytest.mark.asyncio
async def test_bridge_uses_stream_and_forwards_events(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DELIBERATION_V2_STREAM_ENABLED", "true")

    streamed_events: list[dict[str, Any]] = []

    async def _fake_post_json(url: str, payload: Dict[str, Any], **_kwargs) -> Dict[str, Any]:
        if url == rt.ESCALATION_URL:
            return {
                "escalation_decision": {
                    "action": "ACCEPT",
                    "confidence": 0.88,
                    "reason": "Strong fit.",
                    "reason_code": "READY",
                    "decision_path": ["council_accept"],
                }
            }
        raise AssertionError(f"unexpected url {url}")

    async def _on_event(event: Dict[str, Any]) -> None:
        streamed_events.append(dict(event))

    async def _fake_post_sse_stream(url: str, payload: Dict[str, Any], *, event_callback, **_kwargs) -> Dict[str, Any]:
        assert url == rt.SSE_EVALUATE_V2_STREAM_URL
        await event_callback({"event_type": "round_started", "phase": "initial_analysis", "payload": {"round_index": 1}})
        return {"package": _package(decision="ACCEPT"), "audit_event": {"event_id": "evt-audit-1"}}

    verification = await rt.evaluate_and_verify_screening_recommendation(
        screening_id=102,
        job={"id": 10, "title": "Backend"},
        candidate={"candidate_id": "cand-1", "extracted_text": "Python backend engineer"},
        screening_result=_screening_result(),
        get_json=_fake_get_json,
        post_json=_fake_post_json,
        post_sse_stream=_fake_post_sse_stream,
        stream_event_callback=_on_event,
    )

    assert verification.trusted is True
    assert streamed_events
    assert streamed_events[0]["event_type"] == "round_started"
    assert verification.package["final_action"] == "ACCEPT"
    assert verification.package["verifier_refs"] == ["evt-audit-1"]


@pytest.mark.asyncio
async def test_bridge_forces_untrusted_when_package_is_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DELIBERATION_V2_STREAM_ENABLED", "false")

    async def _fake_post_json(url: str, payload: Dict[str, Any], **_kwargs) -> Dict[str, Any]:
        if url == rt.SSE_EVALUATE_V2_URL:
            broken = _package(decision="ACCEPT")
            broken.pop("deliberation_v2")
            return {"package": broken, "audit_event": {"event_id": "evt-audit-1"}}
        raise AssertionError(f"unexpected url {url}")

    verification = await rt.evaluate_and_verify_screening_recommendation(
        screening_id=101,
        job={"id": 10, "title": "Backend"},
        candidate={"candidate_id": "cand-1", "extracted_text": "Python backend engineer"},
        screening_result=_screening_result(),
        get_json=_fake_get_json,
        post_json=_fake_post_json,
    )

    assert verification.trusted is False
    assert verification.verification_status == rt.RECOMMENDATION_STATUS_UNTRUSTED
    assert "deliberation_v2 is required" in verification.errors
    assert verification.package["decision"] == "ESCALATE"
