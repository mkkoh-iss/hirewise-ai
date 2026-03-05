"""FastAPI app for Resume Analysis service."""
from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, HTTPException, Request
from shared.schemas import Resume
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from services.resume_analysis.agent import ResumeAnalysisAgent
from shared.logging import log_event

app = FastAPI(title="HireWise Resume Analysis Service")
agent = ResumeAnalysisAgent()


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
