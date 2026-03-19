"""FastAPI app for Matching service."""
from contextlib import asynccontextmanager

from dotenv import load_dotenv
load_dotenv()
from typing import Dict, Any
from fastapi import FastAPI, HTTPException, Query, Request
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from shared.openai_client import validate_openai_runtime_config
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
    return await agent.execute(state)
    
@app.get("/prefs")
def read_prefs(request: Request, role_family: str | None = Query(default=None)):
    _require_internal_auth(request)
    return get_preferences(role_family=role_family)

@app.post("/prefs")
def update_prefs(payload: dict, request: Request):
    _require_internal_auth(request)
    role_family = payload.get("role_family") if isinstance(payload.get("role_family"), str) else None
    weights = payload.get("weights") if isinstance(payload.get("weights"), dict) else payload
    set_preferences(weights, role_family=role_family)
    return {"status": "ok", "role_family": role_family or "global"}
