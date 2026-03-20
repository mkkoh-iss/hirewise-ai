"""FastAPI app for Matching service."""
from dotenv import load_dotenv
load_dotenv()
from typing import Dict, Any
from fastapi import FastAPI, HTTPException, Request
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from services.matching.agent import MatchingAgent
from .utils import get_preferences, set_preferences, AGENT_NAME
from .state import AgentState
from shared.schemas import MatchingEnvelope, MatchingResponse, MatchingPreferences
from shared.logging import log_event

app = FastAPI(title="HireWise Matching Service")
agent = MatchingAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "matching"}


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


@app.post("/run", response_model=MatchingEnvelope)
async def run(payload: Dict[str, Any], request: Request):
    _require_internal_auth(request)
    state: AgentState = {
        "candidate_profile": payload.get("candidate_profile", {}),
        "structured_job_requirements": payload.get("structured_job_requirements", {}),
        "messages": [],
        "log_id": payload.get("log_id"),
    }
    response = await agent.execute(state)
    log_event(payload.get("log_id"), AGENT_NAME, response)
    return {"matching_score": response}


@app.get("/prefs", response_model=MatchingPreferences)
def read_prefs(request: Request):
    _require_internal_auth(request)
    return get_preferences()


@app.post("/prefs", response_model=MatchingPreferences)
def update_prefs(prefs: MatchingPreferences, request: Request):
    _require_internal_auth(request)
    set_preferences(prefs.model_dump())
    return prefs
