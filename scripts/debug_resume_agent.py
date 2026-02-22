import asyncio
import os
from dotenv import load_dotenv
from services.resume_analysis.agent import ResumeAnalysisAgent
from shared.schemas import Resume

# Load environment variables (like OPENAI_API_KEY) from .env file
load_dotenv()

async def main():
    # Ensure API key is set
    if not os.getenv("OPENAI_API_KEY"):
        print("❌ ERROR: OPENAI_API_KEY is not set in your environment or .env file.")
        print("Please add it to your .env file and try again.")
        return

    print("🚀 Initializing ResumeAnalysisAgent...")
    agent = ResumeAnalysisAgent()
    
    # Create a sample resume
    sample_resume = Resume(
        candidate_id="cand_123",
        content=(
            "Jane Doe\n"
            "Email: jane.doe@example.com | Phone: +1 (555) 123-4567\n\n"
            "Summary:\n"
            "Passionate software engineer with 4 years of experience building scalable web applications.\n\n"
            "Experience:\n"
            "- Developed RESTful APIs using Django and FastAPI.\n"
            "- Deployed containerized applications using Docker and Kubernetes on AWS.\n"
            "- Built interactive frontends with React and Redux.\n"
            "- Managed CI/CD pipelines with GitHub Actions.\n"
        ),
        skills=[],
        experience_years=4.0
    )
    
    print("\n📄 Analyzing Sample Resume...")
    print("-" * 40)
    print(sample_resume.content)
    print("-" * 40)
    
    # Execute the agent
    result = await agent.execute({"resume": sample_resume})
    
    print("\n✅ Analysis Complete! Here are the results:\n")
    
    print("🧠 Reasoning (Chain-of-Thought):")
    print(result["audit_trail"]["reasoning"])
    print("\n🛠️ Extracted Skills:")
    for skill in result["candidate_profile"]["skills"]:
        print(f"  - {skill}")
    print(f"\n📈 Inferred Experience Level: {result['candidate_profile']['experience_summary']}")
    print(f"\n🔒 Redacted Resume Snippet (PII removed):")
    print(result["redacted_resume"][:150] + "...")

if __name__ == "__main__":
    asyncio.run(main())
