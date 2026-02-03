"""FastAPI app for Explanation service."""
from typing import Dict, Any
from fastapi import FastAPI
from services.explanation.agent import ExplanationAgent

app = FastAPI(title="HireWise Explanation Service")
agent = ExplanationAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "explanation"}


@app.post("/run")
async def run(payload: Dict[str, Any]):
    return await agent.execute(payload)
