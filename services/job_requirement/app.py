"""FastAPI app for Job Requirement service."""
from fastapi import FastAPI
from shared.schemas import JobDescription
from services.job_requirement.agent import JobRequirementAgent

app = FastAPI(title="HireWise Job Requirement Service")
agent = JobRequirementAgent()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "job-requirement"}


@app.post("/run")
async def run(job_description: JobDescription):
    return await agent.execute({"job_description": job_description})
