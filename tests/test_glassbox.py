"""
Test Script: Demonstrating the 'Glass Box' Resume Analysis Agent
Run this with: python test_glassbox.py
"""
import asyncio
import os
import json

# Load .env FIRST, before any project imports, so OPENAI_API_KEY is in
# os.environ before AsyncOpenAI ever reads it.
try:
    from dotenv import load_dotenv
    load_dotenv()
    print("✅ .env file loaded.")
except ImportError:
    print("⚠️  python-dotenv not installed. Falling back to shell environment only.")

# Import our new Distinction-Level Agent
from services.resume_analysis.agent import ResumeAnalysisAgent

# --- THE TEST DATA ---

RESUME_SARAH = """
CANDIDATE: SARAH LIN
PROFESSIONAL SUMMARY: Dedicated Data Scientist with 5 years of experience in the Insurance sector.
EXPERIENCE:
Data Lead, SafeGuard Insurance (2019 - Present)
- Designed and deployed a new transparency protocol for our premium calculation algorithms.
- Used SHAP values to explain model outputs to stakeholders.
- Wrote extensive Python automation scripts to audit our datasets for gender and age discrimination.
"""

RESUME_MIKE = """
CANDIDATE: MIKE "THE BUZZWORD" JONEZ
PROFESSIONAL SUMMARY: Enthusiastic tech enthusiast looking for a high-paying job in AI Governance and Python.
EXPERIENCE:
Junior Web Developer Intern, TechStart Inc. (3 months)
- Fixed bugs on the company website using HTML and CSS.
- Watched a YouTube tutorial on the EU AI Act and found it very interesting.
- Installed Python on my laptop and printed "Hello World".
SKILLS: Python (Expert), AI Governance (Expert).
"""

async def run_test():
    print("🤖 Initializing Glass Box Resume Analysis Agent...\n")
    agent = ResumeAnalysisAgent()

    # --- TEST 1: The Good Candidate ---
    print("==================================================")
    print("🧪 TEST 1: SARAH LIN (The 'False Negative' Trap)")
    print("Context: Uses complex vocabulary, doesn't just list keywords.")
    print("==================================================")
    
    result_sarah = await agent.execute({"text": RESUME_SARAH})
    
    print("\n✅ FINAL EXTRACTED SKILLS:")
    print(json.dumps(result_sarah["final_skills"], indent=2))
    print("\n🔍 AUDIT TRAIL (Proof for Professor):")
    print(json.dumps(result_sarah["audit_trail"], indent=2))
    print("\n")

    # --- TEST 2: The Bad Candidate ---
    print("==================================================")
    print("🧪 TEST 2: MIKE JONEZ (The 'False Positive' Trap)")
    print("Context: Keyword stuffs 'Expert' but has no actual experience.")
    print("==================================================")
    
    result_mike = await agent.execute({"text": RESUME_MIKE})
    
    print("\n✅ FINAL EXTRACTED SKILLS:")
    print(json.dumps(result_mike["final_skills"], indent=2))
    print("\n🔍 AUDIT TRAIL (Proof for Professor):")
    print(json.dumps(result_mike["audit_trail"], indent=2))


if __name__ == "__main__":
    if not os.getenv("OPENAI_API_KEY"):
        print("❌ ERROR: OPENAI_API_KEY is not set.")
        print("   Add it to your .env file:  OPENAI_API_KEY=sk-...")
    else:
        print(f"✅ API key detected (starts with: {os.getenv('OPENAI_API_KEY')[:8]}...)\n")
        asyncio.run(run_test())