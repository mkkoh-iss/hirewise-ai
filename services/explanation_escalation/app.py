"""FastAPI app for Explanation + Escalation service."""
from typing import Dict, Any
from fastapi import FastAPI
from services.explanation_escalation.agent import ExplanationAgent, EscalationAgent

app = FastAPI(title="HireWise Explanation + Escalation Service")
explanation_agent = ExplanationAgent()
escalation_agent = EscalationAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "explanation-escalation"}


@app.post("/run")
async def run(payload: Dict[str, Any]):
    explanation = await explanation_agent.execute(payload)
    escalation = await escalation_agent.execute(payload)
    return {
        "explanation": explanation.get("explanation", {}),
        "escalation_decision": escalation.get("escalation_decision", {}),
        "should_escalate": escalation.get("should_escalate", False),
    }
