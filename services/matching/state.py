from typing import TypedDict, List, Dict, Any
from langchain_core.messages import BaseMessage

class AgentState(TypedDict, total=False):
    candidate_profile: Dict[str, Any]
    structured_job_requirements: Dict[str, Any]
    messages: List[BaseMessage]
    log_id: str
    score: float
    score_components: Dict[str, Dict[str, float]]
    missing_skills: Dict[str, str]
    reasoning: str
    fallback_used: bool
    review: Dict[str, Any]
    analysis_runtime: Dict[str, Any]
    merit_score: float
    eligibility_components: Dict[str, Any]
    criteria_version: str
    matched_skills: Dict[str, str]
    matched_evidence: List[str]
    evidence: List[str]
    confidence: float
    evidence_confidence: float
    insufficient_evidence_reasons: List[str]
    score_divergence: Dict[str, Any]
    role_family: str
    scoring_profile: str
