import json
from typing import Dict, Any
import re
from .state import AgentState
from .tools import tools_dict, tools, get_preferences, BASE_WEIGHTS, AGENT_NAME
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import ToolNode
from langchain_core.messages import SystemMessage, ToolMessage
import os
from shared.logging import log_event

tool_node = ToolNode(tools)

async def matching_node(state: AgentState, max_turns=10) -> Dict[str, Any]:

    candidate = state.get("candidate_profile", {})
    job = state.get("structured_job_requirements", {})
    logid = state.get("log_id")

    candidate_extract = extract_candidate_info(candidate)
    job_extract = extract_job_info(job)
    prefs = get_preferences()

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
            Seniority: {job_extract["seniority"]}
            Mandatory: {job_extract["mandatory"]}
            Preferred: {job_extract["preferred"]}
            
            Scoring weights:
            - Mandatory skills: {prefs.get("skills_mandatory")}
            - Preferred skills: {prefs.get("skills_preferred")}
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
            4) skills_score (preferred)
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
    llm = ChatOpenAI(api_key=api_key, model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    llm_with_tools = llm.bind_tools(tools)

    messages = state.setdefault("messages", [])

    if not any(isinstance(m, SystemMessage) for m in messages):
        messages.insert(0, SystemMessage(content=system_prompt))

    for i in range(max_turns):
        print(f"\n--- ITERATION {i+1} ---")

        msg = llm_with_tools.invoke(messages)
        messages.append(msg)
        if not msg.tool_calls:
            if msg.content:
                print(msg.content)
                log_event(logid, AGENT_NAME, {"type":"reasoning", "result": msg.content})
                full_text = msg.content
                match = re.search(r"Reasoning:\s*(.*)", full_text, re.DOTALL)
                if match:
                    reasoning = match.group(1).strip()
                else:
                    reasoning = full_text.strip()
                state["reasoning"] = reasoning
            break
        for tc in msg.tool_calls:
            print(f"Action: calling {tc['name']} tool with {tc['args']}")
            log_event(logid, AGENT_NAME, {"type": "action", "tool": tc["name"], "args": tc["args"]})

            tool = tools_dict[tc["name"]]
            result = tool.invoke(tc["args"])
            print("Observation:", result, "\n")
            log_event(logid, AGENT_NAME, {"type": "observation", "tool": tc["name"],"result": result})
            tool_message = ToolMessage(content=str(result), tool_call_id=tc["id"])
            messages.append(tool_message)
            update_state_from_tool(state, tc["name"], result)

    return state
     

    
#Helper functions
def extract_candidate_info(candidate):
    return {
        "skills": ", ".join(s.strip() for s in candidate.get("skills", [])),
        "education_level": candidate.get("education_level","unknown"),
        "school": candidate.get("school","unknown"),
        "experience_years": candidate.get("experience_years", 0),
        "experience_summary": candidate.get("experience_summary", "no experience")
    }


def extract_job_info(job):
    return {
        "position": job.get("position","worker"),
        "summary": job.get("summary","none"),
        "mandatory": ", ".join(s.strip() for s in job.get("mandatory_skills", [])),
        "preferred": ", ".join(s.strip() for s in job.get("preferred_skills", [])),
        "seniority": job.get("experience_level", "mid"),
    }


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

