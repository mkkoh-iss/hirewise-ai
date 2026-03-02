import asyncio
from services.resume_analysis.agent import ResumeAnalysisAgent
from services.skill_normalization.agent import SkillNormalizationAgent
from services.matching.agent import MatchingAgent
from services.escalation.agent import EscalationAgent
from shared.schemas import Resume

async def run():
    resume_agent = ResumeAnalysisAgent()
    skill_agent = SkillNormalizationAgent()
    matching_agent = MatchingAgent()
    
    resume = Resume(
        candidate_id="strong_001",
        content=(
            "Alex Chen\n"
            "Senior Backend Engineer with 9 years of Python experience.\n"
            "Built FastAPI services on AWS, PostgreSQL, Redis, Kafka, Terraform, Kubernetes.\n"
            "Led platform reliability and delivered measurable impact.\n"
            "Bachelor of Science in Computer Science, Stanford University."
        ),
        skills=[],
        experience_years=9.0,
    )
    
    resume_result = await resume_agent.execute({"resume": resume})
    print("RESUME:", resume_result["candidate_profile"])
    normalization_result = await skill_agent.execute(
        {
            "candidate_profile": resume_result["candidate_profile"],
            "structured_job_requirements": {
                "mandatory_skills": ["Python", "FastAPI", "AWS", "PostgreSQL", "Terraform"],
                "preferred_skills": ["Kubernetes", "Kafka", "Redis"],
                "nice_to_have": [],
                "experience_level": "senior",
                "position": "Senior Backend Engineer",
                "summary": "Build backend services on Python and cloud infrastructure.",
                "seniority": "senior",
            },
        }
    )
    normalized_payload = normalization_result["skill_normalization"]
    matching_result = await matching_agent.execute(
        {
            "candidate_profile": normalized_payload["normalized_candidate_profile"],
            "structured_job_requirements": normalized_payload["normalized_job_requirements"],
            "messages": [],
        }
    )
    print("MATCHING:", matching_result["matching_score"])

asyncio.run(run())
