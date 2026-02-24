"""FastAPI app for Matching service."""
from dotenv import load_dotenv
load_dotenv()
from typing import Dict, Any
from fastapi import FastAPI, HTTPException, Request
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from services.matching.agent import MatchingAgent
from .tools import get_preferences, set_preferences
from .state import AgentState
from shared.schemas import MatchingRunResponse

app = FastAPI(title="HireWise Matching Service")
agent = MatchingAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "matching"}


@app.post("/run", response_model=MatchingRunResponse)
async def run(payload: Dict[str, Any], request: Request):
    is_authorized, error_code = verify_internal_service_token(
        request.headers.get(INTERNAL_SERVICE_AUTH_HEADER)
    )
    if not is_authorized:
        status_code = 503 if error_code == "INTERNAL_AUTH_MISCONFIGURED" else 401
        raise HTTPException(
            status_code=status_code,
            detail={"error_code": error_code, "message": "Invalid internal service token"},
        )
    state: AgentState = {
        "candidate_profile": payload.get("candidate_profile", {}),
        "structured_job_requirements": payload.get("structured_job_requirements", {}),
        "messages": []  
    }
    return await agent.execute(state)
    
@app.get("/prefs")
def read_prefs():
    return get_preferences()

@app.post("/prefs")
def update_prefs(prefs: dict):
    set_preferences(prefs)
    return {"status": "ok"}
