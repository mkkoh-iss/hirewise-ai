"""FastAPI app for Skill Normalization service."""
from fastapi import FastAPI, HTTPException, Request

from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from shared.openai_client import validate_openai_runtime_config
from shared.schemas import SkillNormalizationRequest
from services.skill_normalization.agent import SkillNormalizationAgent

app = FastAPI(title="HireWise Skill Normalization Service")
agent = SkillNormalizationAgent()


@app.on_event("startup")
def startup() -> None:
    validate_openai_runtime_config()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "skill-normalization"}


@app.post("/run")
async def run(payload: SkillNormalizationRequest, request: Request):
    is_authorized, error_code = verify_internal_service_token(
        request.headers.get(INTERNAL_SERVICE_AUTH_HEADER)
    )
    if not is_authorized:
        status_code = 503 if error_code == "INTERNAL_AUTH_MISCONFIGURED" else 401
        raise HTTPException(
            status_code=status_code,
            detail={"error_code": error_code, "message": "Invalid internal service token"},
        )
    return await agent.execute(payload.model_dump())
