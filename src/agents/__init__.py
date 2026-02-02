"""Agents module for HireWise-AI system."""
from src.agents.job_requirement_agent import JobRequirementAgent
from src.agents.resume_analysis_agent import ResumeAnalysisAgent
from src.agents.matching_agent import MatchingAgent
from src.agents.fairness_agent import FairnessAgent
from src.agents.explanation_agent import ExplanationAgent
from src.agents.escalation_agent import EscalationAgent

__all__ = [
    "JobRequirementAgent",
    "ResumeAnalysisAgent",
    "MatchingAgent",
    "FairnessAgent",
    "ExplanationAgent",
    "EscalationAgent",
]
