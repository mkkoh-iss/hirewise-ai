"""FastAPI app for Escalation service."""
from typing import Dict, Any
from fastapi import FastAPI, HTTPException, Request
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from services.escalation.agent import EscalationAgent
from shared.logging import log_event
app = FastAPI(title="HireWise Escalation Service")
agent = EscalationAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "escalation"}


@app.post("/run")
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
    response = await agent.execute(payload)
    log_event(payload.get("log_id"), "Escalation Agent", response)
    return response