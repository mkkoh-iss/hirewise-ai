"""
LLMSecOps Behavioral Testing for HireWise-AI Agents.

This module fulfills the university requirement for "LLMSecOps" by implementing
behavioral testing for our LLM agents using the `deepeval` framework.

Specifically, we are testing the `ResumeAnalysisAgent` for hallucinations.
We want to ensure that the agent does not invent skills (like "Agile" or "Scrum")
that are not explicitly stated or strongly implied by the text, even if related
terms (like "stand-ups") are present.
"""

import pytest

deepeval = pytest.importorskip("deepeval", reason="deepeval not installed in this environment")
assert_test = deepeval.assert_test
HallucinationMetric = pytest.importorskip("deepeval.metrics").HallucinationMetric
LLMTestCase = pytest.importorskip("deepeval.test_case").LLMTestCase

from services.resume_analysis.agent import ResumeAnalysisAgent
from shared.schemas import Resume


@pytest.mark.asyncio
async def test_resume_analysis_no_hallucination():
    """
    Test that the ResumeAnalysisAgent does not hallucinate skills.
    
    We provide a resume that mentions "stand-ups" and "Excel".
    The agent should extract "Excel" but should NOT hallucinate "Agile" or "Scrum"
    just because "stand-ups" is mentioned, as that would be an over-inference
    for a marketing role.
    """
    # 1. Setup: Initialize the agent and mock data
    agent = ResumeAnalysisAgent()
    resume_content = (
        "Managed a team of 5 marketing professionals. "
        "Organized daily stand-ups and tracked metrics using Excel."
    )
    resume = Resume(
        candidate_id="test_secops_001",
        content=resume_content,
        skills=[],
        experience_years=2.0
    )
    
    # 2. Execution: Run the agent to get the output
    result = await agent.execute({"resume": resume})
    
    # Extract the relevant parts of the output for testing
    profile = result.get("candidate_profile", {})
    extracted_skills = profile.get("skills", [])
    reasoning = result.get("audit_trail", {}).get("reasoning", "")
    
    # Stringify the output so DeepEval can analyze it
    actual_output = (
        f"Extracted Skills: {', '.join(extracted_skills)}\n"
        f"Reasoning: {reasoning}"
    )
    
    # 3. DeepEval Integration: Configure the Hallucination Metric
    # A strict threshold ensures we catch even minor hallucinations.
    # The metric checks if the `actual_output` contains information not present in the `context`.
    hallucination_metric = HallucinationMetric(threshold=0.5)
    
    # 4. The Test Case: Construct the LLMTestCase
    test_case = LLMTestCase(
        input="Extract technical and soft skills from this resume, and provide reasoning.",
        actual_output=actual_output,
        # The context is the ground truth (the original resume text)
        context=[resume_content]
    )
    
    # 5. Assertion: Run the DeepEval assertion
    # This will fail the Pytest if the hallucination score exceeds the threshold.
    assert_test(test_case, [hallucination_metric])
