"""Pydantic schemas shared across all services."""
from enum import Enum
from typing import Annotated, Dict, List, Optional, Any
from pydantic import BaseModel, Field, StringConstraints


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


class Resume(BaseModel):
    candidate_id: BoundedCandidateId
    content: Annotated[str, StringConstraints(max_length=50000)]
    skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    experience_years: float = Field(default=0.0, ge=0, le=50)


class StructuredJobRequirements(BaseModel):
    mandatory_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    nice_to_have: List[str] = Field(default_factory=list)
    experience_level: str = "mid-level"
    # Keep backward-compatible aliases used by downstream matching logic.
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
    score_components: Dict[str, Dict[str, Any]]
    missing_skills: Dict[str, Any]
    reasoning: str
    matched_skills: Dict[str, str] = Field(default_factory=dict)
    evidence: List[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence_confidence: float | None = Field(default=None, ge=0, le=1)
    insufficient_evidence_reasons: List[str] = Field(default_factory=list)


class MatchingRunResponse(BaseModel):
    matching_score: MatchingResponse


class FairnessAudit(BaseModel):
    is_fair: bool
    flags: List[str] = Field(default_factory=list)
    bias_detected: bool = False
    # Backward-compatible recommendation remains for existing consumers.
    recommendation: str = "ESCALATE"
    risk_level: str = "LOW"
    needs_review: bool = False


class Explanation(BaseModel):
    summary: str
    key_points: List[str] = Field(default_factory=list)
    evidence_citations: List[str] = Field(default_factory=list)


class EscalationDecision(BaseModel):
    action: str
    confidence: float
    reason: str


class JobPackage(BaseModel):
    job_id: int
    job_family: str
    stage: str
    requirements: Dict[str, Any] = Field(default_factory=dict)
    role_success_profile: Dict[str, Any] = Field(default_factory=dict)
    created_at: str


class CandidatePackage(BaseModel):
    candidate_id: str
    resume_artifacts: List[Dict[str, Any]] = Field(default_factory=list)
    portfolio_links: List[str] = Field(default_factory=list)
    application_metadata: Dict[str, Any] = Field(default_factory=dict)
    stage_inputs: Dict[str, Any] = Field(default_factory=dict)


class EvaluationContext(BaseModel):
    constitution_version: str
    constitution_hash: str
    sse_version: str
    config_hash: str
    feature_flags: Dict[str, bool] = Field(default_factory=dict)
    jurisdiction: str


class RecommendationDecisionSummary(BaseModel):
    model_config = {"extra": "forbid"}

    paragraph: str = Field(..., min_length=1, max_length=480)
    claim_refs: List[str] = Field(default_factory=list, max_length=12)
    unknown_refs: List[str] = Field(default_factory=list, max_length=8)
    fairness_refs: List[str] = Field(default_factory=list, max_length=8)
    policy_ref: str = Field(default="", max_length=120)
    summary_source: str = Field(default="signed_deterministic", max_length=40)
    generated_at: str = Field(default="", max_length=80)


class RecommendationPackage(BaseModel):
    package_id: str
    job_id: int
    candidate_id: str
    stage: str
    decision: str
    score_components: Dict[str, float] = Field(default_factory=dict)
    evidence_ledger: List[Dict[str, Any]] = Field(default_factory=list)
    unknowns: List[Dict[str, Any]] = Field(default_factory=list)
    counterfactuals: Dict[str, str] = Field(default_factory=dict)
    fairness_flags: List[str] = Field(default_factory=list)
    override_hints: List[str] = Field(default_factory=list)
    decision_summary: RecommendationDecisionSummary | None = None
    created_at: str


class SignedRecommendationEnvelope(BaseModel):
    package_bytes: str
    sse_version: str
    constitution_hash: str
    signature: str
    key_id: str
    digest: str


class RecommendationVerifyRequest(BaseModel):
    model_config = {"extra": "forbid"}

    review_id: int = Field(..., ge=1)
    screening_id: int = Field(..., ge=1)
    envelope: SignedRecommendationEnvelope
    package: RecommendationPackage


class RecommendationVerifyResponse(BaseModel):
    trusted: bool
    trust_status: str
    package_id: str
    review_id: int
    screening_id: int
    errors: List[str] = Field(default_factory=list)


class BiasIncidentRequest(BaseModel):
    model_config = {"extra": "forbid"}

    alleged_category: str = Field(..., min_length=1, max_length=120)
    notes: str = Field(default="", max_length=4000)


class OverrideRequest(BaseModel):
    model_config = {"extra": "forbid"}

    override_type: OverrideType
    override_notes: str = Field(..., min_length=1, max_length=4000)
    evidence_refs: List[str] = Field(default_factory=list, max_length=20)


class AppealRequest(BaseModel):
    model_config = {"extra": "forbid"}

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
    explanation: str
    reasoning_trace: Dict[str, Any]
    should_escalate: bool


class LocalizationResult(BaseModel):
    candidate_id: str
    detected_language: str
    confidence: float = 0.0
    normalized_text: str
    translation_applied: bool = False
    translation_provider: str = "none"
    notes: List[str] = Field(default_factory=list)


class SkillNormalizationRequest(BaseModel):
    candidate_profile: CandidateProfile
    structured_job_requirements: StructuredJobRequirements


class SkillNormalizationResult(BaseModel):
    normalized_candidate_profile: CandidateProfile
    normalized_job_requirements: StructuredJobRequirements
    alias_mappings: Dict[str, str] = Field(default_factory=dict)
    unknown_skills: List[str] = Field(default_factory=list)
    taxonomy_version: str = "v1"
