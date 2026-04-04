"""FastAPI app for Resume Analysis service."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from shared.schemas import Resume
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from shared.openai_client import validate_openai_runtime_config
from services.resume_analysis.agent import ResumeAnalysisAgent
from shared.logging import log_event

agent = ResumeAnalysisAgent()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_openai_runtime_config()
    yield


app = FastAPI(title="HireWise Resume Analysis Service", lifespan=lifespan)


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "resume-analysis"}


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
    log_event(resume.log_id, "Resume Analysis Agent", response)
    return response
