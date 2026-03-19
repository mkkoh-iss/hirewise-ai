"""FastAPI app for Explanation service."""
from contextlib import asynccontextmanager
from typing import Dict, Any
from fastapi import FastAPI, HTTPException, Request
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from shared.logging import log_event
from shared.openai_client import validate_openai_runtime_config
from services.explanation.agent import ExplanationAgent

agent = ExplanationAgent()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_openai_runtime_config()
    yield


app = FastAPI(title="HireWise Explanation Service", lifespan=lifespan)


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "explanation"}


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
    log_id = payload.get("log_id")
    if log_id:
        log_event(log_id, "Explanation Agent", response)
    return response
