"""FastAPI app for Escalation service."""
from typing import Dict, Any
from fastapi import FastAPI
from services.escalation.agent import EscalationAgent

app = FastAPI(title="HireWise Escalation Service")
agent = EscalationAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "escalation"}


@app.post("/run")
async def run(payload: Dict[str, Any]):
    return await agent.execute(payload)
