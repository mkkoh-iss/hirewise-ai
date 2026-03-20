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
