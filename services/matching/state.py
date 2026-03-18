from typing import TypedDict, List, Dict, Any
from langchain_core.messages import BaseMessage


# Any field emitted by matching_node must be declared here or LangGraph will
# drop it when materializing the final agent state.
class AgentState(TypedDict, total=False):
    candidate_profile: Dict[str, Any]
    structured_job_requirements: Dict[str, Any]
    messages: List[BaseMessage]
    log_id: str
    score: float
    score_components: Dict[str, Dict[str, float]]
    eligibility_components: Dict[str, Dict[str, Any]]
    criteria_version: str
    missing_skills: Dict[str, Any]
    reasoning: str
    role_family: str
    scoring_profile: str
    final_components: Dict[str, Any]
    job_requirement_remarks: str
    resume_analysis_remarks: str
    matched_skills: Dict[str, str]
    matched_evidence: List[str]
    evidence: List[str]
    confidence: float
    evidence_confidence: float
    review: Dict[str, Any]
    analysis_runtime: Dict[str, Any]
