"""FastAPI app for Matching service."""
from typing import Dict, Any
from fastapi import FastAPI
from services.matching.agent import MatchingAgent

app = FastAPI(title="HireWise Matching Service")
agent = MatchingAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "matching"}


@app.post("/run")
async def run(payload: Dict[str, Any]):
    return await agent.execute(payload)
