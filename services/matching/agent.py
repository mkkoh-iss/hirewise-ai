"""Job-Candidate Matching Agent."""
from typing import Dict, Any, List
from shared.base import BaseAgent

from .graph import graph
from .state import AgentState
from shared.schemas import MatchingResponse
from .log_context import current_log_id
from shared.analysis_runtime import build_analysis_runtime, utc_now_iso


_DEGRADED_REVIEW: Dict[str, Any] = {
    "persona_role": "Matching",
    "persona_version": "matching_v1",
    "domain_lens": "Merit fit and evidence sufficiency",
    "summary": "Matching model degraded; manual review required.",
    "detailed_remarks": "Graph output did not include a structured review payload.",
    "strengths": [],
    "weaknesses": ["Matching review was not produced by the graph."],
    "risks": ["Automated merit scoring may not be trustworthy."],
    "tradeoffs": [],
    "ambiguities": ["Model-assisted evidence synthesis did not complete."],
    "evidence_refs": ["job_requirement_review", "resume_analysis_review"],
    "confidence": 0.0,
    "recommendation": "ESCALATE",
    "rationale": "Escalate because matching review was not produced.",
    "unresolved_concerns": ["Matching evidence requires human validation."],
    "status": "degraded",
}


class MatchingAgent(BaseAgent):
    """Evaluates alignment between job requirements and candidate profile."""

    def __init__(self):
        super().__init__(name="MatchingAgent")

    async def execute(self, state: AgentState) -> Dict[str, Any]:
        token = current_log_id.set(state.get("log_id"))
        try:
            state = await graph.ainvoke(state)

            matching_score = MatchingResponse(
                score=state["score"],
                score_components=state["score_components"],
                missing_skills=state["missing_skills"],
                reasoning=state["reasoning"],
            ).model_dump()

            # Forward additional fields from graph state into matching_score
            for key in (
                "merit_score", "eligibility_components", "criteria_version",
                "matched_skills", "matched_evidence", "evidence",
                "confidence", "evidence_confidence",
                "insufficient_evidence_reasons", "score_divergence",
                "role_family", "scoring_profile",
            ):
                if key in state:
                    matching_score[key] = state[key]

            # Flag score divergence in evidence if applicable
            divergence = state.get("score_divergence") or {}
            if divergence.get("flagged") and isinstance(matching_score.get("evidence"), list):
                marker = "Score divergence detected between GPT score and deterministic baseline."
                if marker not in matching_score["evidence"]:
                    matching_score["evidence"].append(marker)

            review = state.get("review")
            if isinstance(review, dict) and review.get("status") == "ok":
                review.setdefault("persona_role", "Matching")
                review.setdefault("persona_version", "matching_v1")
            else:
                review = dict(_DEGRADED_REVIEW)

            analysis_runtime = state.get("analysis_runtime")
            if not isinstance(analysis_runtime, dict):
                analysis_runtime = build_analysis_runtime(
                    model="",
                    reasoning_effort="none",
                    latency_ms=0,
                    status="degraded",
                    provider="openai",
                    error_code="GRAPH_OUTPUT_INCOMPLETE",
                    output_source="degraded_payload",
                    fallback_used=False,
                    provider_status="failed",
                    error_detail="Graph output did not include analysis_runtime.",
                    started_at=utc_now_iso(),
                    completed_at=utc_now_iso(),
                )

            return {
                "matching_score": matching_score,
                "review": review,
                "analysis_runtime": analysis_runtime,
            }
        finally:
            current_log_id.reset(token)

