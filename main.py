"""Main FastAPI application for HireWise-AI Orchestrator."""
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from services.orchestrator.app import app as orchestrator_app

# Initialize FastAPI app
app = FastAPI(
    title="HireWise-AI",
    description="Glass Box Multi-Agent Recruitment Enhancement System",
    version="0.1.0",
)

# CORS settings are explicit by default to avoid wildcard-with-credentials behavior.
_raw_origins = os.getenv("CORS_ALLOW_ORIGINS", "http://localhost:8000")
_allow_origins = [origin.strip() for origin in _raw_origins.split(",") if origin.strip()]
_allow_credentials = os.getenv("CORS_ALLOW_CREDENTIALS", "true").lower() in ("1", "true", "yes")
if "*" in _allow_origins and _allow_credentials:
    _allow_credentials = False

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allow_origins,
    allow_credentials=_allow_credentials,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "Idempotency-Key"],
)

# Include API routes
app.mount("", orchestrator_app)


@app.get("/")
async def root():
    """Root endpoint."""
    return {
        "message": "HireWise-AI API",
        "version": "0.1.0",
        "endpoints": {"health": "/health", "match": "/api/match"},
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
