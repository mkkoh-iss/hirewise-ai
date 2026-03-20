"""FastAPI app for Matching service."""
from contextlib import asynccontextmanager

from dotenv import load_dotenv
load_dotenv()
from typing import Dict, Any
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from shared.logging import log_event
from shared.openai_client import validate_openai_runtime_config
from shared.schemas import MatchingPreferences
from services.matching.agent import MatchingAgent
from .utils import get_preferences, set_preferences, AGENT_NAME
from .state import AgentState
from shared.schemas import MatchingRunResponse

agent = MatchingAgent()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_openai_runtime_config()
    yield


app = FastAPI(title="HireWise Matching Service", lifespan=lifespan)


def _require_internal_auth(request: Request) -> None:
    is_authorized, error_code = verify_internal_service_token(
        request.headers.get(INTERNAL_SERVICE_AUTH_HEADER)
    )
    if not is_authorized:
        status_code = 503 if error_code == "INTERNAL_AUTH_MISCONFIGURED" else 401
        raise HTTPException(
            status_code=status_code,
            detail={"error_code": error_code, "message": "Invalid internal service token"},
        )


def _normalize_matching_run_response(result: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(result, dict) and "matching_score" in result:
        return result
    if not isinstance(result, dict):
        return {"matching_score": {"score": 0.0, "score_components": {}, "missing_skills": {}, "reasoning": ""}}

    legacy_missing = result.get("missing_skills")
    normalized_missing = legacy_missing if isinstance(legacy_missing, dict) else {}
    for key in ("mandatory", "preferred"):
        value = normalized_missing.get(key)
        if isinstance(value, list):
            normalized_missing[key] = ", ".join(str(item).strip() for item in value if str(item).strip())

    return {
        "matching_score": {
            "score": result.get("score", 0.0),
            "merit_score": result.get("merit_score"),
            "score_components": result.get("score_components", {}),
            "eligibility_components": result.get("eligibility_components", {}),
            "criteria_version": result.get("criteria_version", "eligibility_v1"),
            "missing_skills": normalized_missing,
            "reasoning": result.get("reasoning", ""),
            "matched_skills": result.get("matched_skills", {}),
            "matched_evidence": result.get("matched_evidence", []),
            "evidence": result.get("evidence", []),
            "confidence": result.get("confidence"),
            "evidence_confidence": result.get("evidence_confidence"),
            "insufficient_evidence_reasons": result.get("insufficient_evidence_reasons", []),
            "score_divergence": result.get("score_divergence", {}),
            "role_family": result.get("role_family", "generalist"),
            "scoring_profile": result.get("scoring_profile", "generalist"),
        },
        "review": result.get("review"),
        "analysis_runtime": result.get("analysis_runtime"),
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "matching"}


@app.post("/run", response_model=MatchingRunResponse)
async def run(payload: Dict[str, Any], request: Request):
    _require_internal_auth(request)
    state: AgentState = {
        "candidate_profile": payload.get("candidate_profile", {}),
        "structured_job_requirements": payload.get("structured_job_requirements", {}),
        "job_requirement_remarks": str(payload.get("job_requirement_remarks") or ""),
        "resume_analysis_remarks": str(payload.get("resume_analysis_remarks") or ""),
        "messages": []  
    }
    result = await agent.execute(state)
    return _normalize_matching_run_response(result)
    
@app.get("/prefs")
def read_prefs(request: Request, role_family: str | None = Query(default=None)):
    _require_internal_auth(request)
    try:
        return get_preferences(role_family=role_family)
    except TypeError:
        return get_preferences()

@app.post("/prefs")
def update_prefs(payload: dict, request: Request):
    _require_internal_auth(request)
    role_family = payload.get("role_family") if isinstance(payload.get("role_family"), str) else None
    nested_weights = payload.get("weights") if isinstance(payload.get("weights"), dict) else None
    if nested_weights is not None:
        # Role-family scoped updates intentionally allow partial weight payloads.
        serialized = dict(nested_weights)
    else:
        try:
            normalized = MatchingPreferences.model_validate(payload)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=jsonable_encoder(exc.errors())) from exc
        serialized = normalized.model_dump()
    try:
        set_preferences(serialized, role_family=role_family)
    except TypeError:
        set_preferences(serialized)
    return serialized
