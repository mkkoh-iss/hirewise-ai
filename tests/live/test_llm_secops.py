"""Live DeepEval behavioral coverage for the resume analysis agent."""
from __future__ import annotations

import os

import pytest

if os.getenv("RUN_LIVE_OPENAI") != "1" or not os.getenv("OPENAI_API_KEY") or not os.getenv("INTERNAL_SERVICE_AUTH_TOKEN"):
    pytest.skip("RUN_LIVE_OPENAI, OPENAI_API_KEY, and INTERNAL_SERVICE_AUTH_TOKEN required", allow_module_level=True)

pytest.importorskip("deepeval")

from deepeval import assert_test
from deepeval.metrics import HallucinationMetric
from deepeval.test_case import LLMTestCase

from services.resume_analysis.agent import ResumeAnalysisAgent
from shared.schemas import Resume

pytestmark = pytest.mark.live


@pytest.mark.asyncio
async def test_resume_analysis_no_hallucination():
    """Validate that the agent does not invent unsupported skills."""
    agent = ResumeAnalysisAgent()
    resume_content = (
        "Managed a team of 5 marketing professionals. "
        "Organized daily stand-ups and tracked metrics using Excel."
    )
    resume = Resume(
        candidate_id="test_secops_001",
        content=resume_content,
        skills=[],
        experience_years=2.0,
    )

    result = await agent.execute({"resume": resume})

    profile = result.get("candidate_profile", {})
    extracted_skills = profile.get("skills", [])
    reasoning = result.get("audit_trail", {}).get("reasoning", "")
    actual_output = (
        f"Extracted Skills: {', '.join(extracted_skills)}\n"
        f"Reasoning: {reasoning}"
    )

    hallucination_metric = HallucinationMetric(threshold=0.5)
    test_case = LLMTestCase(
        input="Extract technical and soft skills from this resume, and provide reasoning.",
        actual_output=actual_output,
        context=[resume_content],
    )

    assert_test(test_case, [hallucination_metric])
