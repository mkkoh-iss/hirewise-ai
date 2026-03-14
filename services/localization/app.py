"""FastAPI app for Localization service."""
from fastapi import FastAPI, HTTPException, Request

from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from shared.schemas import Resume
from services.localization.agent import LocalizationAgent
from shared.logging import log_event

app = FastAPI(title="HireWise Localization Service")
agent = LocalizationAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "localization"}


@app.post("/run")
async def run(resume: Resume, request: Request):
    is_authorized, error_code = verify_internal_service_token(
        request.headers.get(INTERNAL_SERVICE_AUTH_HEADER)
    )
    if not is_authorized:
        status_code = 503 if error_code == "INTERNAL_AUTH_MISCONFIGURED" else 401
        raise HTTPException(
            status_code=status_code,
            detail={"error_code": error_code, "message": "Invalid internal service token"},
        )
    response = await agent.execute({"resume": resume})
    log_event(resume.log_id, "Localization Agent", response)
    return response
