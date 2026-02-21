"""Candidate Matching Agent."""
from typing import Dict, Any, List
from shared.base import BaseAgent

from .graph import graph
from .state import AgentState
from shared.schemas import MatchingResponse


class MatchingAgent(BaseAgent):
    """Evaluates alignment between job requirements and candidate profile."""

    def __init__(self):
        super().__init__(name="MatchingAgent")

    async def execute(self, state: AgentState) -> Dict[str, Any]:

        state = await graph.ainvoke(state)
        
        return MatchingResponse(
            score=state["score"],
            score_components=state["score_components"],
            missing_skills=state["missing_skills"],
            reasoning=state["reasoning"]).model_dump()

