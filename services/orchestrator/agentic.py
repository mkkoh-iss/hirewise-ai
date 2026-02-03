"""Agentic orchestration helpers inspired by SAMPLE_PROJECT."""
from __future__ import annotations

import os
from typing import Any, Awaitable, Callable, Dict, List, Optional, TypedDict

from shared.openai_client import (
    OpenAIError,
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
    MATCHING_URL,
    RESUME_ANALYSIS_URL,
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


AGENT_ORDER = [
    "job_requirement",
    "resume_analysis",
    "matching",
    "fairness",
    "explanation",
    "escalation",
]

AGENT_PROFILES: Dict[str, AgentProfile] = {
    "job_requirement": {
        "name": "Requirements Analyst",
        "role": "Extracts structured job requirements",
        "tools": ["job_requirement"],
    },
    "resume_analysis": {
        "name": "Resume Analyst",
        "role": "Builds candidate profiles from resumes",
        "tools": ["resume_analysis"],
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


async def _select_next_agent(state: AgenticState, remaining: List[str]) -> str:
    if not remaining:
        return ""

    model = os.getenv("AGENTIC_COORDINATOR_MODEL", "").strip()
    client = get_openai_client()
    if not model or client is None:
        return remaining[0]

    messages = state.get("messages", [])
    conversation_text = "".join(msg.get("content", "") + "\n" for msg in messages)

    system_prompt = """You orchestrate a multi-agent hiring screening workflow.
Available agents:
- job_requirement
- resume_analysis
- matching
- fairness
- explanation
- escalation

Choose the most relevant next agent based on completed work and remaining steps.
Respond only with JSON: {"agent_id": "<id>"}.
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
        response = await client.responses.create(
            model=model,
            input=[
                {
                    "role": "system",
                    "content": [{"type": "input_text", "text": system_prompt}],
                },
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": user_prompt}],
                },
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "agent_selection",
                        "schema": schema,
                        "strict": True,
                    },
                }
            },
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
    if agent_id in remaining:
        return agent_id
    return remaining[0]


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
    if tool_name == "resume_analysis":
        resume_payload = Resume(
            candidate_id=candidate["candidate_id"],
            content=candidate["extracted_text"],
            skills=[],
            experience_years=0.0,
        ).model_dump()
        return resume_payload
    if tool_name == "matching":
        return {
            "candidate_profile": data.get("candidate_profile", {}),
            "structured_job_requirements": data.get("structured_job_requirements", {}),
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
    elif tool_name == "resume_analysis":
        data["candidate_profile"] = output.get("candidate_profile", {})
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
) -> Dict[str, Any]:
    state: AgenticState = {"messages": [], "trace": []}
    data: Dict[str, Any] = {}

    remaining = AGENT_ORDER.copy()
    while remaining:
        next_agent = await _select_next_agent(state, remaining)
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
        output = await post_json(TOOL_ENDPOINTS[tool_name], payload)
        _update_data(tool_name, output, data)

        message = _build_agent_message(profile, tool_name, output)
        state["messages"].append({"role": "assistant", "name": profile["name"], "content": message})
        state["trace"].append(
            {
                "agent_id": next_agent,
                "agent_name": profile["name"],
                "role": profile["role"],
                "tool": tool_name,
                "summary": _summarize_output(tool_name, output),
            }
        )

        remaining.remove(next_agent)

    decision = data.get("escalation_decision", {})
    matching_score = data.get("matching_score", {}).get("score", 0)
    explanation = data.get("explanation", {}).get("summary", "")

    trace = {
        "job_requirement_interpretation": {"structured_job_requirements": data.get("structured_job_requirements", {})},
        "resume_analysis": {"candidate_profile": data.get("candidate_profile", {})},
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
