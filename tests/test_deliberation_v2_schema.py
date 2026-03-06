from __future__ import annotations

import pytest
from pydantic import ValidationError

from shared.schemas import (
    AgentAssessmentV2,
    ChallengeRecordV2,
    ConsensusRecordV2,
    DeliberationRoundMeta,
    DeliberationTraceV2,
    DisagreementRecordV2,
    RebuttalRecordV2,
    RecommendationRevisionRecordV2,
)


def _base_trace_kwargs():
    return {
        "model_version": "gpt-5.4-2026-03-05",
        "reasoning_effort": "xhigh",
        "rounds": [
            DeliberationRoundMeta(round_index=1, phase="initial_analysis", started_at="t1", ended_at="t2", status="COMPLETED"),
            DeliberationRoundMeta(round_index=2, phase="challenge_rebuttal", started_at="t3", ended_at="t4", status="COMPLETED"),
            DeliberationRoundMeta(round_index=3, phase="recommendation_revision", started_at="t5", ended_at="t6", status="COMPLETED"),
        ],
        "agent_assessments": [
            AgentAssessmentV2(
                assessment_id="a1",
                agent="matching",
                role="Matching Specialist",
                strengths=["s1"],
                weaknesses=["w1"],
                risks=["r1"],
                tradeoffs=["t1"],
                ambiguities=["u1"],
                evidence_refs=["claim-1"],
                recommendation="ESCALATE",
                remarks_summary="Borderline candidate with mixed signals",
                rationale="reason",
                unresolved_concerns=["concern1"],
            )
        ],
        "challenges": [
            ChallengeRecordV2(
                challenge_id="c1",
                round_index=2,
                challenger_agent="fairness",
                target_agent="matching",
                target_assessment_id="a1",
                challenge_type="EVIDENCE_GAP",
                severity="NORMAL",
                challenge_text="need more evidence",
                evidence_refs=["claim-1"],
            )
        ],
        "rebuttals": [
            RebuttalRecordV2(
                rebuttal_id="r1",
                round_index=2,
                challenge_id="c1",
                rebutting_agent="matching",
                rebuttal_text="additional evidence",
                resolution="RESOLVED",
                evidence_refs=["claim-1"],
            )
        ],
        "recommendation_revisions": [
            RecommendationRevisionRecordV2(
                revision_id="rev1",
                round_index=3,
                agent="matching",
                previous_recommendation="ESCALATE",
                new_recommendation="ESCALATE",
                revision_reason="incorporated rebuttal",
                evidence_refs=["claim-1"],
                key_factors=["rebuttal evidence was compelling"],
                challenges_accepted=["c1"],
                challenges_rejected=[],
            )
        ],
        "disagreements": [
            DisagreementRecordV2(
                disagreement_id="d1",
                summary="minor disagreement",
                agents=["fairness", "matching"],
                severity="NORMAL",
                unresolved=False,
            )
        ],
        "consensus": ConsensusRecordV2(
            decision="ESCALATE",
            confidence=0.7,
            consensus_summary="consensus summary",
            supporting_assessment_ids=["a1"],
            unresolved_disagreement_ids=["d1"],
            justification_refs=["claim-1"],
            accept_justification=None,
            reject_justification=None,
            escalate_justification="Unresolved tensions require human review",
            resolved_disagreements=["d1"],
            persistent_tensions=[],
        ),
    }


def test_deliberation_trace_v2_valid_references():
    trace = DeliberationTraceV2(**_base_trace_kwargs())
    assert trace.consensus is not None
    assert trace.consensus.supporting_assessment_ids == ["a1"]


def test_deliberation_trace_v2_rejects_unknown_challenge_reference():
    kwargs = _base_trace_kwargs()
    kwargs["rebuttals"] = [
        RebuttalRecordV2(
            rebuttal_id="r1",
            round_index=2,
            challenge_id="unknown",
            rebutting_agent="matching",
            rebuttal_text="text",
            resolution="UNRESOLVED",
            evidence_refs=[],
        )
    ]
    with pytest.raises(ValidationError):
        DeliberationTraceV2(**kwargs)


def test_deliberation_trace_v2_rejects_unknown_supporting_assessment():
    kwargs = _base_trace_kwargs()
    kwargs["consensus"] = ConsensusRecordV2(
        decision="ESCALATE",
        confidence=0.7,
        consensus_summary="consensus summary",
        supporting_assessment_ids=["missing"],
        unresolved_disagreement_ids=["d1"],
        justification_refs=["claim-1"],
    )
    with pytest.raises(ValidationError):
        DeliberationTraceV2(**kwargs)


def test_assessment_unresolved_concerns_default():
    a = AgentAssessmentV2(
        assessment_id="a-uc",
        agent="fairness",
        role="Fairness Auditor",
        strengths=["s"],
        weaknesses=["w"],
        risks=[],
        tradeoffs=[],
        ambiguities=[],
        evidence_refs=[],
        recommendation="ACCEPT",
        remarks_summary="Fair evaluation",
        rationale="r",
    )
    assert a.unresolved_concerns == []


def test_assessment_unresolved_concerns_populated():
    a = AgentAssessmentV2(
        assessment_id="a-uc2",
        agent="fairness",
        role="Fairness Auditor",
        strengths=["s"],
        weaknesses=["w"],
        risks=[],
        tradeoffs=[],
        ambiguities=[],
        evidence_refs=[],
        recommendation="ESCALATE",
        remarks_summary="Potential bias detected",
        rationale="r",
        unresolved_concerns=["gender keyword bias", "age proxy detected"],
    )
    assert len(a.unresolved_concerns) == 2


def test_recommendation_revision_traceability_fields():
    rev = RecommendationRevisionRecordV2(
        revision_id="rev-trace",
        round_index=3,
        agent="matching",
        previous_recommendation="ESCALATE",
        new_recommendation="ACCEPT",
        revision_reason="accepted evidence from challenge",
        evidence_refs=[],
        key_factors=["strong rebuttal evidence", "domain expertise"],
        challenges_accepted=["c1", "c2"],
        challenges_rejected=["c3"],
    )
    assert len(rev.key_factors) == 2
    assert rev.challenges_accepted == ["c1", "c2"]
    assert rev.challenges_rejected == ["c3"]


def test_recommendation_revision_traceability_defaults():
    rev = RecommendationRevisionRecordV2(
        revision_id="rev-def",
        round_index=3,
        agent="matching",
        previous_recommendation="ESCALATE",
        new_recommendation="ESCALATE",
        revision_reason="no change warranted",
        evidence_refs=[],
    )
    assert rev.key_factors == []
    assert rev.challenges_accepted == []
    assert rev.challenges_rejected == []


def test_consensus_justification_fields():
    c = ConsensusRecordV2(
        decision="ACCEPT",
        confidence=0.85,
        consensus_summary="Strong consensus for acceptance",
        supporting_assessment_ids=[],
        unresolved_disagreement_ids=[],
        justification_refs=[],
        accept_justification="Candidate meets all mandatory requirements with strong evidence",
        reject_justification=None,
        escalate_justification=None,
        resolved_disagreements=["Initial fairness concern resolved after rebuttal"],
        persistent_tensions=["Slight experience gap in cloud architecture"],
    )
    assert c.accept_justification is not None
    assert c.reject_justification is None
    assert len(c.resolved_disagreements) == 1
    assert len(c.persistent_tensions) == 1


def test_consensus_justification_defaults():
    c = ConsensusRecordV2(
        decision="REJECT",
        confidence=0.9,
        consensus_summary="Reject due to missing critical skills",
        supporting_assessment_ids=[],
        unresolved_disagreement_ids=[],
        justification_refs=[],
    )
    assert c.accept_justification is None
    assert c.reject_justification is None
    assert c.escalate_justification is None
    assert c.resolved_disagreements == []
    assert c.persistent_tensions == []
