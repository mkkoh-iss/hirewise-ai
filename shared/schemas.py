"""Pydantic schemas shared across all services."""
from enum import Enum
from typing import Annotated, Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


BoundedSkill = Annotated[str, StringConstraints(max_length=120)]
BoundedCandidateId = Annotated[str, StringConstraints(max_length=100)]


class UserRole(str, Enum):
    ADMIN = "ADMIN"
    CANDIDATE = "CANDIDATE"


class ApplicationMode(str, Enum):
    MANUAL = "MANUAL"
    AUTO = "AUTO"


class ApplicationStatus(str, Enum):
    SUBMITTED = "SUBMITTED"
    IN_REVIEW = "IN_REVIEW"
    ADVANCED = "ADVANCED"
    REJECTED = "REJECTED"
    ESCALATED = "ESCALATED"
    APPEAL_SUBMITTED = "APPEAL_SUBMITTED"
    CLOSED = "CLOSED"


class ApprovalState(str, Enum):
    PENDING_APPROVAL_1 = "PENDING_APPROVAL_1"
    PENDING_APPROVAL_2 = "PENDING_APPROVAL_2"
    APPROVED_FINAL = "APPROVED_FINAL"
    REJECTED_FINAL = "REJECTED_FINAL"


class OverrideType(str, Enum):
    EVIDENCE_REWEIGHT = "EVIDENCE_REWEIGHT"
    FAIRNESS_SAFETY = "FAIRNESS_SAFETY"
    DATA_QUALITY_EXCEPTION = "DATA_QUALITY_EXCEPTION"
    LEGAL_POLICY_EXCEPTION = "LEGAL_POLICY_EXCEPTION"
    ACCESSIBILITY_ACCOMMODATION = "ACCESSIBILITY_ACCOMMODATION"
    EMERGENCY_OVERRIDE = "EMERGENCY_OVERRIDE"


class Decision(str, Enum):
    ACCEPT = "ACCEPT"
    REJECT = "REJECT"
    ESCALATE = "ESCALATE"


class ClaimType(str, Enum):
    REQUIREMENT = "REQUIREMENT"
    MATCHING = "MATCHING"
    FAIRNESS = "FAIRNESS"
    TRANSFERABLE = "TRANSFERABLE"
    EXPLANATION = "EXPLANATION"
    ESCALATION = "ESCALATION"


class ChallengeCategory(str, Enum):
    CONTRADICTION = "CONTRADICTION"
    MISSING_EVIDENCE = "MISSING_EVIDENCE"
    FAIRNESS_RISK = "FAIRNESS_RISK"
    UNCERTAINTY = "UNCERTAINTY"


class ChallengeSeverity(str, Enum):
    NORMAL = "NORMAL"
    CRITICAL = "CRITICAL"


class RebuttalResolution(str, Enum):
    RESOLVED = "RESOLVED"
    UNRESOLVED = "UNRESOLVED"


class DelegationEvent(BaseModel):
    review_id: int
    action: str
    actor_user_id: int
    assignee_user_id: Optional[int] = None
    note: str = ""
    created_at: str


class FinalDecisionRecord(BaseModel):
    review_id: int
    screening_id: int
    job_id: int
    candidate_id: str
    final_action: str
    final_reason: str
    final_summary: str
    decided_by_user_id: int
    created_at: str


class JobDescription(BaseModel):
    title: Annotated[str, StringConstraints(max_length=120)]
    description: Annotated[str, StringConstraints(max_length=20000)]
    mandatory_skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    preferred_skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    # Additive aliases to support mandatory-free naming without breaking old clients.
    primary_skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    additional_skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)

    @model_validator(mode="before")
    @classmethod
    def _merge_skill_aliases(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        if "mandatory_skills" not in data and "primary_skills" in data:
            data["mandatory_skills"] = data.get("primary_skills")
        if "preferred_skills" not in data and "additional_skills" in data:
            data["preferred_skills"] = data.get("additional_skills")
        return data

    @model_validator(mode="after")
    def _sync_skill_aliases(self) -> "JobDescription":
        if not self.primary_skills and self.mandatory_skills:
            self.primary_skills = list(self.mandatory_skills)
        if not self.additional_skills and self.preferred_skills:
            self.additional_skills = list(self.preferred_skills)
        return self


class Resume(BaseModel):
    candidate_id: BoundedCandidateId
    content: Annotated[str, StringConstraints(max_length=50000)]
    skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    experience_years: float = Field(default=0.0, ge=0, le=50)


class AnalysisRuntime(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(default="", max_length=120)
    reasoning_effort: str = Field(default="", max_length=40)
    provider: str = Field(default="openai", max_length=40)
    latency_ms: int = Field(default=0, ge=0)
    status: str = Field(default="ok", max_length=20)
    error_code: str = Field(default="", max_length=80)


class AgentReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persona_role: str = Field(..., min_length=1, max_length=160)
    summary: str = Field(..., min_length=1, max_length=1200)
    detailed_remarks: str = Field(..., min_length=1, max_length=6000)
    strengths: List[str] = Field(default_factory=list, max_length=16)
    weaknesses: List[str] = Field(default_factory=list, max_length=16)
    risks: List[str] = Field(default_factory=list, max_length=16)
    ambiguities: List[str] = Field(default_factory=list, max_length=16)
    evidence_refs: List[str] = Field(default_factory=list, max_length=24)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    status: str = Field(default="ok", max_length=20)


class StructuredJobRequirements(BaseModel):
    mandatory_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    nice_to_have: List[str] = Field(default_factory=list)
    experience_level: str = "mid-level"
    position: str = ""
    summary: str = ""
    seniority: str = "mid"


class CandidateProfile(BaseModel):
    candidate_id: str
    candidate_name: str = ""
    skills: List[str] = Field(default_factory=list)
    experience_summary: str = ""
    experience_years: float = Field(default=0.0, ge=0.0, le=60.0)
    education_level: str = ""
    school: str = ""
    proficiency_levels: Dict[str, str] = Field(default_factory=dict)


class MatchingResponse(BaseModel):
    score: float
    merit_score: float | None = Field(default=None, ge=0.0, le=100.0)
    score_components: Dict[str, Dict[str, Any]]
    eligibility_components: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    criteria_version: str = "eligibility_v1"
    missing_skills: Dict[str, Any]
    reasoning: str
    matched_skills: Dict[str, str] = Field(default_factory=dict)
    matched_evidence: List[str] = Field(default_factory=list)
    evidence: List[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence_confidence: float | None = Field(default=None, ge=0, le=1)
    insufficient_evidence_reasons: List[str] = Field(default_factory=list)
    role_family: str = "generalist"
    scoring_profile: str = "generalist"

    @model_validator(mode="after")
    def _sync_merit_score(self) -> "MatchingResponse":
        normalized_score = float(self.score)
        if self.merit_score is None:
            self.merit_score = normalized_score
        self.score = float(self.merit_score)
        if not self.matched_evidence and self.evidence:
            self.matched_evidence = list(self.evidence[:16])
        return self


class MatchingRunResponse(BaseModel):
    matching_score: MatchingResponse
    review: AgentReview | None = None
    analysis_runtime: AnalysisRuntime | None = None


class FairnessAudit(BaseModel):
    is_fair: bool
    flags: List[str] = Field(default_factory=list)
    bias_detected: bool = False
    recommendation: str = "ESCALATE"
    risk_level: str = "LOW"
    needs_review: bool = False
    fairness_risk: str = "LOW"
    fairness_penalty_points: int = Field(default=0, ge=0, le=15)
    adjusted_score: float | None = Field(default=None, ge=0.0, le=100.0)

    @model_validator(mode="after")
    def _sync_fairness_fields(self) -> "FairnessAudit":
        normalized_risk = str(self.fairness_risk or self.risk_level or "LOW").strip().upper()
        if normalized_risk not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            normalized_risk = "HIGH" if self.bias_detected else "LOW"
        self.fairness_risk = normalized_risk
        self.risk_level = normalized_risk
        self.needs_review = bool(self.needs_review) or normalized_risk in {"HIGH", "CRITICAL"}
        return self


class Explanation(BaseModel):
    summary: str
    detailed_explanation: str = ""
    key_points: List[str] = Field(default_factory=list)
    evidence_citations: List[str] = Field(default_factory=list)


class EscalationDecision(BaseModel):
    action: str
    confidence: float
    reason: str
    reason_code: str = "MANUAL_REVIEW_BAND"
    decision_path: List[str] = Field(default_factory=list)


class JobPackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: int = Field(..., ge=1)
    job_family: str = Field(..., min_length=1, max_length=120)
    stage: str = Field(..., min_length=1, max_length=80)
    requirements: Dict[str, Any] = Field(default_factory=dict)
    role_success_profile: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(..., min_length=1, max_length=64)


class CandidatePackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(..., min_length=1, max_length=100)
    resume_artifacts: List[Dict[str, Any]] = Field(default_factory=list)
    portfolio_links: List[str] = Field(default_factory=list)
    application_metadata: Dict[str, Any] = Field(default_factory=dict)
    stage_inputs: Dict[str, Any] = Field(default_factory=dict)


class EvaluationContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sse_version: str = Field(..., min_length=1, max_length=40)
    config_hash: str = Field(..., min_length=32, max_length=128)
    feature_flags: Dict[str, bool] = Field(default_factory=dict)
    jurisdiction: str = Field(..., min_length=2, max_length=80)
    policy_ref: str = Field(default="", max_length=120)


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(..., min_length=1, max_length=80)
    claim_text: str = Field(..., min_length=1, max_length=4000)
    claim_type: ClaimType
    confidence: float = Field(..., ge=0.0, le=1.0)
    citations: List[str] = Field(default_factory=list)
    supporting_notes: str = Field(default="", max_length=4000)
    counter_evidence: List[str] = Field(default_factory=list)


class UnknownItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unknown_id: str = Field(..., min_length=1, max_length=80)
    description: str = Field(..., min_length=1, max_length=2000)
    resolution_action: str = Field(..., min_length=1, max_length=2000)
    decision_impact: str = Field(..., min_length=1, max_length=2000)


class CounterfactualSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement_removal: str = Field(..., min_length=1, max_length=2000)
    learnability_assumption: str = Field(..., min_length=1, max_length=2000)
    role_emphasis_shift: str = Field(..., min_length=1, max_length=2000)


class AgentClaimRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: str = Field(..., min_length=1, max_length=80)
    claim: Claim


class ChallengeRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: str = Field(..., min_length=1, max_length=80)
    challenger_agent: str = Field(..., min_length=1, max_length=80)
    target_agent: str = Field(..., min_length=1, max_length=80)
    target_claim_id: str = Field(..., min_length=1, max_length=80)
    category: ChallengeCategory
    severity: ChallengeSeverity
    challenge_text: str = Field(..., min_length=1, max_length=2000)
    citations: List[str] = Field(default_factory=list)


class RebuttalRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rebuttal_id: str = Field(..., min_length=1, max_length=80)
    challenge_id: str = Field(..., min_length=1, max_length=80)
    rebutting_agent: str = Field(..., min_length=1, max_length=80)
    rebuttal_text: str = Field(..., min_length=1, max_length=2000)
    resolution: RebuttalResolution
    citations: List[str] = Field(default_factory=list)


class DebateTranscript(BaseModel):
    model_config = ConfigDict(extra="forbid")

    independent_claims: List[AgentClaimRecord] = Field(default_factory=list)
    challenges: List[ChallengeRecord] = Field(default_factory=list)
    rebuttals: List[RebuttalRecord] = Field(default_factory=list)
    unresolved_critical_challenges: int = Field(default=0, ge=0)
    challenge_minimum_satisfied: bool = True
    consensus_summary: str = Field(default="", max_length=3000)


class AgentAssessmentV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assessment_id: str = Field(..., min_length=1, max_length=80)
    agent: str = Field(..., min_length=1, max_length=80)
    role: str = Field(..., min_length=1, max_length=120)
    strengths: List[str] = Field(default_factory=list, max_length=16)
    weaknesses: List[str] = Field(default_factory=list, max_length=16)
    risks: List[str] = Field(default_factory=list, max_length=16)
    tradeoffs: List[str] = Field(default_factory=list, max_length=12)
    ambiguities: List[str] = Field(default_factory=list, max_length=12)
    evidence_refs: List[str] = Field(default_factory=list, max_length=24)
    recommendation: str = Field(..., pattern="^(ACCEPT|REJECT|ESCALATE)$")
    remarks_summary: str = Field(..., min_length=1, max_length=3000)
    rationale: str = Field(..., min_length=1, max_length=3000)
    unresolved_concerns: List[str] = Field(default_factory=list, max_length=12)


class ChallengeRecordV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: str = Field(..., min_length=1, max_length=80)
    round_index: int = Field(..., ge=1, le=3)
    challenger_agent: str = Field(..., min_length=1, max_length=80)
    target_agent: str = Field(..., min_length=1, max_length=80)
    target_assessment_id: str = Field(..., min_length=1, max_length=80)
    challenge_type: str = Field(..., min_length=1, max_length=64)
    severity: str = Field(..., min_length=1, max_length=32)
    challenge_text: str = Field(..., min_length=1, max_length=2000)
    evidence_refs: List[str] = Field(default_factory=list, max_length=20)


class RebuttalRecordV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rebuttal_id: str = Field(..., min_length=1, max_length=80)
    round_index: int = Field(..., ge=1, le=3)
    challenge_id: str = Field(..., min_length=1, max_length=80)
    rebutting_agent: str = Field(..., min_length=1, max_length=80)
    rebuttal_text: str = Field(..., min_length=1, max_length=2000)
    resolution: str = Field(..., min_length=1, max_length=32)
    evidence_refs: List[str] = Field(default_factory=list, max_length=20)


class RecommendationRevisionRecordV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision_id: str = Field(..., min_length=1, max_length=80)
    round_index: int = Field(..., ge=1, le=3)
    agent: str = Field(..., min_length=1, max_length=80)
    previous_recommendation: str = Field(..., pattern="^(ACCEPT|REJECT|ESCALATE)$")
    new_recommendation: str = Field(..., pattern="^(ACCEPT|REJECT|ESCALATE)$")
    revision_reason: str = Field(..., min_length=1, max_length=2000)
    evidence_refs: List[str] = Field(default_factory=list, max_length=20)
    key_factors: List[str] = Field(default_factory=list, max_length=12)
    challenges_accepted: List[str] = Field(default_factory=list, max_length=12)
    challenges_rejected: List[str] = Field(default_factory=list, max_length=12)


class DisagreementRecordV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    disagreement_id: str = Field(..., min_length=1, max_length=80)
    summary: str = Field(..., min_length=1, max_length=2000)
    agents: List[str] = Field(default_factory=list, max_length=8)
    severity: str = Field(default="NORMAL", max_length=32)
    unresolved: bool = True


class DeliberationRoundMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    round_index: int = Field(..., ge=1, le=3)
    phase: str = Field(..., min_length=1, max_length=64)
    started_at: str = Field(..., min_length=1, max_length=80)
    ended_at: str = Field(default="", max_length=80)
    status: str = Field(default="COMPLETED", max_length=40)


class ConsensusRecordV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    confidence: float = Field(..., ge=0.0, le=1.0)
    consensus_summary: str = Field(..., min_length=1, max_length=3000)
    supporting_assessment_ids: List[str] = Field(default_factory=list, max_length=12)
    unresolved_disagreement_ids: List[str] = Field(default_factory=list, max_length=12)
    justification_refs: List[str] = Field(default_factory=list, max_length=20)
    accept_justification: Optional[str] = Field(default=None, max_length=3000)
    reject_justification: Optional[str] = Field(default=None, max_length=3000)
    escalate_justification: Optional[str] = Field(default=None, max_length=3000)
    resolved_disagreements: List[str] = Field(default_factory=list, max_length=12)
    persistent_tensions: List[str] = Field(default_factory=list, max_length=12)


class DeliberationTraceV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_version: str = Field(..., min_length=1, max_length=80)
    reasoning_effort: str = Field(..., min_length=1, max_length=40)
    rounds: List[DeliberationRoundMeta] = Field(default_factory=list, max_length=3)
    agent_assessments: List[AgentAssessmentV2] = Field(default_factory=list)
    challenges: List[ChallengeRecordV2] = Field(default_factory=list)
    rebuttals: List[RebuttalRecordV2] = Field(default_factory=list)
    recommendation_revisions: List[RecommendationRevisionRecordV2] = Field(default_factory=list)
    disagreements: List[DisagreementRecordV2] = Field(default_factory=list)
    consensus: ConsensusRecordV2 | None = None
    timeline_cursor: int | None = Field(default=None, ge=0)
    shadow_comparison: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_references(self) -> "DeliberationTraceV2":
        assessment_ids = {item.assessment_id for item in self.agent_assessments}
        challenge_ids = {item.challenge_id for item in self.challenges}
        disagreement_ids = {item.disagreement_id for item in self.disagreements}

        for challenge in self.challenges:
            if challenge.target_assessment_id not in assessment_ids:
                raise ValueError(f"Unknown target_assessment_id: {challenge.target_assessment_id}")

        for rebuttal in self.rebuttals:
            if rebuttal.challenge_id not in challenge_ids:
                raise ValueError(f"Unknown challenge_id in rebuttal: {rebuttal.challenge_id}")

        if self.consensus is not None:
            for assessment_id in self.consensus.supporting_assessment_ids:
                if assessment_id not in assessment_ids:
                    raise ValueError(f"Unknown supporting assessment id: {assessment_id}")
            for disagreement_id in self.consensus.unresolved_disagreement_ids:
                if disagreement_id not in disagreement_ids:
                    raise ValueError(f"Unknown unresolved disagreement id: {disagreement_id}")

        return self


class RecommendationDecisionSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paragraph: str = Field(..., min_length=1, max_length=480)
    claim_refs: List[str] = Field(default_factory=list, max_length=12)
    unknown_refs: List[str] = Field(default_factory=list, max_length=8)
    fairness_refs: List[str] = Field(default_factory=list, max_length=8)
    policy_ref: str = Field(default="", max_length=120)
    summary_source: str = Field(default="derived_model", max_length=40)
    generated_at: str = Field(default="", max_length=80)


class RecommendationPackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package_id: str = Field(..., min_length=1, max_length=80)
    job_id: int = Field(..., ge=1)
    candidate_id: str = Field(..., min_length=1, max_length=100)
    stage: str = Field(..., min_length=1, max_length=80)
    decision: Decision
    score_components: Dict[str, float] = Field(default_factory=dict)
    evidence_ledger: List[Claim] = Field(default_factory=list)
    unknowns: List[UnknownItem] = Field(default_factory=list)
    counterfactuals: CounterfactualSet
    fairness_flags: List[str] = Field(default_factory=list)
    override_hints: List[str] = Field(default_factory=list)
    debate_transcript: DebateTranscript | None = None
    deliberation_v2: DeliberationTraceV2 | None = None
    decision_summary: RecommendationDecisionSummary | None = None
    council_recommendation: Decision | None = None
    council_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    verifier_refs: List[str] = Field(default_factory=list)
    timeline_events: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: str = Field(..., min_length=1, max_length=64)


class EvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_package: JobPackage
    candidate_package: CandidatePackage
    evaluation_context: EvaluationContext | None = None
    deliberation_inputs: Dict[str, Any] = Field(default_factory=dict)


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_package: JobPackage
    candidate_package: CandidatePackage
    evaluation_context: EvaluationContext | None = None
    deliberation_inputs: Dict[str, Any] = Field(default_factory=dict)


class VerifyClaimsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: List[Claim] = Field(default_factory=list)


class ValidateLinksRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    links: List[str] = Field(default_factory=list)


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=1, max_length=80)
    timestamp: str = Field(..., min_length=1, max_length=64)
    actor_type: str = Field(..., min_length=1, max_length=40)
    actor_id: str = Field(..., min_length=1, max_length=120)
    job_id: int | None = None
    candidate_id: str | None = None
    event_type: str = Field(..., min_length=1, max_length=120)
    payload_digest: str = Field(..., min_length=64, max_length=128)
    prev_hash: str = Field(default="", max_length=128)
    hash: str = Field(default="", max_length=128)


class BiasIncidentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alleged_category: str = Field(..., min_length=1, max_length=120)
    notes: str = Field(default="", max_length=4000)


class OverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    override_type: OverrideType
    override_notes: str = Field(..., min_length=1, max_length=4000)
    evidence_refs: List[str] = Field(default_factory=list, max_length=20)


class AppealRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    addendum_type: str = Field(..., min_length=1, max_length=80)
    addendum: str = Field(..., min_length=1, max_length=4000)


class MatchingRequest(BaseModel):
    job_description: JobDescription
    resume: Resume


class ScreeningResult(BaseModel):
    candidate_id: str
    job_id: str
    action: str
    score: float
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    explanation: str
    reasoning_trace: Dict[str, Any]
    should_escalate: bool
