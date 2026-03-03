from typing import TypedDict, List, Dict, Any
from langchain_core.messages import BaseMessage

class AgentState(TypedDict, total=False):
    candidate_profile: Dict[str, Any]
    structured_job_requirements: Dict[str, Any]
    messages: List[BaseMessage]
    score: float
    score_components: Dict[str, Dict[str, float]]
    eligibility_components: Dict[str, Dict[str, Any]]
    criteria_version: str
    missing_skills: Dict[str, str]
    reasoning: str
    role_family: str
    scoring_profile: str
    final_components: Dict[str, Any]
    job_requirement_remarks: str
    resume_analysis_remarks: str
