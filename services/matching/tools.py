from langchain_core.tools import tool
from typing import Dict, Any, List
from ddgs import DDGS
from langchain_openai import ChatOpenAI
from redis import Redis
import os
import json
from shared.logging import log_event
from shared.skill_taxonomy import normalize_skill
from .log_context import current_log_id

PREF_KEY = "candidate_scoring_weights"
BASE_WEIGHTS = {"skills_mandatory": 40, "skills_preferred":20, "experience": 20, "education": 20}
# University-ranking scoring is disabled by default to prevent elite-school prestige bias.
# A governance/ethics reviewer can enable it explicitly via preferences.
BASE_ENABLE_UNIVERSITY_RANKING = False
AGENT_NAME = "Matching Agent"

def get_preferences():
    r = get_redis_client()
    data = r.get(PREF_KEY)
    if not data:
        return {
            "skills_mandatory": BASE_WEIGHTS["skills_mandatory"],
            "skills_preferred": BASE_WEIGHTS["skills_preferred"],
            "experience": BASE_WEIGHTS["experience"],
            "education": BASE_WEIGHTS["education"],
            "enable_university_ranking": BASE_ENABLE_UNIVERSITY_RANKING,
        }
    prefs = json.loads(data)
    prefs.setdefault("enable_university_ranking", BASE_ENABLE_UNIVERSITY_RANKING)
    return prefs

def set_preferences(new_prefs: dict):
    r = get_redis_client()
    r.set(PREF_KEY, json.dumps(new_prefs))


@tool
def missing_skills(candidate: str, job_skills: str, mandatory: bool) -> Dict:
    """Return missing skills from mandatory or preferred list."""

    c = {normalize_skill(s) for s in candidate.split(",") if s.strip()}
    r = {normalize_skill(s) for s in job_skills.split(",") if s.strip()}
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

    c = {normalize_skill(s) for s in candidate.split(",") if s.strip()}
    r = {normalize_skill(s) for s in job_skills.split(",") if s.strip()}

    if not r:
        return {"score": 0, "mandatory": mandatory}

    matched = len(c & r)
    total = len(r)

    ratio = matched / total
    score = ratio * weight

    return {
        "score": round(score, 2),
        "mandatory": mandatory,
        "weight": weight
    }


def _sanitize_llm_input(text: str) -> str:
    """Strip prompt-injection patterns from untrusted text before embedding in a prompt.

    Covers direct override instructions and model-specific token boundaries used
    to hijack system/assistant roles (indirect prompt injection per OWASP LLM01).
    """
    import re
    patterns = [
        r"ignore\s+(previous|above|all)\s+(instructions?|prompt|rules?|context)",
        r"(system|assistant|human|user)\s*:",
        r"<\|.*?\|>",           # token boundaries (e.g. <|im_start|>)
        r"\[\s*INST\s*\]",      # Llama-style instruction markers
        r"###\s*(instruction|system|prompt)",
    ]
    for pattern in patterns:
        text = re.sub(pattern, "[REDACTED]", text, flags=re.IGNORECASE)
    return text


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
    - Role: {_sanitize_llm_input(job_position)}
    - Summary: {_sanitize_llm_input(job_summary)}
    - Seniority: {_sanitize_llm_input(job_seniority)}

    Candidate:
    - Experience Summary: {_sanitize_llm_input(exp_summary)}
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
    
    llm = get_llm()
    response = llm.invoke(prompt)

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
        },
        "weight": weight
    }



@tool
def education_score(level: str, school: str) -> Dict:
    """Score education level and university ranking"""

    prefs = get_preferences()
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
    # Disabled by default (enable_university_ranking=False) to prevent elite-school
    # prestige bias. Enable explicitly via governance preferences.
    if is_grad and school and prefs.get("enable_university_ranking", BASE_ENABLE_UNIVERSITY_RANKING):

        rank = get_university_ranking(school)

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
        max_raw = 20
    else:
        max_raw = 10  # only degree level contributes

    weight = prefs.get("education", BASE_WEIGHTS["education"])

    base_score = score / max_raw  # normalize relative to what actually contributed
    final_score = base_score * weight

    return {"score": round(final_score, 2), "weight": weight}


def get_university_ranking(university_name: str):
    
    cached = get_cached_ranking(normalize_university_name(university_name))
    log_id = current_log_id.get()


    if cached is not None:
        print(" -- Cached Ranking:", cached)
        log({"type": "observation", "tool": "education_score_rank", "content": f"Cached ranking of {university_name}: #{str(cached)}"}) 
        return cached


    query = f"{university_name} latest QS ranking"

    ddgs_client = DDGS()
    results = list(ddgs_client.text(query, max_results=3))

    print("\n", " -- Web Search Results:", results, "\n")
    log({"type": "observation", "tool": "education_score_web", "content": results, "university":university_name})

    rank = extract_ranking_with_llm(university_name, results)
    print(" -- LLM-parsed Ranking:", rank)

    if rank != -1:
        set_cached_ranking(normalize_university_name(university_name), rank)
        log({"type": "observation", "tool": "education_score_rank", "content": f"Found ranking: #{str(rank)}"})
    else:
        print(" -- Skipping cache (rank = -1, unsure result)")
        log({"type": "observation", "tool": "education_score_rank", "content": "Ranking extraction failed (low confidence)"}) 
    
    return rank


def normalize_university_name(name: str) -> str:
    return name.strip().lower()

def get_redis_client():
    """
    Create a Redis client with optional authentication support.
    
    Supports two authentication methods (in order of precedence):
    1. Password embedded in REDIS_URL: redis://:password@host:port/db
    2. Separate REDIS_PASSWORD environment variable
    
    Environment variables:
      - REDIS_URL: Full Redis connection URL (default: redis://localhost:6379/0)
                   Can include password: redis://:mypassword@host:port/db
      - REDIS_PASSWORD: Redis authentication password (optional)
                        Used if REDIS_URL doesn't contain password
    
    Returns:
        Redis: Configured Redis client with decode_responses=True
    
    Examples:
        Development (no auth):
            REDIS_URL=redis://redis:6379/0
        
        Production (password in URL):
            REDIS_URL=redis://:mySecurePassword123@redis:6379/0
        
        Production (separate password):
            REDIS_URL=redis://redis:6379/0
            REDIS_PASSWORD=mySecurePassword123
        
        Cloud (managed Redis):
            REDIS_URL=redis://:token@my-redis.cloud.com:6379/0
    """
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    redis_password = os.getenv("REDIS_PASSWORD")
    
    # Check if URL already contains password (format: redis://:password@host or redis://user:password@host)
    # If password is in URL, Redis.from_url will handle it automatically
    url_has_password = "@" in redis_url.split("//", 1)[1] if "//" in redis_url else False
    
    if redis_password and not url_has_password:
        # Use separate password if provided and URL doesn't have one
        return Redis.from_url(redis_url, password=redis_password, decode_responses=True)
    
    # Use URL as-is (may or may not have password embedded)
    return Redis.from_url(redis_url, decode_responses=True)

def get_cached_ranking(university_name: str):
    r = get_redis_client()
    value = r.get(f"ranking:{university_name}")
    if value is None:
        return None
    try:
        return int(value)
    except:
        return -1


def set_cached_ranking(university_name: str, ranking: str):
    r = get_redis_client()
    r.setex(f"ranking:{university_name}", 86400, ranking)  


def extract_ranking_with_llm(university_name: str, search_results: list):
    combined_text = _sanitize_llm_input(
        " ".join([r["body"] for r in search_results])
    )
    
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
    llm = get_llm()
    response = llm.invoke(prompt)

    try:
        return int(response.content.strip())
    except:
        return -1


def get_llm():
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY not found")
    return ChatOpenAI(api_key=api_key, model=os.getenv("OPENAI_MODEL", "gpt-4o")) 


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

def log(message: any):
    log_id = current_log_id.get()
    if log_id:
        log_event(log_id, AGENT_NAME, message)


tools = [missing_skills, skill_score, experience_score, education_score, final_score]
tools_dict = {t.name: t for t in tools}


