"""Schemas for Job Requirement Agent outputs and config."""
from typing import List, Optional
from pydantic import BaseModel, Field


class JobRequirementResult(BaseModel):
    position: str = ""
    mandatory_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    experience_level: str = "mid-level"
    summary: str = ""


class PromptConfig(BaseModel):
    template: str
    version: str = "v1"
    temperature: float = 0.0
    top_k: int = 1
    notes: Optional[str] = None
