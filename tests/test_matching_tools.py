import pytest
from services.matching.tools import skill_score, missing_skills, final_score, education_score, experience_score

def mock_prefs():
    return {
        "skills_mandatory": 40,
        "skills_preferred": 20,
        "experience": 30,
        "education": 10,
    }

# ==========================================================
# Unit Tests for skill_score tool
# ==========================================================

def test_skill_score_mandatory(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    result = skill_score.func(
        candidate_skills="python, java",
        job_skills="python, sql",
        mandatory=True
    )

    expected_matched = 1
    expected_total = 2
    expected_ratio = expected_matched / expected_total
    expected_score = expected_ratio * result["weight"]

    assert result["score"] == pytest.approx(expected_score)


def test_skill_score_preferred(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    result = skill_score.func(
        candidate_skills="python, java",
        job_skills="python, sql",
        mandatory=False
    )

    expected_matched = 1
    expected_total = 2
    expected_ratio = expected_matched / expected_total
    expected_score = expected_ratio * result["weight"]

    assert result["score"] == pytest.approx(expected_score)
    

def test_skill_score_no_job_skills(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    result = skill_score.func(
        candidate_skills="python,java",
        job_skills="",
        mandatory=True
    )

    assert result["score"] == 0    

def test_skill_score_not_exceed_weight(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    result = skill_score.func(
        candidate_skills="python,java,sql",
        job_skills="python",
        mandatory=True
    )

    assert result["score"] <= result["weight"]

# ==========================================================
# Unit Tests for education_score tool
# ==========================================================

def test_education_score_top_university(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    monkeypatch.setattr(
        "services.matching.tools.get_university_ranking",
        lambda school: 8
    )

    result = education_score.func("bachelor", "National University of Singapore")
    expected_raw = 6 + 10
    expected_score = (expected_raw / 20) * result["weight"]

    assert result["score"] == pytest.approx(expected_score)


def test_education_score_mid_university(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    monkeypatch.setattr(
        "services.matching.tools.get_university_ranking",
        lambda school: 123
    )

    result = education_score.func("bachelor", "Georgia Institute of Technology")
    expected_raw = 6 + 7
    expected_score = (expected_raw / 20) * result["weight"]

    assert result["score"] == pytest.approx(expected_score)



def test_education_score_phd(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    monkeypatch.setattr(
        "services.matching.tools.get_university_ranking",
        lambda school: 8
    )

    result = education_score.func("phd", "National University of Singapore")
    expected_raw = 10 + 10
    expected_score = (expected_raw / 20) * result["weight"]

    assert result["score"] == pytest.approx(expected_score)


def test_education_score_non_graduate(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    result = education_score.func("diploma", "Harvard University")
    expected_raw = 2
    expected_score = (expected_raw / 20) * result["weight"]

    assert result["score"] == pytest.approx(expected_score)


def test_education_score_not_exceed_weight(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    monkeypatch.setattr(
        "services.matching.tools.get_university_ranking",
        lambda school: 8
    )

    result = education_score.func("bachelor", "National University of Singapore")

    assert result["score"] <= result["weight"]

def test_education_score_ranking_unknown(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    monkeypatch.setattr(
        "services.matching.tools.get_university_ranking",
        lambda _: -1
    )

    result = education_score.func("degree", "Unknown University")

    expected_raw = 6 + 4
    expected_score = (expected_raw / 20) * result["weight"]

    assert result["score"] == pytest.approx(expected_score)

# ==========================================================
# Unit Tests for experience_score tool
# ==========================================================

class FakeLLM:
    def invoke(self, prompt):
        class Response:
            content = '{"relevance": 8, "seniority": 4, "impact": 3}'
        return Response()


def test_experience_score(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    monkeypatch.setattr(
        "services.matching.tools.get_llm",
        lambda: FakeLLM()
    )

    result = experience_score.func(
        candidate_years=5,
        exp_summary="Developed backend APIs",
        job_seniority="mid",
        job_summary="Backend developer role",
        job_position="Backend Engineer"
    )

    expected_relevance = 8
    expected_seniority = 4
    expected_impact = 3
    
    expected_relevance_scaled = (expected_relevance / 20) * result["weight"]
    expected_seniority_scaled = (expected_seniority / 20) * result["weight"]
    expected_impact_scaled = (expected_impact / 20) * result["weight"]

    expected_total = expected_relevance_scaled + expected_seniority_scaled + expected_impact_scaled

    assert result["score"] == pytest.approx(expected_total)
    assert "breakdown" in result


def test_experience_score_not_exceed_weight(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    monkeypatch.setattr(
        "services.matching.tools.get_llm",
        lambda: FakeLLM()
    )

    result = experience_score.func(
        candidate_years=4,
        exp_summary="Developed backend APIs",
        job_seniority="mid",
        job_summary="Backend developer role",
        job_position="Backend Engineer"
    )

    assert result["score"] <= result["weight"]


class BadLLM:
    def invoke(self, prompt):
        class Response:
            content = "invalid json"
        return Response()


def test_experience_score_invalid_json(monkeypatch):

    monkeypatch.setattr(
        "services.matching.tools.get_preferences",
        mock_prefs
    )

    monkeypatch.setattr(
        "services.matching.tools.get_llm",
        lambda: BadLLM()
    )

    candidate_years = 3
    result = experience_score.func(
        candidate_years=candidate_years,
        exp_summary="Worked on projects",
        job_seniority="junior",
        job_summary="Software role",
        job_position="Developer"
    )

    fallback_relevance_scaled = (5  / 20) * result["weight"]
    fallback_seniority_scaled = (min(candidate_years, 5) / 20) * result["weight"]
    fallback_impact_scaled = (2 / 20) * result["weight"]

    fallback_total = fallback_relevance_scaled + fallback_seniority_scaled + fallback_impact_scaled

    assert result["score"] == fallback_total

# ==========================================================
# Unit Tests for missing_skills tool
# ==========================================================

def test_missing_skills():
    result = missing_skills.func(
        candidate_skills="python,java",
        job_skills="python,sql",
        mandatory=True
    )

    assert "sql" in result["missing"]

def test_missing_skills_none():
    result = missing_skills.func(
        candidate_skills="python,sql",
        job_skills="python,sql",
        mandatory=True
    )

    assert result["missing"] == ""


# ==========================================================
# Unit Test for final_score tool
# ==========================================================

def test_final_score():
    result = final_score.func(20, 10, 15, 10)

    assert result["total_score"] == 55
