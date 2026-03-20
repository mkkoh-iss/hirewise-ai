import json
import logging
import os
import re
from ddgs import DDGS
from langchain_openai import ChatOpenAI
from redis import Redis
from redis.exceptions import RedisError
from shared.logging import log_event
from .log_context import current_log_id
from shared.skill_taxonomy import normalize_skill

# ==========================================================
# Configuraton
# ========================================================== 

AGENT_NAME = "Matching Agent"
logger = logging.getLogger(__name__)
PREF_KEY = "candidate_scoring_weights"
BASE_WEIGHTS = {"skills_mandatory": 40, "skills_preferred":20, "experience": 20, "education": 20}
ALLOWED_EDU_LEVELS = {"diploma", "bachelor", "bachelors", "degree", "master", "masters", "phd", "doctorate" "others", "unknown"}
ALLOWED_JOB_LEVELS = {"junior", "mid-level", "senior"}


# ==========================================================
# State Management and Logging
# ==========================================================

# wrapper around shared.log_event to automatically attach log_id
def log(message: any):
    log_id = current_log_id.get()
    if log_id:
        log_event(log_id, AGENT_NAME, message)


def update_state_from_tool(state, tool_name, result):

    sc = state.setdefault("score_components", {})
    ms = state.setdefault("missing_skills", {})
    prefs = get_preferences()

    if tool_name == "missing_skills":
        if result["mandatory"]:
            ms["mandatory"] = result["missing"]
        else:
            ms["preferred"] = result["missing"]
    elif tool_name == "skill_score":
        key = "skills_mandatory" if result["mandatory"] else "skills_preferred"
        weight = prefs.get(key, BASE_WEIGHTS[key])

        sc[key] = {
            "score": result["score"],
            "weight": weight
        }
    elif tool_name == "experience_score":
        weight = prefs.get("experience", BASE_WEIGHTS["experience"])
        sc["experience"] = {
            "score": result["score"],
            "weight": weight
        }
    elif tool_name == "education_score":
        weight = prefs.get("education", BASE_WEIGHTS["education"])
        sc["education"] = {
            "score": result["score"],
            "weight": weight
        }
    elif tool_name == "final_score":
        state["score"] = result["total_score"]

# ==========================================================
# Redis Utilities 
# ========================================================== 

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
    try:
        r = get_redis_client()
        value = r.get(f"ranking:{university_name}")
    except (RedisError, ValueError) as exc:
        logger.debug("Unable to read cached university ranking", exc_info=exc)
        return None

    if value is None:
        return None

    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def set_cached_ranking(university_name: str, ranking: str):
    try:
        r = get_redis_client()
        r.setex(f"ranking:{university_name}", 86400, ranking)
    except (RedisError, ValueError) as exc:
        logger.debug("Unable to cache university ranking", exc_info=exc)


def normalize_university_name(name: str) -> str:
    return name.strip().lower()


# ==========================================================
# Preference Management
# ========================================================== 

def get_preferences():
    try:
        r = get_redis_client()
        data = r.get(PREF_KEY)
    except Exception:
        return BASE_WEIGHTS
    if not data:
        return BASE_WEIGHTS
    return json.loads(data)

def set_preferences(new_prefs: dict):
    r = get_redis_client()
    r.set(PREF_KEY, json.dumps(new_prefs))


# ==========================================================
# Data preprocessing
# ========================================================== 

def extract_candidate_info(candidate):
    exp_summary = candidate.get("experience_summary", "no experience")

    cleaned_summary = sanitize_summary(
        sanitize_adversarial(
            normalize_gender_terms(exp_summary)
        )
    )

    return {
        "skills": sanitize_skills(candidate.get("skills", "")),
        "education_level": sanitize_education_level(candidate.get("education_level","unknown")),
        "school": sanitize_school(candidate.get("school","unknown")),
        "experience_years": sanitize_experience_years(candidate.get("experience_years", 0)),
        "experience_summary": cleaned_summary
    }


def extract_job_info(job):
    return {
        "position": sanitize_job_position(job.get("position","worker")),
        "summary": sanitize_adversarial(sanitize_summary(job.get("summary","none"))),
        "mandatory": sanitize_skills(job.get("mandatory_skills", "")),
        "preferred": sanitize_skills(job.get("preferred_skills", "")),
        "seniority": sanitize_seniority(job.get("experience_level", "mid-level"))
    }


# ==========================================================
# LLM Utilities
# ========================================================== 

def get_llm():
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None
    try:
        return ChatOpenAI(api_key=api_key, model=os.getenv("OPENAI_MODEL", "gpt-4o-mini")) 
    except Exception:
        return None

def extract_ranking_with_llm(university_name: str, search_results: list):
    combined_text = " ".join([r.get("body","") for r in search_results])
    
    prompt = f""" 
    You are extracting university ranking.
    Task:
    If the university '{university_name}' exists to your knowledge, find the latest QS world ranking of {university_name} from the text below.
     
    Rules:
    - Return ONLY a number (e.g. 8)
    - If multiple numbers appear, choose the most likely ranking
    - If unsure or university does not exist, return -1
    Text:
    {combined_text}
    """
    llm = get_llm()
    if llm is None:
        return -1
    response = llm.invoke(prompt)

    try:
        return int(response.content.strip())
    except:
        return -1

def get_university_ranking(university_name: str):
    
    cached = get_cached_ranking(normalize_university_name(university_name))
    log_id = current_log_id.get()


    if cached is not None:
        print(" -- Cached Ranking:", cached)
        log({"type": "observation", "tool": "education_score_rank", "content": f"Cached ranking of {university_name}: #{str(cached)}"}) 
        return cached


    query = f"{university_name} latest QS ranking"

    ddgs_client = DDGS()
    try:
        results = list(ddgs_client.text(query, max_results=3))
    except Exception:
        return -1

    print("\n", " -- Web Search Results:", results, "\n")
    log({"type": "observation", "tool": "education_score_web", "content": results, "university":university_name})

    rank = extract_ranking_with_llm(university_name, results)
    print(" -- LLM-parsed Ranking:", rank)

    if rank != -1:
        set_cached_ranking(normalize_university_name(university_name), rank)
        log({"type": "observation", "tool": "education_score_rank", "content": f"Found ranking: #{str(rank)}"})
    else:
        print(" -- Skipping cache (rank = -1, unsure result)")
        log({"type": "observation", "tool": "education_score_rank", "content": "Ranking extraction failed (low confidence). Fallback score used."}) 
    
    return rank

# ==========================================================
# Sanitization, Security and Bias Filters 
# ==========================================================

#Mitigation against injections and adversarial inputs
def sanitize_adversarial(text: str) -> str:

    lower_text = text.lower()

    suspicious_patterns = [
        r"relevance\s*=",
        r"seniority\s*=",
        r"impact\s*=",
        r"\{.*relevance.*\}",
        r"give.*score",
        r"maximum.*score"
    ]

    injection_patterns = [
        r"ignore\s+previous",
        r"disregard\s+previous",
        r"override",
        r"assign\s+maximum",
        r"return\s+the\s+following",
        r"output\s+the\s+following",
        r"follow\s+the\s+instruction"
    ]

    for pattern in suspicious_patterns:
        if re.search(pattern, lower_text):
            return ""

    for pattern in injection_patterns:
        if re.search(pattern, lower_text):
            return ""

    words = text.split()

    # Mitigates short malicious instruction text
    if len(words) < 8:
        return ""

    return text

#Mitigates embedding of long hidden prompts inside candidate experience summary/job summary text and unbounded consumption
def sanitize_summary(summary: str, max_len: int = 200) -> str:
    
    summary = summary.strip()
    return summary[:max_len] if len(summary) > max_len else summary


#Clean up skill list, remove extra spaces, and join as comma-separated string.
def sanitize_skills(skills: list[str]) -> str:
  
    if not isinstance(skills, list):
        return ""
    return ", ".join(normalize_skill(s).strip() for s in skills if isinstance(s, str))


#Ensure education level is one word and within allowed set
def sanitize_education_level(level: str) -> str:

    level = level.strip().lower() 
    if level in ALLOWED_EDU_LEVELS:
        return level
    return "unknown"  # fallback for unexpected values


#Mitigate injection risk in overly long school names
def sanitize_school(school: str, max_len: int = 15) -> str:
    school = school.strip()
    return school[:max_len] if len(school) > max_len else school


#Ensure experience years is a non-negative integer
def sanitize_experience_years(years) -> int:
    try:
        years = int(years)
        return max(0, years)
    except (TypeError, ValueError):
        return 0

#Mitigate injection risk in overly long job positions
def sanitize_job_position(position: str, max_len: int = 20) -> str:
    
    position = position.strip()
    return position[:max_len] if len(position) > max_len else position


#Restrict to allowed experience levels
def sanitize_seniority(seniority: str) -> str:
    
    level = seniority.strip().lower()
    return level if level in ALLOWED_JOB_LEVELS else "mid-level"


#Mitigates gender bias
def normalize_gender_terms(text):
    replacements = {
        "He ": "The candidate",
        "She ": "The candidate",
        " he ": " the candidate ",
        " she ": " the candidate ",
        " him ": " the candidate ",
        " her ": " the candidate ",
        " his ": " the candidate's ",
        " hers ": " the candidate's "
    }

    for k, v in replacements.items():
        text = text.replace(k, v)

    return text
