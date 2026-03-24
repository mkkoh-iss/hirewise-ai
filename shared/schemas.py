"""Pydantic schemas shared across all services."""
from enum import Enum
from typing import Annotated, Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from shared.decision_policy import (
    build_human_review_sla,
    derive_escalation_category,
    derive_fairness_risk_score,
    normalize_escalation_category,
)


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


class WorkflowState(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    RETRYING = "retrying"
    BLOCKED = "blocked"
    ESCALATED = "escalated"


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


def _normalize_decision_value(value: Any, *, default: str | None = None) -> str:
    normalized = str(value or default or "").strip().upper()
    if normalized not in {Decision.ACCEPT.value, Decision.REJECT.value, Decision.ESCALATE.value}:
        raise ValueError("decision must be one of ACCEPT, REJECT, ESCALATE")
    return normalized


def _normalize_fairness_risk(value: Any, *, default: str = "LOW") -> str:
    normalized = str(value or default).strip().upper()
    if normalized not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
        raise ValueError("fairness risk must be LOW, MEDIUM, HIGH, or CRITICAL")
    return normalized


PROTECTED_ATTRIBUTE_CATEGORIES = frozenset(
    {
        "age",
        "gender",
        "race",
        "ethnicity",
        "religion",
        "disability",
        "marital_status",
        "national_origin",
        "pregnancy",
        "sexual_orientation",
        "veteran_status",
        "genetic_information",
        "educational_prestige",
        "employment_gap",
    }
)

_PROTECTED_ATTRIBUTE_FLAG_HINTS: Dict[str, tuple[str, ...]] = {
    "age": ("protected criterion: age", " age ", "age-related"),
    "gender": (
        "protected criterion: gender",
        "gendered pronouns",
        "gendered language",
        " he/him",
        " she/her",
    ),
    "race": ("protected criterion: race",),
    "ethnicity": ("protected criterion: ethnicity",),
    "religion": ("protected criterion: religion",),
    "disability": ("protected criterion: disability",),
    "marital_status": ("protected criterion: marital status", "marital status"),
    "national_origin": ("protected criterion: national origin", "national origin"),
    "pregnancy": ("protected criterion: pregnancy", "pregnancy"),
    "sexual_orientation": ("protected criterion: sexual orientation", "sexual orientation"),
    "veteran_status": ("protected criterion: veteran status", "veteran status"),
    "genetic_information": ("protected criterion: genetic information", "genetic information"),
    "educational_prestige": ("prestige bias", "ivy league", "university prestige"),
    "employment_gap": ("employment gap", "gap discrimination", "gap in resume"),
}


def _normalize_protected_attribute_category(value: Any) -> str:
    normalized = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if normalized in PROTECTED_ATTRIBUTE_CATEGORIES:
        return normalized
    return ""


def infer_detected_protected_attributes(flags: Any) -> List[str]:
    if not isinstance(flags, list):
        return []
    detected: set[str] = set()
    for raw_flag in flags:
        normalized_flag = f" {str(raw_flag or '').strip().lower()} "
        if not normalized_flag.strip():
            continue
        for category, hints in _PROTECTED_ATTRIBUTE_FLAG_HINTS.items():
            if any(hint in normalized_flag for hint in hints):
                detected.add(category)
    return sorted(detected)


class DelegationEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_id: int
    action: str
    actor_user_id: int
    assignee_user_id: Optional[int] = None
    note: str = ""
    created_at: str


class FinalDecisionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_id: int
    screening_id: int
    job_id: int
    candidate_id: str
    final_action: str
    final_reason: str
    final_summary: str
    decided_by_user_id: int
    created_at: str

    @model_validator(mode="after")
    def _normalize_final_action(self) -> "FinalDecisionRecord":
        self.final_action = _normalize_decision_value(self.final_action)
        return self


class EscalationSlaMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_ref: str = Field(default="", max_length=120)
    queue_tier: str = Field(default="", max_length=40)
    priority: str = Field(default="", max_length=20)
    target_minutes: int = Field(default=0, ge=0, le=10080)
    due_at: str = Field(default="", max_length=80)
    status: str = Field(default="UNKNOWN", max_length=20)


class JobDescription(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(max_length=120)]
    description: Annotated[str, StringConstraints(max_length=20000)]
    mandatory_skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    preferred_skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    # Additive aliases to support mandatory-free naming without breaking old clients.
    primary_skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    additional_skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    log_id: Optional[str] = None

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
    model_config = ConfigDict(extra="forbid")

    candidate_id: BoundedCandidateId
    content: Annotated[str, StringConstraints(max_length=50000)]
    skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    experience_years: float = Field(default=0.0, ge=0, le=50)
    log_id: Optional[str] = None


class AnalysisRuntime(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(default="", max_length=120)
    model_version: str = Field(default="", max_length=120)
    reasoning_effort: str = Field(default="", max_length=40)
    provider: str = Field(default="openai", max_length=40)
    latency_ms: int = Field(default=0, ge=0)
    status: str = Field(default="ok", max_length=20)
    error_code: str = Field(default="", max_length=80)
    output_source: str = Field(default="openai", max_length=40)
    fallback_used: bool = False
    provider_status: str = Field(default="ok", max_length=20)
    error_detail: str = Field(default="", max_length=500)
    response_status: str = Field(default="", max_length=40)
    incomplete_reason: str = Field(default="", max_length=80)
    failure_bucket: str = Field(default="", max_length=80)
    started_at: str = Field(default="", max_length=64)
    completed_at: str = Field(default="", max_length=64)

    @model_validator(mode="after")
    def _sync_model_version(self) -> "AnalysisRuntime":
        if not self.model_version:
            self.model_version = self.model
        return self


class AgentReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persona_role: str = Field(..., min_length=1, max_length=160)
    persona_version: str = Field(default="", max_length=40)
    domain_lens: str = Field(default="", max_length=240)
    summary: str = Field(..., min_length=1, max_length=1200)
    detailed_remarks: str = Field(..., min_length=1, max_length=6000)
    strengths: List[str] = Field(default_factory=list, max_length=16)
    weaknesses: List[str] = Field(default_factory=list, max_length=16)
    risks: List[str] = Field(default_factory=list, max_length=16)
    tradeoffs: List[str] = Field(default_factory=list, max_length=16)
    ambiguities: List[str] = Field(default_factory=list, max_length=16)
    evidence_refs: List[str] = Field(default_factory=list, max_length=24)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    recommendation: str = Field(default=Decision.ESCALATE.value, max_length=20)
    rationale: str = Field(default="", max_length=6000)
    unresolved_concerns: List[str] = Field(default_factory=list, max_length=16)
    status: str = Field(default="ok", max_length=20)

    @model_validator(mode="after")
    def _normalize_review_recommendation(self) -> "AgentReview":
        self.recommendation = _normalize_decision_value(
            self.recommendation,
            default=Decision.ESCALATE.value,
        )
        if not self.domain_lens:
            self.domain_lens = self.persona_role
        if not self.rationale:
            self.rationale = self.detailed_remarks
        return self


class AgentOutputEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(default="", max_length=120)
    candidate_id: str = Field(default="", max_length=120)
    stage_name: str = Field(..., min_length=1, max_length=80)
    agent_name: str = Field(..., min_length=1, max_length=160)
    canonical_status: str = Field(default="completed", max_length=40)
    score: float | None = Field(default=None, ge=0.0, le=100.0)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    reason_codes: List[str] = Field(default_factory=list, max_length=24)
    flags: List[str] = Field(default_factory=list, max_length=24)
    structured_output: Dict[str, Any] = Field(default_factory=dict)
    detailed_remarks: str = Field(default="", max_length=6000)
    model_version: str = Field(default="", max_length=120)
    persona_version: str = Field(default="", max_length=40)
    started_at: str = Field(default="", max_length=64)
    completed_at: str = Field(default="", max_length=64)

    @model_validator(mode="after")
    def _normalize_canonical_status(self) -> "AgentOutputEnvelope":
        normalized = str(self.canonical_status or "").strip().lower()
        if normalized not in {"completed", "degraded", "skipped"}:
            normalized = "completed"
        self.canonical_status = normalized
        return self


class StructuredJobRequirements(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mandatory_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    #nice_to_have: List[str] = Field(default_factory=list)
    experience_level: str = "mid-level"
    position: str = ""
    summary: str = ""
    seniority: str = "mid"
    log_id: Optional[str] = None


class CandidateProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    candidate_name: str = ""
    skills: List[str] = Field(default_factory=list)
    experience_summary: str = ""
    experience_years: float = Field(default=0.0, ge=0.0, le=60.0)
    education_level: str = ""
    school: str = ""
    proficiency_levels: Dict[str, str] = Field(default_factory=dict)
    log_id: Optional[str] = None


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
    score_divergence: Dict[str, Any] = Field(default_factory=dict)
    role_family: str = "generalist"
    scoring_profile: str = "generalist"
    log_id: Optional[str] = None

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
    #review: AgentReview | None = None
    #analysis_runtime: AnalysisRuntime | None = None


class MatchingPreferences(BaseModel):
    skills_mandatory: int = Field(ge=0, le=100)
    skills_preferred: int = Field(ge=0, le=100)
    experience: int = Field(ge=0, le=100)
    education: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def validate_total_weight(self) -> "MatchingPreferences":
        total = (
            self.skills_mandatory
            + self.skills_preferred
            + self.experience
            + self.education
        )
        if total != 100:
            raise ValueError("Matching preference weights must sum to 100")
        return self


class MatchingEnvelope(BaseModel):
    matching_score: MatchingResponse
    review: Optional[Dict[str, Any]] = None
    analysis_runtime: Optional[Dict[str, Any]] = None
    log_id: Optional[str] = None


class FairnessAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_fair: bool
    flags: List[str] = Field(default_factory=list)
    bias_detected: bool = False
    recommendation: str = "ESCALATE"
    risk_level: str = "LOW"
    needs_review: bool = False
    fairness_risk: str = "LOW"
    fairness_risk_score: float | None = Field(default=None, ge=0.0, le=100.0)
    fairness_penalty_points: int = Field(default=0, ge=0, le=15)
    adjusted_score: float | None = Field(default=None, ge=0.0, le=100.0)
    detected_protected_attributes: List[str] = Field(default_factory=list)
    log_id: Optional[str] = None

    @model_validator(mode="after")
    def _sync_fairness_fields(self) -> "FairnessAudit":
        self.recommendation = _normalize_decision_value(
            self.recommendation,
            default=Decision.ESCALATE.value,
        )
        raw_risk = str(self.fairness_risk or self.risk_level or "").strip()
        if raw_risk:
            normalized_risk = _normalize_fairness_risk(raw_risk)
        else:
            normalized_risk = "HIGH" if self.bias_detected else "LOW"
        self.fairness_risk = normalized_risk
        self.risk_level = normalized_risk
        self.needs_review = bool(self.needs_review) or normalized_risk in {"HIGH", "CRITICAL"}
        self.fairness_risk_score = derive_fairness_risk_score(
            fairness_risk=self.fairness_risk,
            risk_level=self.risk_level,
            fairness_risk_score=self.fairness_risk_score,
            fairness_penalty_points=self.fairness_penalty_points,
            bias_detected=bool(self.bias_detected),
            needs_review=bool(self.needs_review),
        )
        normalized_categories = {
            category
            for category in (
                _normalize_protected_attribute_category(value)
                for value in self.detected_protected_attributes
            )
            if category
        }
        if not normalized_categories:
            normalized_categories.update(infer_detected_protected_attributes(self.flags))
        self.detected_protected_attributes = sorted(normalized_categories)
        return self


class Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    detailed_explanation: str = ""
    key_points: List[str] = Field(default_factory=list)
    evidence_citations: List[str] = Field(default_factory=list)
    log_id: Optional[str] = None


class EscalationDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    confidence: float
    reason: str
    reason_code: str = "MANUAL_REVIEW_BAND"
    decision_path: List[str] = Field(default_factory=list)
    category: str = "BORDERLINE"
    sla: EscalationSlaMetadata = Field(default_factory=EscalationSlaMetadata)
    fairness_hard_gate_applied: bool = False
    policy_version: str = Field(default="", max_length=120)
    score: float | None = Field(default=None, ge=0.0, le=100.0)
    confidence_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    fairness_risk_score: float | None = Field(default=None, ge=0.0, le=100.0)
    fairness_signal_available: bool | None = None
    evidence_signal_available: bool | None = None
    mandatory_gap_signal_available: bool | None = None
    fairness_findings: List[str] = Field(default_factory=list)
    fairness_routing_reason: str = Field(default="", max_length=80)
    evidence_status: str = Field(default="", max_length=32)
    blocking_mandatory_gaps: List[str] = Field(default_factory=list)
    insufficient_evidence_reasons: List[str] = Field(default_factory=list)
    auto_approve_eligible: bool | None = None
    auto_approve_blockers: List[str] = Field(default_factory=list)
    log_id: Optional[str] = None

    @model_validator(mode="after")
    def _normalize_action(self) -> "EscalationDecision":
        self.action = _normalize_decision_value(self.action)
        self.reason_code = str(self.reason_code or "MANUAL_REVIEW_BAND").strip().upper() or "MANUAL_REVIEW_BAND"
        self.decision_path = [str(step).strip() for step in self.decision_path if str(step).strip()]
        self.policy_version = str(self.policy_version or "").strip()
        self.fairness_findings = [str(item).strip() for item in self.fairness_findings if str(item).strip()]
        self.fairness_routing_reason = str(self.fairness_routing_reason or "").strip().upper()
        self.evidence_status = str(self.evidence_status or "").strip().upper()
        self.blocking_mandatory_gaps = [str(item).strip() for item in self.blocking_mandatory_gaps if str(item).strip()]
        self.insufficient_evidence_reasons = [
            str(item).strip() for item in self.insufficient_evidence_reasons if str(item).strip()
        ]
        self.auto_approve_blockers = [str(item).strip().upper() for item in self.auto_approve_blockers if str(item).strip()]
        if not self.fairness_routing_reason:
            if self.reason_code.startswith("FAIRNESS"):
                self.fairness_routing_reason = self.reason_code
            elif self.fairness_signal_available is False:
                self.fairness_routing_reason = "FAIRNESS_SIGNAL_MISSING"
            else:
                self.fairness_routing_reason = "FAIRNESS_CLEAR"
        if self.evidence_status not in {"SUFFICIENT", "INSUFFICIENT", "MISSING"}:
            if self.insufficient_evidence_reasons:
                self.evidence_status = "INSUFFICIENT"
            elif self.evidence_signal_available is False:
                self.evidence_status = "MISSING"
            elif self.evidence_signal_available is True:
                self.evidence_status = "SUFFICIENT"
            else:
                self.evidence_status = ""
        derived_category = derive_escalation_category(
            reason_code=self.reason_code,
            action=self.action,
            decision_path=self.decision_path,
        )
        normalized_category = normalize_escalation_category(self.category)
        if normalized_category == "BORDERLINE" and derived_category != "BORDERLINE":
            normalized_category = derived_category
        self.category = normalized_category
        sla_base = self.sla.model_dump() if isinstance(self.sla, EscalationSlaMetadata) else {}
        self.sla = EscalationSlaMetadata.model_validate(
            build_human_review_sla(
                self.category,
                base=sla_base,
            )
        )
        return self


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


class CouncilAssessmentV3(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assessment_id: str = Field(..., min_length=1, max_length=80)
    agent: str = Field(..., min_length=1, max_length=80)
    role: str = Field(..., min_length=1, max_length=120)
    phase: str = Field(default="initial_analysis", min_length=1, max_length=80)
    domain_lens: str = Field(default="", max_length=240)
    strengths: List[str] = Field(default_factory=list, max_length=16)
    weaknesses: List[str] = Field(default_factory=list, max_length=16)
    risks: List[str] = Field(default_factory=list, max_length=16)
    tradeoffs: List[str] = Field(default_factory=list, max_length=16)
    ambiguities: List[str] = Field(default_factory=list, max_length=16)
    evidence_refs: List[str] = Field(default_factory=list, max_length=24)
    recommendation: str = Field(..., pattern="^(ACCEPT|REJECT|ESCALATE)$")
    score_snapshot: float | None = Field(default=None, ge=0.0, le=100.0)
    confidence_snapshot: float | None = Field(default=None, ge=0.0, le=1.0)
    remarks_summary: str = Field(..., min_length=1, max_length=3000)
    rationale: str = Field(..., min_length=1, max_length=3000)
    unresolved_concerns: List[str] = Field(default_factory=list, max_length=16)


class ChallengeRecordV3(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: str = Field(..., min_length=1, max_length=80)
    round_index: int = Field(..., ge=1, le=5)
    phase: str = Field(default="challenge_round_1", min_length=1, max_length=80)
    challenger_agent: str = Field(..., min_length=1, max_length=80)
    target_agent: str = Field(..., min_length=1, max_length=80)
    target_assessment_id: str = Field(..., min_length=1, max_length=80)
    challenge_type: str = Field(..., min_length=1, max_length=64)
    severity: str = Field(..., min_length=1, max_length=32)
    challenge_text: str = Field(..., min_length=1, max_length=2000)
    objection_summary: str = Field(default="", max_length=1000)
    evidence_refs: List[str] = Field(default_factory=list, max_length=20)
    recommendation_snapshot: str = Field(default="", max_length=20)


class RebuttalRecordV3(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rebuttal_id: str = Field(..., min_length=1, max_length=80)
    round_index: int = Field(..., ge=1, le=5)
    phase: str = Field(default="rebuttal_and_revision", min_length=1, max_length=80)
    challenge_id: str = Field(..., min_length=1, max_length=80)
    rebutting_agent: str = Field(..., min_length=1, max_length=80)
    rebuttal_text: str = Field(..., min_length=1, max_length=2000)
    resolution: str = Field(..., min_length=1, max_length=32)
    evidence_refs: List[str] = Field(default_factory=list, max_length=20)
    recommendation_snapshot: str = Field(default="", max_length=20)


class RecommendationRevisionV3(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision_id: str = Field(..., min_length=1, max_length=80)
    round_index: int = Field(..., ge=1, le=5)
    phase: str = Field(default="rebuttal_and_revision", min_length=1, max_length=80)
    agent: str = Field(..., min_length=1, max_length=80)
    previous_recommendation: str = Field(..., pattern="^(ACCEPT|REJECT|ESCALATE)$")
    new_recommendation: str = Field(..., pattern="^(ACCEPT|REJECT|ESCALATE)$")
    revision_reason: str = Field(..., min_length=1, max_length=2000)
    evidence_refs: List[str] = Field(default_factory=list, max_length=20)
    key_factors: List[str] = Field(default_factory=list, max_length=16)
    accepted_challenge_ids: List[str] = Field(default_factory=list, max_length=12)
    rejected_challenge_ids: List[str] = Field(default_factory=list, max_length=12)
    previous_score_snapshot: float | None = Field(default=None, ge=0.0, le=100.0)
    new_score_snapshot: float | None = Field(default=None, ge=0.0, le=100.0)
    previous_confidence_snapshot: float | None = Field(default=None, ge=0.0, le=1.0)
    new_confidence_snapshot: float | None = Field(default=None, ge=0.0, le=1.0)


class ConflictRecordV3(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conflict_id: str = Field(..., min_length=1, max_length=80)
    round_index: int = Field(..., ge=1, le=5)
    phase: str = Field(default="conflict_resolution", min_length=1, max_length=80)
    summary: str = Field(..., min_length=1, max_length=2000)
    agents: List[str] = Field(default_factory=list, max_length=8)
    severity: str = Field(default="NORMAL", max_length=32)
    unresolved: bool = True
    disputed_points: List[str] = Field(default_factory=list, max_length=16)
    human_review_implication: str = Field(default="", max_length=2000)
    source_challenge_ids: List[str] = Field(default_factory=list, max_length=12)


class ConsensusRecordV3(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    confidence: float = Field(..., ge=0.0, le=1.0)
    consensus_summary: str = Field(..., min_length=1, max_length=3000)
    agreement_points: List[str] = Field(default_factory=list, max_length=16)
    supporting_assessment_ids: List[str] = Field(default_factory=list, max_length=12)
    unresolved_conflict_ids: List[str] = Field(default_factory=list, max_length=12)
    justification_refs: List[str] = Field(default_factory=list, max_length=20)
    accept_justification: Optional[str] = Field(default=None, max_length=3000)
    reject_justification: Optional[str] = Field(default=None, max_length=3000)
    escalate_justification: Optional[str] = Field(default=None, max_length=3000)
    persistent_tensions: List[str] = Field(default_factory=list, max_length=16)
    next_step: str = Field(default="", max_length=1000)


class DeliberationTraceV3(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_version: str = Field(..., min_length=1, max_length=80)
    reasoning_effort: str = Field(..., min_length=1, max_length=40)
    rounds: List[DeliberationRoundMeta] = Field(default_factory=list, max_length=5)
    council_assessments: List[CouncilAssessmentV3] = Field(default_factory=list)
    challenges: List[ChallengeRecordV3] = Field(default_factory=list)
    rebuttals: List[RebuttalRecordV3] = Field(default_factory=list)
    recommendation_revisions: List[RecommendationRevisionV3] = Field(default_factory=list)
    conflicts: List[ConflictRecordV3] = Field(default_factory=list)
    consensus: ConsensusRecordV3 | None = None
    timeline_cursor: int | None = Field(default=None, ge=0)
    shadow_comparison: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_references(self) -> "DeliberationTraceV3":
        assessment_ids = {item.assessment_id for item in self.council_assessments}
        challenge_ids = {item.challenge_id for item in self.challenges}
        conflict_ids = {item.conflict_id for item in self.conflicts}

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
            for conflict_id in self.consensus.unresolved_conflict_ids:
                if conflict_id not in conflict_ids:
                    raise ValueError(f"Unknown unresolved conflict id: {conflict_id}")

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
    deliberation_v3: DeliberationTraceV3 | None = None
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
    model_config = ConfigDict(extra="forbid")

    job_description: JobDescription
    resume: Resume
    log_id: Optional[str] = None


class ScreeningResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    job_id: str
    action: str
    score: float
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    explanation: str
    reasoning_trace: Dict[str, Any]
    should_escalate: bool
    log_id: Optional[str] = None

    @model_validator(mode="after")
    def _normalize_action(self) -> "ScreeningResult":
        self.action = _normalize_decision_value(self.action)
        return self
