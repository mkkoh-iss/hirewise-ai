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
    ScoreRevisionRecordV2,
)


def _base_trace_kwargs():
    return {
        "model_version": "gpt-5.2-2025-12-11",
        "reasoning_effort": "xhigh",
        "rounds": [
            DeliberationRoundMeta(round_index=1, phase="initial_analysis", started_at="t1", ended_at="t2", status="COMPLETED"),
            DeliberationRoundMeta(round_index=2, phase="challenge_rebuttal", started_at="t3", ended_at="t4", status="COMPLETED"),
            DeliberationRoundMeta(round_index=3, phase="score_revision", started_at="t5", ended_at="t6", status="COMPLETED"),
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
                score=0.6,
                confidence=0.7,
                rationale="reason",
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
        "score_revisions": [
            ScoreRevisionRecordV2(
                revision_id="rev1",
                round_index=3,
                agent="matching",
                previous_score=0.6,
                new_score=0.62,
                previous_confidence=0.7,
                new_confidence=0.73,
                revision_reason="incorporated rebuttal",
                evidence_refs=["claim-1"],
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
