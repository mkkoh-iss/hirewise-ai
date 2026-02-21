from langchain_core.tools import tool
from typing import Dict, Any, List
from ddgs import DDGS
from redis import Redis
import os
import json
from openai import OpenAI

try:
    from langchain_openai import ChatOpenAI
except Exception:  # noqa: BLE001 - optional dependency in local/container builds
    ChatOpenAI = None

PREF_KEY = "candidate_scoring_weights"
BASE_WEIGHTS = {"skills_mandatory": 40, "skills_preferred":20, "experience": 20, "education": 20}


class _OpenAIInvoker:
    def __init__(self, api_key: str, model: str):
        self._client = OpenAI(api_key=api_key)
        self._model = model

    def invoke(self, prompt: str):
        response = self._client.responses.create(
            model=self._model,
            input=prompt,
            max_output_tokens=300,
            temperature=0,
        )
        text = getattr(response, "output_text", "") or ""
        return type("_Result", (), {"content": text})()

def get_preferences():
    default = {
        "skills_mandatory": BASE_WEIGHTS["skills_mandatory"],
        "skills_preferred": BASE_WEIGHTS["skills_preferred"],
        "experience": BASE_WEIGHTS["experience"],
        "education": BASE_WEIGHTS["education"],
    }
    try:
        r = get_redis_client()
        data = r.get(PREF_KEY)
        if not data:
            return default
        return json.loads(data)
    except Exception:
        return default

def set_preferences(new_prefs: dict):
    try:
        r = get_redis_client()
        r.set(PREF_KEY, json.dumps(new_prefs))
    except Exception:
        return


@tool
def missing_skills(candidate: str, job_skills: str, mandatory: bool) -> Dict:
    """Return missing skills from mandatory or preferred list."""

    c = {s.strip().lower() for s in candidate.split(",") if s.strip()}
    r = {s.strip().lower() for s in job_skills.split(",") if s.strip()}
    missing = sorted(r - c)

    return {
        "missing": ", ".join(missing),
        "mandatory": mandatory
    }

@tool
def skill_score(candidate: str, job_skills: str, mandatory: bool) -> Dict:
    """Score candidate skills against job skills."""
    
    prefs = get_preferences()
    weight_key = "skills_mandatory" if mandatory else "skills_preferred"
    weight = prefs.get(weight_key, BASE_WEIGHTS[weight_key])

    c = {s.strip().lower() for s in candidate.split(",") if s.strip()}
    r = {s.strip().lower() for s in job_skills.split(",") if s.strip()}

    if not r:
        return {"score": 0, "mandatory": mandatory}

    matched = len(c & r)
    total = len(r)

    ratio = matched / total
    score = ratio * weight

    return {
        "score": round(score, 2),
        "mandatory": mandatory
    }


@tool
def experience_score(candidate_years: int, exp_summary: str, job_seniority: str, job_summary: str, job_position: str) -> Dict:
    """
    Score qualitative experience relevance (0-20) with sub-scores:
    - relevance: 0-10
    - seniority: 0-5 (weighted by years if relevant)
    - impact: 0-5
    Returns total score and breakdown.
    """
    
    prompt = f"""
    You are an expert recruiter evaluating a candidate's experience for a job.
    Job:
    - Role: {job_position}
    - Summary: {job_summary}
    - Seniority: {job_seniority}
    
    Candidate:
    - Experience Summary: {exp_summary}
    - Years of experience: {candidate_years}
    
    Score using these sub-scores:
    - "relevance" (0-10): How well the experience matches the role.
    - "seniority" (0-5): Leadership, ownership, and seniority signals; consider years of experience and job seniority fit, but do not exceed the range.
    - "impact" (0-5): Company/project quality and impact.
    
    Return a JSON object ONLY in this format:
    {{
      "relevance": number,
      "seniority": number,
      "impact": number
    }}
    
    Notes:
    - Ensure sub-scores are within the specified ranges.
    - Return valid JSON only.
    """
    
    try:
        llm = get_llm()
        response = llm.invoke(prompt)
    except Exception:
        response = type("_Result", (), {"content": ""})()

    try:
        data = json.loads(response.content.strip())
    except:
        data = {"relevance": 0, "seniority": 0, "impact": 0}


    relevance = min(max(data.get("relevance", 0), 0), 10)
    seniority = min(max(data.get("seniority", 0), 0), 5)
    impact = min(max(data.get("impact", 0), 0), 5)

    prefs = get_preferences()
    weight = prefs.get("experience", BASE_WEIGHTS["experience"])

    relevance_scaled = (relevance / 20) * weight
    seniority_scaled = (seniority / 20) * weight
    impact_scaled = (impact / 20) * weight

    total = relevance_scaled + seniority_scaled + impact_scaled

    return {
        "score": round(total, 2),
        "breakdown": {
            "relevance": round(relevance_scaled, 2),
            "seniority": round(seniority_scaled, 2),
            "impact": round(impact_scaled, 2)
        }
    }



@tool
def education_score(level: str, school: str) -> Dict:
    """Score education level and university ranking"""

    max_score = 20
    score = 0

    level = level.lower()
    is_grad = True

    # -------- Education Level Score (max 10) --------
    if level in ["phd", "doctorate"]:
        score += 10
    elif level in ["master", "masters"]:
        score += 8
    elif level in ["degree", "bachelor", "bachelors"]:
        score += 6
    else:
        is_grad = False
        score += 2

    # -------- University Ranking Score (max 10) --------
    if is_grad and school:

        try:
            rank = get_university_ranking(school)
        except Exception:
            rank = -1

        if rank == -1:
            uni_score = 4  # fallback
        elif rank <= 10:
            uni_score = 10
        elif rank <= 50:
            uni_score = 9
        elif rank <= 100:
            uni_score = 8
        elif rank <= 200:
            uni_score = 7
        elif rank <= 500:
            uni_score = 5
        else:
            uni_score = 3

        score += uni_score
    
    prefs = get_preferences()
    weight = prefs.get("education", BASE_WEIGHTS["education"])
    
    base_score = score / 20  # normalize
    final_score = base_score * weight

    return {"score": round(final_score, 2)}


def get_university_ranking(university_name: str):
    
    cached = get_cached_ranking(normalize_university_name(university_name))

    if cached is not None:
        print(" -- Cached Ranking:", cached)
        return cached


    query = f"{university_name} latest QS ranking"

    with DDGS() as ddgs:
        results = list(ddgs.text(query, max_results=3, impersonate="edge"))

    print("\n", " -- Web Search Results:", results, "\n")

    rank = extract_ranking_with_llm(university_name, results)
    print(" -- LLM-parsed Ranking:", rank)

    if rank != -1:
        set_cached_ranking(normalize_university_name(university_name), rank)
    else:
        print(" -- Skipping cache (rank = -1, unsure result)")
    
    return rank


def normalize_university_name(name: str) -> str:
    return name.strip().lower()

def get_redis_client():
    redis_url = (
        os.getenv("REDIS_URL_LOCAL")
        or os.getenv("REDIS_URL")
        or "redis://redis:6379/0"
    )
    return Redis.from_url(redis_url, decode_responses=True)

def get_cached_ranking(university_name: str):
    try:
        r = get_redis_client()
        value = r.get(f"ranking:{university_name}")
        if value is None:
            return None
        return int(value)
    except Exception:
        return -1


def set_cached_ranking(university_name: str, ranking: str):
    try:
        r = get_redis_client()
        r.setex(f"ranking:{university_name}", 86400, ranking)
    except Exception:
        return


def extract_ranking_with_llm(university_name: str, search_results: list):
    combined_text = " ".join([r["body"] for r in search_results])
    
    prompt = f""" 
    You are extracting university ranking.
    Task:
    Find the latest QS world ranking of {university_name}.
     
    Rules:
    - Return ONLY a number (e.g. 8)
    - If multiple numbers appear, choose the most likely ranking
    - If unsure, return -1
    Text:
    {combined_text}
    """
    try:
        llm = get_llm()
        response = llm.invoke(prompt)
    except Exception:
        return -1

    try:
        return int(response.content.strip())
    except:
        return -1


def get_llm():
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY not found")
    model = os.getenv("MATCHING_LLM_MODEL", "gpt-4o-mini")
    if ChatOpenAI is not None:
        return ChatOpenAI(api_key=api_key, model=model)
    return _OpenAIInvoker(api_key=api_key, model=model)


@tool
def final_score(mandatory: float,
                preferred: float,
                experience: float,
                education: float) -> Dict:
    """Aggregate all score components."""
    
    total = mandatory + preferred + experience + education

    return {
        "total_score": round(total, 2),
        "components": {
            "mandatory": mandatory,
            "preferred": preferred,
            "experience": experience,
            "education": education
        }
    }


tools = [missing_skills, skill_score, experience_score, education_score, final_score]
tools_dict = {t.name: t for t in tools}
