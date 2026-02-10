"""FastAPI app for Skill Normalization service."""
from fastapi import FastAPI

from shared.schemas import SkillNormalizationRequest
from services.skill_normalization.agent import SkillNormalizationAgent

app = FastAPI(title="HireWise Skill Normalization Service")
agent = SkillNormalizationAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "skill-normalization"}


@app.post("/run")
async def run(payload: SkillNormalizationRequest):
    return await agent.execute(payload.model_dump())
