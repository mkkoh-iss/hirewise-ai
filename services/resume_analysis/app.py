"""FastAPI app for Resume Analysis service."""
from fastapi import FastAPI
from shared.schemas import Resume
from services.resume_analysis.agent import ResumeAnalysisAgent

app = FastAPI(title="HireWise Resume Analysis Service")
agent = ResumeAnalysisAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "resume-analysis"}


@app.post("/run")
async def run(resume: Resume):
    return await agent.execute({"resume": resume})
