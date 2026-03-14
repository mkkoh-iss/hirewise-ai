"""Pydantic schemas shared across all services."""
from enum import Enum
from typing import Annotated, Dict, List, Optional, Any
from pydantic import BaseModel, Field, StringConstraints, model_validator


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
    log_id: Optional[str] = None


class Resume(BaseModel):
    candidate_id: BoundedCandidateId
    content: Annotated[str, StringConstraints(max_length=50000)]
    skills: List[BoundedSkill] = Field(default_factory=list, max_length=200)
    experience_years: float = Field(default=0.0, ge=0, le=50)
    log_id: Optional[str] = None


class StructuredJobRequirements(BaseModel):
    mandatory_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    #nice_to_have: List[str] = Field(default_factory=list)
    experience_level: str = "mid-level"
    summary: str
    position: str
    log_id: Optional[str] = None
    

class CandidateProfile(BaseModel):
    candidate_id: str
    skills: List[str] = Field(default_factory=list)
    experience_summary: str = ""
    experience_years: int
    school: str
    education_level: str
    #proficiency_levels: Dict[str, str] = Field(default_factory=dict)
    log_id: Optional[str] = None


class MatchingResponse(BaseModel):
    score: float
    score_components: Dict[str, Dict[str, float]]
    missing_skills: Dict[str, str]
    reasoning: str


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
    log_id: Optional[str] = None


class FairnessAudit(BaseModel):
    is_fair: bool
    flags: List[str] = Field(default_factory=list)
    bias_detected: bool = False
    recommendation: str = "ESCALATE"
    log_id: Optional[str] = None


class Explanation(BaseModel):
    summary: str
    key_points: List[str] = Field(default_factory=list)
    evidence_citations: List[str] = Field(default_factory=list)
    log_id: Optional[str] = None


class EscalationDecision(BaseModel):
    action: str
    confidence: float
    reason: str
    log_id: Optional[str] = None


class MatchingRequest(BaseModel):
    job_description: JobDescription
    resume: Resume
    log_id: Optional[str] = None


class ScreeningResult(BaseModel):
    candidate_id: str
    job_id: str
    action: str
    score: float
    explanation: str
    reasoning_trace: Dict[str, Any]
    should_escalate: bool
    log_id: Optional[str] = None


class LocalizationResult(BaseModel):
    candidate_id: str
    detected_language: str
    confidence: float = 0.0
    normalized_text: str
    translation_applied: bool = False
    translation_provider: str = "none"
    notes: List[str] = Field(default_factory=list)
    log_id: Optional[str] = None


class SkillNormalizationRequest(BaseModel):
    candidate_profile: CandidateProfile
    structured_job_requirements: StructuredJobRequirements
    log_id: Optional[str] = None


class SkillNormalizationResult(BaseModel):
    normalized_candidate_profile: CandidateProfile
    normalized_job_requirements: StructuredJobRequirements
    alias_mappings: Dict[str, str] = Field(default_factory=dict)
    unknown_skills: List[str] = Field(default_factory=list)
    taxonomy_version: str = "v1"
    log_id: Optional[str] = None
