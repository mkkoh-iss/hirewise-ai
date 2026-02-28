import asyncio
import json
import logging
import re
import os
from typing import Dict, Any

from langchain_core.messages import SystemMessage, ToolMessage
from langgraph.prebuilt import ToolNode

from shared.scoring_profiles import DEFAULT_ROLE_FAMILY, infer_role_family, sanitize_role_family

from .state import AgentState
from .tools import tools_dict, tools, get_preferences, BASE_WEIGHTS

try:
    from langchain_openai import ChatOpenAI
except Exception:  # noqa: BLE001 - optional dependency fallback
    ChatOpenAI = None


tool_node = ToolNode(tools)
REQUIRED_SCORE_COMPONENTS = ("skills_mandatory", "skills_preferred", "experience", "education")
logger = logging.getLogger(__name__)
_LEARNABILITY_MARKERS = (
    "learned",
    "ramped",
    "migrated",
    "adapted",
    "cross-trained",
    "upskilled",
    "transitioned",
)
_COLLABORATION_MARKERS = (
    "collaborated",
    "partnered",
    "cross-functional",
    "mentored",
    "stakeholder",
    "team",
    "communicated",
)


def _estimate_text_signal(text: str, markers: tuple[str, ...], *, base: float, per_hit: float, cap: float) -> float:
    lowered = str(text or "").lower()
    hits = sum(1 for marker in markers if marker in lowered)
    return max(0.0, min(1.0, base + (hits * per_hit) + min(cap, len(re.findall(r"\b\d+(?:\.\d+)?%?\b", lowered)) * 0.03)))


def _build_fallback_reasoning(state: AgentState) -> str:
    score_components = state.get("score_components", {})
    eligibility = state.get("eligibility_components", {})
    mandatory = score_components.get("skills_mandatory", {})
    preferred = score_components.get("skills_preferred", {})
    experience = score_components.get("experience", {})
    education = score_components.get("education", {})
    capability = eligibility.get("capability_coverage", {})
    transferable = eligibility.get("transferable_readiness", {})
    experience_alignment = eligibility.get("experience_alignment", {})
    return (
        f"Capability coverage scored {capability.get('score', 0)}/{capability.get('weight', 30)}, "
        f"transferable readiness {transferable.get('score', 0)}/{transferable.get('weight', 20)}, "
        f"experience alignment {experience_alignment.get('score', 0)}/{experience_alignment.get('weight', 20)}. "
        f"Skill evidence remains informative with primary score {mandatory.get('score', 0)}/{mandatory.get('weight', BASE_WEIGHTS['skills_mandatory'])} and "
        f"additional score {preferred.get('score', 0)}/{preferred.get('weight', BASE_WEIGHTS['skills_preferred'])}. "
        f"Experience {experience.get('score', 0)}/{experience.get('weight', BASE_WEIGHTS['experience'])}, "
        f"education {education.get('score', 0)}/{education.get('weight', BASE_WEIGHTS['education'])}. "
        f"Overall fit score is {state.get('score', 0)}."
    )


def _run_deterministic_fallback(
    state: AgentState,
    candidate_extract: Dict[str, Any],
    job_extract: Dict[str, Any],
) -> AgentState:
    role_family = sanitize_role_family(job_extract.get("role_family"))
    missing_mandatory = tools_dict["missing_skills"].invoke(
        {
            "candidate": candidate_extract["skills"],
            "job_skills": job_extract["mandatory"],
            "mandatory": True,
        }
    )
    update_state_from_tool(state, "missing_skills", missing_mandatory)

    missing_preferred = tools_dict["missing_skills"].invoke(
        {
            "candidate": candidate_extract["skills"],
            "job_skills": job_extract["preferred"],
            "mandatory": False,
        }
    )
    update_state_from_tool(state, "missing_skills", missing_preferred)

    mandatory_score = tools_dict["skill_score"].invoke(
        {
            "candidate": candidate_extract["skills"],
            "job_skills": job_extract["mandatory"],
            "mandatory": True,
            "role_family": role_family,
            "hard_job_skills": job_extract["hard_mandatory"],
        }
    )
    update_state_from_tool(state, "skill_score", mandatory_score)

    preferred_score = tools_dict["skill_score"].invoke(
        {
            "candidate": candidate_extract["skills"],
            "job_skills": job_extract["preferred"],
            "mandatory": False,
            "role_family": role_family,
        }
    )
    update_state_from_tool(state, "skill_score", preferred_score)

    experience_score = tools_dict["experience_score"].invoke(
        {
            "candidate_years": int(float(candidate_extract["experience_years"] or 0)),
            "exp_summary": candidate_extract["experience_summary"],
            "job_seniority": job_extract["seniority"],
            "job_summary": job_extract["summary"],
            "job_position": job_extract["position"],
            "role_family": role_family,
        }
    )
    update_state_from_tool(state, "experience_score", experience_score)

    education_score = tools_dict["education_score"].invoke(
        {
            "level": candidate_extract["education_level"],
            "school": candidate_extract["school"],
            "role_family": role_family,
        }
    )
    update_state_from_tool(state, "education_score", education_score)
    experience_signals = (
        experience_score.get("signals") if isinstance(experience_score.get("signals"), dict) else {}
    )
    experience_alignment_signal = float(experience_signals.get("experience_alignment", 0.0) or 0.0)
    impact_evidence_signal = float(experience_signals.get("impact_evidence", 0.0) or 0.0)
    learnability_signal = _estimate_text_signal(
        candidate_extract.get("experience_summary", ""),
        _LEARNABILITY_MARKERS,
        base=0.2,
        per_hit=0.12,
        cap=0.15,
    )
    collaboration_signal = _estimate_text_signal(
        candidate_extract.get("experience_summary", ""),
        _COLLABORATION_MARKERS,
        base=0.25,
        per_hit=0.10,
        cap=0.18,
    )

    final = tools_dict["final_score"].invoke(
        {
            "mandatory": mandatory_score.get("score", 0),
            "preferred": preferred_score.get("score", 0),
            "experience": experience_score.get("score", 0),
            "education": education_score.get("score", 0),
            "role_family": role_family,
            "mandatory_hard_ratio": mandatory_score.get("hard_coverage_ratio", 1.0),
            "mandatory_hard_penalty": mandatory_score.get("hard_penalty", 0.0),
            "mandatory_match_points": mandatory_score.get("match_points", 0.0),
            "preferred_match_points": preferred_score.get("match_points", 0.0),
            "mandatory_total": mandatory_score.get("total", 0),
            "preferred_total": preferred_score.get("total", 0),
            "mandatory_transferable_matches": mandatory_score.get("transferable_matches", 0),
            "preferred_transferable_matches": preferred_score.get("transferable_matches", 0),
            "mandatory_exact_matches": mandatory_score.get("exact_matches", 0),
            "preferred_exact_matches": preferred_score.get("exact_matches", 0),
            "experience_alignment_signal": experience_alignment_signal,
            "impact_evidence_signal": impact_evidence_signal,
            "learnability_signal": learnability_signal,
            "collaboration_signal": collaboration_signal,
        }
    )
    update_state_from_tool(state, "final_score", final)
    state["role_family"] = role_family
    state["scoring_profile"] = str(mandatory_score.get("profile_id") or role_family)
    state["reasoning"] = _build_fallback_reasoning(state)
    return state


def _has_required_score_components(state: AgentState) -> bool:
    score_components = state.get("score_components")
    if not isinstance(score_components, dict):
        return False
    for component in REQUIRED_SCORE_COMPONENTS:
        payload = score_components.get(component)
        if not isinstance(payload, dict):
            return False
        if not isinstance(payload.get("score"), (int, float)):
            return False
    return isinstance(state.get("score"), (int, float))


async def matching_node(state: AgentState, max_turns=10) -> Dict[str, Any]:

     candidate = state.get("candidate_profile", {})
     job = state.get("structured_job_requirements", {})

     candidate_extract = extract_candidate_info(candidate)
     job_extract = extract_job_info(job)
     role_family = sanitize_role_family(job_extract.get("role_family"))
     prefs = get_preferences(role_family)
     
     system_prompt = f""" You are an expert recruiter evaluating candidate-job fit. 

            Candidate:
            Skills: {candidate_extract["skills"]}
            Education: {candidate_extract["education_level"]}
            School: {candidate_extract["school"]}
            Experience: {candidate_extract["experience_years"]}y
            Exeperience summary: {candidate_extract["experience_summary"]}

            Job:
            Summary: {job_extract["summary"]}
            Role: {job_extract["position"]}
            Role family: {role_family}
            Seniority: {job_extract["seniority"]}
            Primary skills: {job_extract["mandatory"]}
            Additional skills: {job_extract["preferred"]}
            
            Scoring weights:
            - Primary skill evidence: {prefs.get("skills_mandatory")}
            - Additional skill evidence: {prefs.get("skills_preferred")}
            - Experience: {prefs.get("experience")}
            - Education: {prefs.get("education")}
            
            Higher weight means the component is more important. The weight is also the maximum score for the component.
            
            Constraints:
            - Do NOT compute or assume any scores yourself
            - You MUST use tools to obtain all scores
            - You MUST call all required tools before final reasoning
            
            Required tools:
            1) missing_skills (mandatory)
            2) missing_skills (preferred)
            3) skill_score (mandatory)
            4) skill_score (preferred)
            5) experience_score
            6) education_score
            7) final_score
            
            If any of the above 7 tools is skipped, your answer is invalid.
            
            After calling final_score, output: 
            "Reasoning: <under 100 words>"
            
            When producing reasoning:
            - Do NOT list all scores sequentially.
            - Do NOT restate obvious information.
            - If you mention component score, also mention its weight (max score)
            - Focus on evaluation, not reporting. Your job is to judge candidate fit, not summarize scores.
            - Even if scores are provided by tools, you must critically interpret them. Do not blindly accept scores- explain what they imply about real-world fit.
            - If experience score breakdown is available, you may use it to enrich your reasoning. Breakdown includes:
                - relevance: How well the experience matches the role.
                - seniority: Leadership, ownership, years of experience and job seniority fit
                - impact: company/project quality and impact
            - Good reasoning is selective, not exhaustive.
            - Structure:
                1. Start with the MOST IMPORTANT factor (highest weight)
                2. Explain its impact on overall fit
                3. Mention supporting factors briefly
                4. Conclude with a clear judgment
            
     """
     api_key = os.getenv("OPENAI_API_KEY")
     if not api_key or ChatOpenAI is None:
        return _run_deterministic_fallback(state, candidate_extract, job_extract)

     model = os.getenv("MATCHING_LLM_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
     try:
        llm_timeout = max(1.0, float(os.getenv("MATCHING_LLM_TIMEOUT_SECS", "20")))
     except ValueError:
        llm_timeout = 20.0
     llm = ChatOpenAI(api_key=api_key, model=model, timeout=llm_timeout)
     llm_with_tools = llm.bind_tools(tools)
     
     messages = state.setdefault("messages", [])

     if not any(isinstance(m, SystemMessage) for m in messages):
        messages.insert(0, SystemMessage(content=system_prompt))
        
     for _ in range(max_turns):
        try:
            msg = await asyncio.wait_for(llm_with_tools.ainvoke(messages), timeout=llm_timeout + 2.0)
        except Exception:
            logger.exception("matching_node_llm_failed; falling back to deterministic scoring")
            return _run_deterministic_fallback(state, candidate_extract, job_extract)
        messages.append(msg)
        if not msg.tool_calls:
            if msg.content:
                full_text = msg.content
                match = re.search(r"Reasoning:\s*(.*)", full_text, re.DOTALL)
                if match:
                    reasoning = match.group(1).strip()
                else:
                    reasoning = full_text.strip()
                state["reasoning"] = reasoning
            break
        for tc in msg.tool_calls:
            tool_name = str(tc.get("name") or "")
            tool = tools_dict.get(tool_name)
            if tool is None:
                logger.warning("matching_node_unknown_tool_call", extra={"tool_name": tool_name})
                continue
            try:
                result = tool.invoke(tc["args"])
            except Exception:
                logger.exception(
                    "matching_node_tool_failed; falling back to deterministic scoring",
                    extra={"tool_name": tool_name},
                )
                return _run_deterministic_fallback(state, candidate_extract, job_extract)
            tool_message = ToolMessage(content=str(result),tool_call_id=tc["id"])
            messages.append(tool_message)
            update_state_from_tool(state, tool_name, result)

     if not _has_required_score_components(state):
        state = _run_deterministic_fallback(state, candidate_extract, job_extract)
     else:
        state["role_family"] = role_family
        state["scoring_profile"] = str(role_family or DEFAULT_ROLE_FAMILY)

     return state
     

    
#Helper functions
def extract_candidate_info(candidate):
    raw_years = candidate.get("experience_years", 0)
    try:
        normalized_years = float(raw_years)
    except (TypeError, ValueError):
        normalized_years = 0.0

    return {
        "skills": ", ".join(s.strip() for s in candidate.get("skills", [])),
        "education_level": candidate.get("education_level", ""),
        "school": candidate.get("school", ""),
        "experience_years": normalized_years,
        "experience_summary": candidate.get("experience_summary", "no experience")
    }


def extract_job_info(job):
    seniority = (
        job.get("seniority")
        or job.get("experience_level")
        or "mid"
    )
    position = (
        job.get("position")
        or job.get("title")
        or "role"
    )
    summary = (
        job.get("summary")
        or job.get("description")
        or "none"
    )
    mandatory_source = job.get("mandatory_skills")
    if not isinstance(mandatory_source, list):
        mandatory_source = job.get("primary_skills", [])
    preferred_source = job.get("preferred_skills")
    if not isinstance(preferred_source, list):
        preferred_source = job.get("additional_skills", [])
    nice_to_have_source = job.get("nice_to_have", [])

    mandatory_skills = [str(skill).strip() for skill in mandatory_source if str(skill).strip()]
    preferred_skills = [str(skill).strip() for skill in preferred_source if str(skill).strip()]
    nice_to_have_skills = [str(skill).strip() for skill in nice_to_have_source if str(skill).strip()]
    for skill in nice_to_have_skills:
        if skill.lower() not in {item.lower() for item in preferred_skills}:
            preferred_skills.append(skill)
    hard_mandatory_raw = job.get("hard_mandatory_skills", [])
    if isinstance(hard_mandatory_raw, list):
        hard_mandatory = [str(skill).strip() for skill in hard_mandatory_raw if str(skill).strip()]
    else:
        hard_mandatory = []
    role_family = infer_role_family(
        explicit_role_family=job.get("role_family"),
        title=str(job.get("title") or ""),
        position=position,
        summary=summary,
        mandatory=", ".join(mandatory_skills),
        preferred=", ".join(preferred_skills),
    )
    return {
        "position": position,
        "summary": summary,
        "mandatory": ", ".join(mandatory_skills),
        "hard_mandatory": ", ".join(hard_mandatory),
        "preferred": ", ".join(preferred_skills),
        "seniority": seniority,
        "role_family": role_family,
    }


def update_state_from_tool(state, tool_name, result):


    sc = state.setdefault("score_components", {})
    ms = state.setdefault("missing_skills", {})
    role_family = sanitize_role_family(
        str(result.get("role_family") or state.get("role_family") or DEFAULT_ROLE_FAMILY)
    )
    prefs = get_preferences(role_family)
    state["role_family"] = role_family

    if tool_name == "missing_skills":
        missing_value = result.get("missing", [])
        if isinstance(missing_value, str):
            normalized_missing = [item.strip().lower() for item in missing_value.split(",") if item.strip()]
        elif isinstance(missing_value, list):
            normalized_missing = [
                str(item).strip().lower()
                for item in missing_value
                if str(item).strip()
            ]
        else:
            normalized_missing = []

        if result["mandatory"]:
            ms["mandatory"] = normalized_missing
        else:
            ms["preferred"] = normalized_missing

    elif tool_name == "skill_score":

        key = "skills_mandatory" if result["mandatory"] else "skills_preferred"
        raw_weight = result.get("weight")
        weight = raw_weight if isinstance(raw_weight, (int, float)) else prefs.get(key, BASE_WEIGHTS[key])

        sc[key] = {
            "score": result["score"],
            "weight": weight,
            "available": bool(result.get("available", True)),
            "matched": int(result.get("matched", 0) or 0),
            "total": int(result.get("total", 0) or 0),
            "role_family": role_family,
        }
        if key == "skills_mandatory":
            sc[key]["hard_required_total"] = int(result.get("hard_required_total", 0) or 0)
            sc[key]["hard_matched_points"] = float(result.get("hard_matched_points", 0.0) or 0.0)
            sc[key]["hard_coverage_ratio"] = float(result.get("hard_coverage_ratio", 1.0) or 0.0)
            sc[key]["hard_floor_applied"] = bool(result.get("hard_floor_applied", False))
            sc[key]["hard_penalty"] = float(result.get("hard_penalty", 0.0) or 0.0)
            state["scoring_profile"] = str(result.get("profile_id") or role_family)

    elif tool_name == "experience_score":

        raw_weight = result.get("weight")
        weight = raw_weight if isinstance(raw_weight, (int, float)) else prefs.get("experience", BASE_WEIGHTS["experience"])
        sc["experience"] = {
            "score": result["score"],
            "weight": weight,
            "role_family": role_family,
        }

    elif tool_name == "education_score":

        raw_weight = result.get("weight")
        weight = raw_weight if isinstance(raw_weight, (int, float)) else prefs.get("education", BASE_WEIGHTS["education"])
        sc["education"] = {
            "score": result["score"],
            "weight": weight,
            "available": bool(result.get("available", True)),
            "role_family": role_family,
        }

    elif tool_name == "final_score":
        state["score"] = result["total_score"]
        if isinstance(result.get("components"), dict):
            state.setdefault("final_components", dict(result["components"]))
        eligibility_components = result.get("eligibility_components")
        if isinstance(eligibility_components, dict):
            state["eligibility_components"] = eligibility_components
        criteria_version = result.get("criteria_version")
        if isinstance(criteria_version, str) and criteria_version.strip():
            state["criteria_version"] = criteria_version.strip()
        state["scoring_profile"] = str(result.get("role_family") or state.get("scoring_profile") or role_family)
