"""FastAPI app for Fairness service."""
from typing import Dict, Any
from fastapi import FastAPI
from services.fairness.agent import FairnessAgent

app = FastAPI(title="HireWise Fairness Service")
agent = FairnessAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "fairness"}


@app.post("/run")
async def run(payload: Dict[str, Any]):
    return await agent.execute(payload)
