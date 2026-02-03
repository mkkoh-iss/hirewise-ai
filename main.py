"""Main FastAPI application for HireWise-AI Orchestrator."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from services.orchestrator.app import app as orchestrator_app

# Initialize FastAPI app
app = FastAPI(
    title="HireWise-AI",
    description="Glass Box Multi-Agent Recruitment Enhancement System",
    version="0.1.0",
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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
