"""FastAPI app for Job Requirement service."""
from fastapi import FastAPI, HTTPException, Request
from shared.schemas import JobDescription
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from shared.openai_client import validate_openai_runtime_config
from services.job_requirement.agent import JobRequirementAgent

app = FastAPI(title="HireWise Job Requirement Service")
agent = JobRequirementAgent()


@app.on_event("startup")
def startup() -> None:
    validate_openai_runtime_config()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "job-requirement"}


@app.post("/run")
async def run(job_description: JobDescription, request: Request):
    is_authorized, error_code = verify_internal_service_token(
        request.headers.get(INTERNAL_SERVICE_AUTH_HEADER)
    )
    if not is_authorized:
        status_code = 503 if error_code == "INTERNAL_AUTH_MISCONFIGURED" else 401
        raise HTTPException(
            status_code=status_code,
            detail={"error_code": error_code, "message": "Invalid internal service token"},
        )
    return await agent.execute({"job_description": job_description})
