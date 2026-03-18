"""Schemas for Job Requirement Agent outputs and config."""
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field


class JobRequirementResult(BaseModel):
    position: str = ""
    mandatory_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    #nice_to_have: List[str] = Field(default_factory=list)
    experience_level: str = "mid-level"
    position: str = ""
    summary: str = ""
    seniority: str = "mid"
    cultural_fit: Dict[str, float] = Field(default_factory=dict)
    ambiguous_terms: List[str] = Field(default_factory=list)
    prompt_version: str = "v1"
    metadata: Dict[str, Any] = Field(default_factory=dict)


class PromptConfig(BaseModel):
    template: str
    version: str = "v1"
    temperature: float = 0.0
    top_k: int = 1
    notes: Optional[str] = None
