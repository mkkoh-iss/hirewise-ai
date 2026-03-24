import pytest
from services.matching.tools import skill_score, education_score, experience_score, final_score
from fastapi.testclient import TestClient
from services.matching import app as matching_app_module
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER


def mock_prefs():
    return {
        "skills_mandatory": 40,
        "skills_preferred": 20,
        "experience": 20,
        "education": 20,
    }

# ==========================================================
# Integration Test 1: Scoring Pipeline
# ========================================================== 

class FakeExpLLM:
    def invoke(self, prompt):
        class Response:
            content = '{"relevance": 8, "seniority": 4, "impact": 3}'
        return Response()
     

def test_scoring_pipeline_integration(monkeypatch):

    # mock preference backend service
    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    # mock ranking service
    monkeypatch.setattr(
        "services.matching.tools.get_university_ranking",
        lambda _: 8
    )

    # mock LLM
    monkeypatch.setattr(
        "services.matching.tools.get_llm",
        lambda: FakeExpLLM()
    )

    mandatory = skill_score.func(
        candidate_skills="python,java,aws",
        job_skills="python,sql",
        mandatory=True
    )["score"]

    preferred = skill_score.func(
        candidate_skills="python,java,aws",
        job_skills="aws,docker,kubernetes",
        mandatory=False
    )["score"]

    experience = experience_score.func(
        candidate_years=5,
        exp_summary="Developed backend APIs",
        job_seniority="mid",
        job_summary="Backend role",
        job_position="Backend Engineer"
    )["score"]

    education = education_score.func(
        "bachelor",
        "MIT"
    )["score"]

    final = final_score.func(
        mandatory,
        preferred,
        experience,
        education
    )

    prefs = mock_prefs()

    #mandatory skills
    expected_matched = 1
    expected_total = 2
    expected_ratio = expected_matched / expected_total
    expected_score_mandatory = expected_ratio * prefs["skills_mandatory"]

    #preferred skills
    expected_matched = 1
    expected_total = 3
    expected_ratio = expected_matched / expected_total
    expected_score_preferred = expected_ratio * prefs["skills_preferred"]

    #experience
    expected_relevance_scaled = (8 / 20) *  prefs["experience"]
    expected_seniority_scaled = (4 / 20) * prefs["experience"]
    expected_impact_scaled = (3 / 20) * prefs["experience"]

    expected_score_experience = expected_relevance_scaled + expected_seniority_scaled + expected_impact_scaled

    #education
    expected_raw = 6 + 10
    expected_score_education = (expected_raw / 20) * prefs["education"]

    #final
    expected_final = expected_score_mandatory +  expected_score_preferred + expected_score_experience + expected_score_education
    expected_final = round(expected_final, 2)

    assert final["total_score"] == expected_final
    assert "components" in final


# ==========================================================
# Integration Test 2: Matching Agent API Endpoint
# ==========================================================

def _auth_headers() -> dict:
    return {INTERNAL_SERVICE_AUTH_HEADER: "s" * 24}


async def fake_execute(self, state):
    return {
        "matching_score": {
            "score": 80,
            "score_components": {
                "skills_mandatory": {"score": 25, "weight": 30},
                "skills_preferred": {"score": 20, "weight": 20},
                "experience": {"score": 20, "weight": 30},
                "education": {"score": 15, "weight": 20}
            },
            "missing_skills": {"mandatory":"sql", "preferred": "docker"},
            "reasoning": "Candidate shows good skill match."
        },
        "review": {
            "persona_role": "Matching",
            "persona_version": "matching_v1",
            "summary": "Matching review completed.",
            "detailed_remarks": "Candidate shows good skill match.",
            "strengths": [],
            "weaknesses": [],
            "risks": [],
            "ambiguities": [],
            "evidence_refs": [],
            "confidence": 0.8,
            "status": "ok",
        },
        "analysis_runtime": {
            "model": "gpt-5.4-2026-03-05",
            "reasoning_effort": "none",
            "provider": "openai",
            "latency_ms": 10,
            "status": "ok",
            "error_code": "",
        },
    }


def test_agent_api_integration(monkeypatch):

    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)

    # disable logging service — patch at all import sites and the Redis client
    _noop_log = lambda *args, **kwargs: None
    monkeypatch.setattr("shared.logging.log_event", _noop_log)
    monkeypatch.setattr("services.matching.utils.log_event", _noop_log)
    monkeypatch.setattr("services.matching.app.log_event", _noop_log)
    # Also neuter the Redis client used by shared.logging
    import shared.logging as _shared_logging_mod
    class _FakeRedis:
        def rpush(self, *a, **kw): pass
        def expire(self, *a, **kw): pass
    monkeypatch.setattr(_shared_logging_mod, "r", _FakeRedis())

   
    monkeypatch.setattr(
        "services.matching.agent.MatchingAgent.execute",
        fake_execute
    )

    client = TestClient(matching_app_module.app)

    payload = {
        "candidate_profile": {
            "skills": "python,java,aws",
            "years_experience": 5,
            "education_level": "bachelor",
            "school": "MIT"
        },
        "structured_job_requirements": {
            "mandatory_skills": "python,sql",
            "preferred_skills": "aws,docker",
            "job_seniority": "mid",
            "job_position": "Backend Engineer",
            "job_summary": "Backend development"
        }
     }

    response = client.post("/run", json=payload, headers=_auth_headers())

    assert response.status_code == 200

    data = response.json()

    assert "matching_score" in data
    assert data["matching_score"]["score"] == 80


# ==========================================================
# Integration Test 3: Upstream Agent Integration
# ==========================================================

class SemiFakeLLM:
    """
    Semi-fake LLM:
    - Not actually generating tool selection
    - Calls the required tools in hardcoded order
    - Uses upstream agent payloads (candidate_profile, structured_job_requirements)
    - Returns deterministic scoring + reasoning
    """
    def __init__(self, candidate_profile, job_requirements):
        self.candidate_profile = candidate_profile
        self.job_req = job_requirements

    async def execute(self):
        from services.matching.tools import (
            missing_skills,
            skill_score,
            education_score,
            experience_score,
            final_score
        )

        # Get preferences / weights
        prefs = mock_prefs()

        # --- Step 1: Missing skills analysis ---

        missing_mandatory = missing_skills.func(
            candidate_skills=self.candidate_profile["skills"],
            job_skills=self.job_req["mandatory_skills"],
            mandatory=True
        )["missing"]

        missing_preferred = missing_skills.func(
            candidate_skills=self.candidate_profile["skills"],
            job_skills=self.job_req["preferred_skills"],
            mandatory=False
        )["missing"]


        # --- Step 2: Skills scoring ---
        skills_mandatory = skill_score.func(
            candidate_skills=self.candidate_profile["skills"],
            job_skills=self.job_req["mandatory_skills"],
            mandatory=True
        )["score"]

        skills_preferred = skill_score.func(
            candidate_skills=self.candidate_profile["skills"],
            job_skills=self.job_req["preferred_skills"],
            mandatory=False
        )["score"]

        # --- Step 3: Experience scoring ---
        experience_score_val = experience_score.func(
            candidate_years=self.candidate_profile["experience_years"],
            exp_summary=self.candidate_profile["experience_summary"],
            job_seniority=self.job_req["experience_level"],
            job_summary=self.job_req["summary"],
            job_position=self.job_req["position"]
        )["score"]

        # --- Step 4: Education scoring ---
        education_score_val = education_score.func(
            self.candidate_profile["education_level"],
            self.candidate_profile["school"]
        )["score"]

        # --- Step 5: Final score ---
        total = final_score.func(
            skills_mandatory,
            skills_preferred,
            experience_score_val,
            education_score_val
        )

        # --- Step 6: Assemble response ---
        matching_score = {
            "score": total["total_score"],
            "score_components": {
                "mandatory": {"score": skills_mandatory, "weight": prefs["skills_mandatory"]},
                "preferred": {"score": skills_preferred, "weight": prefs["skills_preferred"]},
                "experience": {"score": experience_score_val, "weight": prefs["experience"]},
                "education": {"score": education_score_val, "weight": prefs["education"]}
            },
            "missing_skills": {
                "mandatory": missing_mandatory,
                "preferred": missing_preferred
            },
            "reasoning": "Candidate shows good skill match."
        }

        return {
            "matching_score": matching_score,
            "review": {
                "persona_role": "Matching",
                "persona_version": "matching_v1",
                "summary": "Matching review completed.",
                "detailed_remarks": "Candidate shows good skill match.",
                "strengths": [],
                "weaknesses": [],
                "risks": [],
                "ambiguities": [],
                "evidence_refs": [],
                "confidence": 0.8,
                "status": "ok",
            },
            "analysis_runtime": {
                "model": "gpt-5.4-2026-03-05",
                "reasoning_effort": "none",
                "provider": "openai",
                "latency_ms": 10,
                "status": "ok",
                "error_code": "",
            },
        }

# Simulated Resume Analysis Agent
def fake_resume_agent(resume):
    return {
            "candidate_profile": {
                "skills": "python,java,aws",
                "experience_years": 5,
                "education_level": "bachelor",
                "school": "MIT",
                "experience_summary": "Developed backend APIs"
            }
        }

# Simulated Job Requirements Agent
def fake_job_requirements_agent(job):
    return  {
            "structured_job_requirements": {
                "mandatory_skills": "python,sql",
                "preferred_skills": "aws,docker,kubernetes",
                "experience_level": "mid",
                "position": "Backend Engineer",
                "summary": "Backend development"
            }
        }

# Integration test using upstream agents and semi-fake LLM
def test_matching_with_upstream_agents(monkeypatch):

    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)

    # mock preference backend service
    monkeypatch.setattr("services.matching.tools.get_preferences", mock_prefs) 
    monkeypatch.setattr("services.matching.tools.get_preferences", mock_prefs) 

    # mock LLM
    monkeypatch.setattr("services.matching.tools.get_llm", lambda: FakeExpLLM()) 

    # mock ranking service
    monkeypatch.setattr("services.matching.tools.get_university_ranking", lambda _: 8) 

    # disable logging service
    monkeypatch.setattr("services.matching.utils.log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr("services.matching.app.log_event", lambda *args, **kwargs: None)


    # Monkeypatch the main agent execute to use semi-fake LLM
    async def fake_execute(self, state):
        llm = SemiFakeLLM(
            candidate_profile=state["candidate_profile"],
            job_requirements=state["structured_job_requirements"]
        )
        return await llm.execute()

    monkeypatch.setattr(
        "services.matching.agent.MatchingAgent.execute",
        fake_execute
    )

    client = TestClient(matching_app_module.app)

    #Simulate upstream agents
    resume_output = fake_resume_agent("resume text")
    job_output = fake_job_requirements_agent("job description")

    payload = {
       **resume_output, **job_output
    }

    response = client.post("/run", json=payload, headers=_auth_headers())
    assert response.status_code == 200

    data = response.json()

    assert data["matching_score"]["score"] == pytest.approx(57.67)

    components = data["matching_score"]["score_components"]

    assert components["mandatory"]["score"] == pytest.approx(20)
    assert components["preferred"]["score"] == pytest.approx(6.67, rel=1e-2)
    assert components["experience"]["score"] == pytest.approx(15)
    assert components["education"]["score"] == pytest.approx(16)

    assert data["matching_score"]["missing_skills"]["mandatory"] == "sql"
    assert data["matching_score"]["missing_skills"]["preferred"] == "docker, kubernetes"