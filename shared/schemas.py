"""Pydantic schemas shared across all services."""
from typing import Dict, List, Optional, Any
from pydantic import BaseModel, Field


class JobDescription(BaseModel):
    title: str
    description: str
    mandatory_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)


class Resume(BaseModel):
    candidate_id: str
    content: str
    skills: List[str] = Field(default_factory=list)
    experience_years: float = 0.0


class StructuredJobRequirements(BaseModel):
    mandatory_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    nice_to_have: List[str] = Field(default_factory=list)
    experience_level: str = "mid-level"


class CandidateProfile(BaseModel):
    candidate_id: str
    skills: List[str] = Field(default_factory=list)
    experience_summary: str = ""
    proficiency_levels: Dict[str, str] = Field(default_factory=dict)


class MatchingScore(BaseModel):
    score: float
    reasoning: str
    evidence: List[str] = Field(default_factory=list)
    matched_skills: Dict[str, str] = Field(default_factory=dict)


class FairnessAudit(BaseModel):
    is_fair: bool
    flags: List[str] = Field(default_factory=list)
    bias_detected: bool = False
    recommendation: str = "ESCALATE"


class Explanation(BaseModel):
    summary: str
    key_points: List[str] = Field(default_factory=list)
    evidence_citations: List[str] = Field(default_factory=list)


class EscalationDecision(BaseModel):
    action: str
    confidence: float
    reason: str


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
