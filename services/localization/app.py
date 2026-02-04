"""FastAPI app for Localization service."""
from fastapi import FastAPI

from shared.schemas import Resume
from services.localization.agent import LocalizationAgent

app = FastAPI(title="HireWise Localization Service")
agent = LocalizationAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "localization"}


@app.post("/run")
async def run(resume: Resume):
    return await agent.execute({"resume": resume})
