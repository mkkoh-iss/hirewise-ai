"""Agentic orchestration helpers inspired by SAMPLE_PROJECT."""
from __future__ import annotations

import asyncio
import os
import uuid
from shared.logging import log_event
from typing import Any, Awaitable, Callable, Dict, List, Optional, TypedDict

from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    safe_json_loads,
)
from shared.schemas import Resume, ScreeningResult
from services.orchestrator.client import (
    ESCALATION_URL,
    EXPLANATION_URL,
    FAIRNESS_URL,
    JOB_REQUIREMENT_URL,
    LOCALIZATION_URL,
    MATCHING_URL,
    RESUME_ANALYSIS_URL,
    SKILL_NORMALIZATION_URL,
)

PostJson = Callable[[str, Dict[str, Any]], Awaitable[Dict[str, Any]]]
StageCallback = Callable[[str], None]


class AgentProfile(TypedDict):
    name: str
    role: str
    tools: List[str]


class AgenticState(TypedDict):
    messages: List[Dict[str, str]]
    trace: List[Dict[str, Any]]


BASE_AGENT_ORDER = [
    "job_requirement",
    "localization",
    "resume_analysis",
    "skill_normalization",
    "matching",
    "fairness",
    "explanation",
    "escalation",
]


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def build_agent_order() -> List[str]:
    order: List[str] = []
    enable_localization = _env_flag("ENABLE_LOCALIZATION", True)
    enable_skill_normalization = _env_flag("ENABLE_SKILL_NORMALIZATION", True)

    for agent in BASE_AGENT_ORDER:
        if agent == "localization" and not enable_localization:
            continue
        if agent == "skill_normalization" and not enable_skill_normalization:
            continue
        order.append(agent)
    return order

AGENT_PROFILES: Dict[str, AgentProfile] = {
    "job_requirement": {
        "name": "Requirements Analyst",
        "role": "Extracts structured job requirements",
        "tools": ["job_requirement"],
    },
    "localization": {
        "name": "Localization Specialist",
        "role": "Detects language and normalizes resume text",
        "tools": ["localization"],
    },
    "resume_analysis": {
        "name": "Resume Analyst",
        "role": "Builds candidate profiles from resumes",
        "tools": ["resume_analysis"],
    },
    "skill_normalization": {
        "name": "Skill Normalizer",
        "role": "Normalizes skills to a shared taxonomy",
        "tools": ["skill_normalization"],
    },
    "matching": {
        "name": "Matching Specialist",
        "role": "Computes match scores and evidence",
        "tools": ["matching"],
    },
    "fairness": {
        "name": "Fairness Reviewer",
        "role": "Checks bias and protected-criteria signals",
        "tools": ["fairness"],
    },
    "explanation": {
        "name": "Explanation Writer",
        "role": "Produces human-readable decision explanations",
        "tools": ["explanation"],
    },
    "escalation": {
        "name": "Escalation Arbiter",
        "role": "Issues accept/reject/escalate decisions",
        "tools": ["escalation"],
    },
}

TOOL_ENDPOINTS = {
    "job_requirement": JOB_REQUIREMENT_URL,
    "resume_analysis": RESUME_ANALYSIS_URL,
    "localization": LOCALIZATION_URL,
    "skill_normalization": SKILL_NORMALIZATION_URL,
    "matching": MATCHING_URL,
    "fairness": FAIRNESS_URL,
    "explanation": EXPLANATION_URL,
    "escalation": ESCALATION_URL,
}


def _summarize_output(tool_name: str, output: Dict[str, Any]) -> str:
    if tool_name == "job_requirement":
        req = output.get("structured_job_requirements", {})
        mandatory = req.get("mandatory_skills", [])
        preferred = req.get("preferred_skills", [])
        return f"mandatory={len(mandatory)} preferred={len(preferred)}"
    if tool_name == "resume_analysis":
        profile = output.get("candidate_profile", {})
        skills = profile.get("skills", [])
        return f"skills={len(skills)}"
    if tool_name == "localization":
        result = output.get("localization_result", {})
        lang = result.get("detected_language", "unknown")
        translated = result.get("translation_applied", False)
        return f"lang={lang} translated={translated}"
    if tool_name == "skill_normalization":
        result = output.get("skill_normalization", {})
        profile = result.get("normalized_candidate_profile", {})
        skills = profile.get("skills", [])
        return f"normalized_skills={len(skills)}"
    if tool_name == "matching":
        score = output.get("matching_score", {}).get("score")
        return f"score={score}" if score is not None else "score=unknown"
    if tool_name == "fairness":
        audit = output.get("fairness_audit", {})
        return f"fair={audit.get('is_fair', True)}"
    if tool_name == "explanation":
        summary = output.get("explanation", {}).get("summary", "")
        return summary[:140] + ("..." if len(summary) > 140 else "")
    if tool_name == "escalation":
        decision = output.get("escalation_decision", {}).get("action")
        return f"action={decision or 'ESCALATE'}"
    return "completed"


def _build_agent_message(profile: AgentProfile, tool_name: str, output: Dict[str, Any]) -> str:
    summary = _summarize_output(tool_name, output)
    return f"{profile['name']} ({profile['role']}) ran {tool_name}. {summary}."


async def _select_next_agent(state: AgenticState, remaining: List[str], log_id: str | None = None) -> str:
    if not remaining:
        return ""

    model = os.getenv("AGENTIC_COORDINATOR_MODEL", "").strip()
    if not model:
        return remaining[0]

    client = get_openai_client()
    if client is None:
        return remaining[0]

    messages = state.get("messages", [])
    conversation_text = "".join(msg.get("content", "") + "\n" for msg in messages)

    available_agents = "\n".join(f"- {agent}" for agent in remaining)
    system_prompt = f"""You orchestrate a multi-agent hiring screening workflow.
Available agents:
{available_agents}

Choose the most relevant next agent based on completed work and remaining steps. Skill normalization agent is to be chosen AFTER BOTH job requirement agent and resume analysis agent has been chosen.

Respond only with JSON: {{"agent_id": "<id>"}}.
"""

    user_prompt = f"""Recent trace:
{conversation_text}

Remaining agents: {', '.join(remaining)}"""

    schema = {
        "type": "object",
        "properties": {"agent_id": {"type": "string"}},
        "required": ["agent_id"],
        "additionalProperties": False,
    }

    try:
        response = await create_model_response(
            client=client,
            model=model,
            system_prompt=system_prompt,
            user_text=user_prompt,
            schema_name="agent_selection",
            schema=schema,
            temperature=0.1,
            max_output_tokens=60,
        )
    except OpenAIError:
        return remaining[0]
    except Exception:
        return remaining[0]

    raw_text = extract_response_text(response)
    parsed = safe_json_loads(raw_text or "") if raw_text else None
    if not parsed:
        return remaining[0]
    
    agent_id = str(parsed.get("agent_id", "")).strip().lower()
    agent_name_map = {
        "job_requirement": "Job Requirement",
        "localization": "Localization",
        "resume_analysis": "Resume Analysis",
        "skill_normalization": "Skill Normalization",
        "matching": "Matching",
        "fairness": "Fairness",
        "explanation": "Explanation",
        "escalation": "Escalation"
        }
        
    selected_name = agent_name_map.get(agent_id, agent_id)
    if agent_id in remaining:
        log_event(log_id, "Orchestrator", f"Selected agent: {selected_name}")
        return agent_id
    fallback_id = remaining[0]
    fallback_name = agent_name_map.get(fallback_id, fallback_id)
    log_event(log_id, "Orchestrator", f"Selected agent: {fallback_name}")
    return fallback_id

def _record_agent_result(
    state: AgenticState,
    agent_id: str,
    profile: AgentProfile,
    tool_name: str,
    output: Dict[str, Any],
) -> None:
    message = _build_agent_message(profile, tool_name, output)
    state["messages"].append({"role": "assistant", "name": profile["name"], "content": message})
    state["trace"].append(
        {
            "agent_id": agent_id,
            "agent_name": profile["name"],
            "role": profile["role"],
            "tool": tool_name,
            "summary": _summarize_output(tool_name, output),
        }
    )


async def _run_terminal_agents_in_parallel(
    *,
    remaining: List[str],
    state: AgenticState,
    data: Dict[str, Any],
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    post_json: PostJson,
    stage_callback: Optional[StageCallback],
    log_id: str | None
) -> bool:
    if set(remaining) != {"explanation", "escalation"}:
        return False
    if not _env_flag("AGENTIC_ENABLE_TERMINAL_PARALLELISM", True):
        return False
    if os.getenv("AGENTIC_COORDINATOR_MODEL", "").strip():
        return False

    tool_by_agent: Dict[str, str] = {}
    profile_by_agent: Dict[str, AgentProfile] = {}
    post_tasks: Dict[str, asyncio.Task[Dict[str, Any]]] = {}

    for agent_id in ("explanation", "escalation"):
        profile = AGENT_PROFILES.get(agent_id)
        if not profile:
            return False

        tool_name = profile["tools"][0]
        if tool_name not in profile["tools"]:
            raise RuntimeError(f"Tool {tool_name} not allowed for {agent_id}")

        if stage_callback:
            stage_callback(agent_id)

        tool_by_agent[agent_id] = tool_name
        profile_by_agent[agent_id] = profile
        payload = _build_tool_payload(tool_name, job, candidate, data)
        payload["log_id"] = log_id
        post_tasks[agent_id] = asyncio.create_task(post_json(TOOL_ENDPOINTS[tool_name], payload))

    outputs = await asyncio.gather(
        post_tasks["explanation"],
        post_tasks["escalation"],
    )
    output_by_agent = {
        "explanation": outputs[0],
        "escalation": outputs[1],
    }

    # Keep trace ordering deterministic, even though calls are executed in parallel.
    for agent_id in ("explanation", "escalation"):
        output = output_by_agent[agent_id]
        tool_name = tool_by_agent[agent_id]
        _update_data(tool_name, output, data)
        _record_agent_result(
            state=state,
            agent_id=agent_id,
            profile=profile_by_agent[agent_id],
            tool_name=tool_name,
            output=output,
        )
        remaining.remove(agent_id)

    return True


def _build_tool_payload(
    tool_name: str,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    data: Dict[str, Any],
) -> Dict[str, Any]:
    if tool_name == "job_requirement":
        return {
            "title": job["title"],
            "description": job["description"],
            "mandatory_skills": job.get("mandatory_skills", []),
            "preferred_skills": job.get("preferred_skills", []),
        }
    if tool_name == "localization":
        resume_payload = Resume(
            candidate_id=candidate["candidate_id"],
            content=candidate["extracted_text"],
            skills=[],
            experience_years=0.0,
        ).model_dump()
        return resume_payload
    if tool_name == "resume_analysis":
        localized = data.get("localization_result", {})
        content = localized.get("normalized_text") or candidate["extracted_text"]
        resume_payload = Resume(
            candidate_id=candidate["candidate_id"],
            content=content,
            skills=[],
            experience_years=0.0,
        ).model_dump()
        return resume_payload
    if tool_name == "skill_normalization":
        return {
            "candidate_profile": data.get("candidate_profile", {}),
            "structured_job_requirements": data.get("structured_job_requirements", {}),
        }
    if tool_name == "matching":
        normalized_candidate = data.get("normalized_candidate_profile") or data.get("candidate_profile", {})
        normalized_requirements = (
            data.get("normalized_job_requirements") or data.get("structured_job_requirements", {})
        )
        return {
            "candidate_profile": normalized_candidate,
            "structured_job_requirements": normalized_requirements,
        }
    if tool_name == "fairness":
        return {"matching_score": data.get("matching_score", {})}
    if tool_name == "explanation":
        return {
            "matching_score": data.get("matching_score", {}),
            "fairness_audit": data.get("fairness_audit", {}),
            "candidate_profile": data.get("candidate_profile", {}),
        }
    if tool_name == "escalation":
        return {
            "matching_score": data.get("matching_score", {}),
            "fairness_audit": data.get("fairness_audit", {}),
        }
    return {}


def _update_data(tool_name: str, output: Dict[str, Any], data: Dict[str, Any]) -> None:
    if tool_name == "job_requirement":
        data["structured_job_requirements"] = output.get("structured_job_requirements", {})
    elif tool_name == "localization":
        data["localization_result"] = output.get("localization_result", {})
    elif tool_name == "resume_analysis":
        data["candidate_profile"] = output.get("candidate_profile", {})
    elif tool_name == "skill_normalization":
        skill_result = output.get("skill_normalization", {})
        data["skill_normalization"] = skill_result
        data["normalized_candidate_profile"] = skill_result.get("normalized_candidate_profile", {})
        data["normalized_job_requirements"] = skill_result.get("normalized_job_requirements", {})
    elif tool_name == "matching":
        data["matching_score"] = output.get("matching_score", {})
    elif tool_name == "fairness":
        data["fairness_audit"] = output.get("fairness_audit", {})
    elif tool_name == "explanation":
        data["explanation"] = output.get("explanation", {})
    elif tool_name == "escalation":
        data["escalation_decision"] = output.get("escalation_decision", {})


def _agentic_summary(data: Dict[str, Any]) -> str:
    decision = data.get("escalation_decision", {}).get("action", "ESCALATE")
    score = data.get("matching_score", {}).get("score", 0)
    fairness = data.get("fairness_audit", {}).get("is_fair", True)
    return f"Decision {decision} (score {score}). Fairness ok={fairness}."


async def run_agentic_pipeline(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
    job_id: str,
    post_json: PostJson,
    stage_callback: Optional[StageCallback] = None,
    log_id: str | None = None,
) -> Dict[str, Any]:
    state: AgenticState = {"messages": [], "trace": [], "log_id": log_id}
    data: Dict[str, Any] = {}

    remaining = build_agent_order()
    while remaining:
        if await _run_terminal_agents_in_parallel(
            remaining=remaining,
            state=state,
            data=data,
            job=job,
            candidate=candidate,
            post_json=post_json,
            stage_callback=stage_callback,
            log_id=log_id
        ):
            continue
        next_agent = await _select_next_agent(state, remaining, log_id)
        if not next_agent:
            break

        profile = AGENT_PROFILES.get(next_agent)
        if not profile:
            remaining.remove(next_agent)
            continue

        tool_name = profile["tools"][0]
        if tool_name not in profile["tools"]:
            raise RuntimeError(f"Tool {tool_name} not allowed for {next_agent}")

        if stage_callback:
            stage_callback(next_agent)

        payload = _build_tool_payload(tool_name, job, candidate, data)
        payload["log_id"] = log_id
        output = await post_json(TOOL_ENDPOINTS[tool_name], payload)
        _update_data(tool_name, output, data)
        _record_agent_result(
            state=state,
            agent_id=next_agent,
            profile=profile,
            tool_name=tool_name,
            output=output,
        )

        remaining.remove(next_agent)

    decision = data.get("escalation_decision", {})
    matching_score = data.get("matching_score", {}).get("score", 0)
    explanation = data.get("explanation", {}).get("summary", "")

    trace = {
        "job_requirement_interpretation": {"structured_job_requirements": data.get("structured_job_requirements", {})},
        "localization": {"localization_result": data.get("localization_result", {})},
        "resume_analysis": {"candidate_profile": data.get("candidate_profile", {})},
        "skill_normalization": {"skill_normalization": data.get("skill_normalization", {})},
        "candidate_matching": {"matching_score": data.get("matching_score", {})},
        "fairness_review": {"fairness_audit": data.get("fairness_audit", {})},
        "explanation": {"explanation": data.get("explanation", {})},
        "escalation_decision": {"escalation_decision": decision},
        "agentic_trace": state["trace"],
        "agentic_summary": _agentic_summary(data),
        "trace_id": trace_id,
    }

    screening_result = ScreeningResult(
        candidate_id=candidate["candidate_id"],
        job_id=str(job_id),
        action=decision.get("action", "ESCALATE"),
        score=matching_score,
        explanation=explanation,
        reasoning_trace=trace,
        should_escalate=decision.get("action") == "ESCALATE",
    ).model_dump()

    return {
        "screening_result": screening_result,
        "trace": trace,
    }
