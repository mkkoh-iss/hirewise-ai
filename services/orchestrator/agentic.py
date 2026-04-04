"""Agentic orchestration helpers inspired by SAMPLE_PROJECT."""
from __future__ import annotations

import asyncio
import copy
import os
import re
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, TypedDict
import uuid
from shared.logging import log_event

from pydantic import ValidationError

from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    safe_json_loads,
)
from shared.schemas import AgentOutputEnvelope, EscalationDecision, Resume, ScreeningResult
from services.orchestrator.client import (
    DownstreamServiceError,
    ESCALATION_URL,
    EXPLANATION_URL,
    FAIRNESS_URL,
    JOB_REQUIREMENT_URL,
    MATCHING_URL,
    RESUME_ANALYSIS_URL,
)

PostJson = Callable[..., Awaitable[Dict[str, Any]]]
StageCallback = Callable[[str], None]
StageEventCallback = Callable[[str, Dict[str, Any]], Awaitable[None] | None]
_DECISION_ACTIONS = {"ACCEPT", "REJECT", "ESCALATE"}


class DownstreamContractError(RuntimeError):
    """Raised when a downstream service violates the orchestrator contract."""


class StageExecutionError(RuntimeError):
    """Raised when a pipeline stage cannot complete successfully."""

    def __init__(
        self,
        stage_name: str,
        tool_name: str,
        failure: Dict[str, Any],
        message: str,
    ) -> None:
        super().__init__(message)
        self.stage_name = str(stage_name)
        self.tool_name = str(tool_name)
        self.failure = dict(failure)


class AgentProfile(TypedDict):
    name: str
    role: str
    tools: List[str]


class AgenticState(TypedDict):
    messages: List[Dict[str, str]]
    trace: List[Dict[str, Any]]


EXECUTION_AGENT_ORDER = [
    "job_requirement",
    "resume_analysis",
    "matching",
    "fairness",
    "explanation",
    "escalation",
]
PIPELINE_AGENT_ORDER = list(EXECUTION_AGENT_ORDER)


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def build_agent_order() -> List[str]:
    return list(PIPELINE_AGENT_ORDER)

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

_AGENT_OUTPUT_KEYS = {
    "job_requirement": "structured_job_requirements",
    "resume_analysis": "candidate_profile",
    "matching": "matching_score",
    "fairness": "fairness_audit",
    "explanation": "explanation",
    "escalation": "escalation_decision",
}

_PERSONA_VERSION_FALLBACKS = {
    "job_requirement": "job_requirement_v1",
    "resume_analysis": "resume_analysis_v1",
    "matching": "matching_v1",
    "fairness": "fairness_v1",
    "explanation": "explanation_v1",
    "escalation": "escalation_v1",
}


def build_pipeline_context(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
) -> Dict[str, Any]:
    workflow_id = str(candidate.get("workflow_id") or job.get("workflow_id") or trace_id).strip() or trace_id
    public_workflow_id = (
        str(candidate.get("public_workflow_id") or job.get("public_workflow_id") or workflow_id).strip() or workflow_id
    )
    context: Dict[str, Any] = {
        "workflow_id": workflow_id,
        "public_workflow_id": public_workflow_id,
        "candidate_id": str(candidate.get("candidate_id") or "").strip(),
        "trace_id": trace_id,
    }
    workflow_state = str(candidate.get("workflow_state") or job.get("workflow_state") or "").strip().lower()
    if workflow_state:
        context["workflow_state"] = workflow_state
    return context


def _summarize_output(tool_name: str, output: Dict[str, Any]) -> str:
    runtime = output.get("analysis_runtime")
    runtime_suffix = ""
    if isinstance(runtime, dict):
        status = str(runtime.get("status") or "").strip().lower()
        if status:
            runtime_suffix = f" runtime={status}"
            if bool(runtime.get("fallback_used")):
                runtime_suffix += ":fallback"
    if tool_name == "job_requirement":
        req = output.get("structured_job_requirements", {})
        mandatory = req.get("mandatory_skills", [])
        preferred = req.get("preferred_skills", [])
        return f"mandatory={len(mandatory)} preferred={len(preferred)}{runtime_suffix}"
    if tool_name == "resume_analysis":
        profile = output.get("candidate_profile", {})
        skills = profile.get("skills", [])
        return f"skills={len(skills)}{runtime_suffix}"
    if tool_name == "matching":
        score = output.get("matching_score", {}).get("score")
        role_family = output.get("matching_score", {}).get("role_family")
        criteria_version = output.get("matching_score", {}).get("criteria_version")
        if score is None:
            return f"score=unknown{runtime_suffix}"
        if role_family and criteria_version:
            return f"score={score} role_family={role_family} criteria={criteria_version}{runtime_suffix}"
        if role_family:
            return f"score={score} role_family={role_family}{runtime_suffix}"
        return f"score={score}{runtime_suffix}"
    if tool_name == "fairness":
        audit = output.get("fairness_audit", {})
        return f"fair={audit.get('is_fair', True)}{runtime_suffix}"
    if tool_name == "explanation":
        summary = output.get("explanation", {}).get("summary", "")
        return (summary[:140] + ("..." if len(summary) > 140 else "")) + runtime_suffix
    if tool_name == "escalation":
        decision = output.get("escalation_decision", {}).get("action")
        return f"action={decision or 'ESCALATE'}{runtime_suffix}"
    return f"completed{runtime_suffix}"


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

async def _await_event_callback(
    callback: StageEventCallback | None,
    stage_name: str,
    payload: Dict[str, Any],
) -> None:
    if callback is None:
        return
    result = callback(stage_name, payload)
    if asyncio.iscoroutine(result):
        await result


async def _post_json_with_retry_compat(
    post_json: PostJson,
    url: str,
    payload: Dict[str, Any],
    *,
    on_retry: Callable[[Dict[str, Any]], Awaitable[None]],
) -> Dict[str, Any]:
    try:
        return await post_json(url, payload, on_retry=on_retry)
    except TypeError:
        return await post_json(url, payload)


def _classify_stage_failure(stage_name: str, tool_name: str, exc: Exception) -> Dict[str, Any]:
    if isinstance(exc, StageExecutionError):
        failure = dict(exc.failure)
        failure.setdefault("stage_name", stage_name)
        failure.setdefault("tool_name", tool_name)
        return failure

    if isinstance(exc, DownstreamServiceError):
        return {
            "stage_name": stage_name,
            "tool_name": tool_name,
            "boundary": exc.boundary,
            "reason_code": exc.reason_code,
            "retryable": bool(exc.retryable),
            "blocked": True,
            "http_status": exc.http_status,
            "error": str(exc).strip(),
        }

    if isinstance(exc, DownstreamContractError):
        return {
            "stage_name": stage_name,
            "tool_name": tool_name,
            "boundary": "downstream_contract",
            "reason_code": "DOWNSTREAM_CONTRACT_INVALID",
            "retryable": False,
            "blocked": True,
            "error": str(exc).strip(),
        }

    return {
        "stage_name": stage_name,
        "tool_name": tool_name,
        "boundary": "downstream_http",
        "reason_code": "DOWNSTREAM_STAGE_FAILED",
        "retryable": False,
        "blocked": True,
        "error": str(exc).strip(),
    }


async def _execute_stage(
    *,
    agent_id: str,
    profile: AgentProfile,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    data: Dict[str, Any],
    state: AgenticState,
    post_json: PostJson,
    stage_callback: Optional[StageCallback] = None,
    retry_event_callback: StageEventCallback | None = None,
    degraded_event_callback: StageEventCallback | None = None,
    failure_event_callback: StageEventCallback | None = None,
    recovered_event_callback: StageEventCallback | None = None,
    completed_event_callback: StageEventCallback | None = None,
    log_id: str | None = None,
) -> Dict[str, Any]:
    tool_name = profile["tools"][0]
    if tool_name not in profile["tools"]:
        raise RuntimeError(f"Tool {tool_name} not allowed for {agent_id}")

    if stage_callback:
        stage_callback(agent_id)

    payload = _build_tool_payload(tool_name, job, candidate, data)
    payload["log_id"] = log_id
    retry_events: list[Dict[str, Any]] = []

    async def _on_retry(event: Dict[str, Any]) -> None:
        retry_event = {
            **dict(event),
            "stage_name": agent_id,
            "tool_name": tool_name,
        }
        retry_events.append(retry_event)
        await _await_event_callback(retry_event_callback, agent_id, retry_event)

    try:
        output = await _post_json_with_retry_compat(
            post_json,
            TOOL_ENDPOINTS[tool_name],
            payload,
            on_retry=_on_retry,
        )
        normalized_output = _update_data(tool_name, output, data)
    except Exception as exc:
        failure = _classify_stage_failure(agent_id, tool_name, exc)
        await _await_event_callback(failure_event_callback, agent_id, failure)
        return data
        #raise StageExecutionError(agent_id, tool_name, failure, str(exc).strip() or f"{agent_id} failed") from exc

    runtime = normalized_output.get("analysis_runtime")
    if isinstance(runtime, dict) and str(runtime.get("status") or "").strip().lower() == "degraded":
        await _await_event_callback(
            degraded_event_callback,
            agent_id,
            {
                "stage_name": agent_id,
                "tool_name": tool_name,
                "reason_code": str(runtime.get("error_code") or "MODEL_UNAVAILABLE").strip().upper(),
                "failure_bucket": str(runtime.get("failure_bucket") or "").strip().lower(),
                "retryable": False,
                "manual_review_required": True,
                "analysis_runtime": dict(runtime),
            },
        )

    if retry_events:
        await _await_event_callback(
            recovered_event_callback,
            agent_id,
            {
                "stage_name": agent_id,
                "tool_name": tool_name,
                "retry_attempts": len(retry_events),
                "last_retry": dict(retry_events[-1]),
            },
        )

    _record_agent_result(
        state=state,
        agent_id=agent_id,
        profile=profile,
        tool_name=tool_name,
        output=normalized_output,
    )

    await _await_event_callback(
        completed_event_callback,
        agent_id,
        {
            "stage_name": agent_id,
            "tool_name": tool_name,
            "agent_output_envelope": normalized_output.get("agent_output_envelope", {}),
            "review": normalized_output.get("review", {}),
            "analysis_runtime": dict(runtime) if isinstance(runtime, dict) else {},
        },
    )

    return normalized_output


def _record_agent_result(
    state: AgenticState,
    agent_id: str,
    profile: AgentProfile,
    tool_name: str,
    output: Dict[str, Any],
) -> None:
    message = _build_agent_message(profile, tool_name, output)
    envelope = output.get("agent_output_envelope") if isinstance(output.get("agent_output_envelope"), dict) else {}
    state["messages"].append({"role": "assistant", "name": profile["name"], "content": message})
    trace_entry = {
        "agent_id": agent_id,
        "agent_name": profile["name"],
        "role": profile["role"],
        "tool": tool_name,
        "summary": _summarize_output(tool_name, output),
    }
    if envelope:
        trace_entry.update(
            {
                "canonical_status": envelope.get("canonical_status"),
                "model_version": envelope.get("model_version"),
                "persona_version": envelope.get("persona_version"),
                "reason_codes": list(envelope.get("reason_codes") or []),
            }
        )
    state["trace"].append(trace_entry)


async def _run_initial_agents_in_parallel(
    *,
    remaining: List[str],
    state: AgenticState,
    data: Dict[str, Any],
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    post_json: PostJson,
    stage_callback: Optional[StageCallback],
    retry_event_callback: StageEventCallback | None = None,
    degraded_event_callback: StageEventCallback | None = None,
    failure_event_callback: StageEventCallback | None = None,
    recovered_event_callback: StageEventCallback | None = None,
    completed_event_callback: StageEventCallback | None = None,
    log_id: str | None = None,
) -> bool:
    """Run job_requirement and resume_analysis in parallel as the first pipeline step."""
    if not ({"job_requirement", "resume_analysis"} <= set(remaining)):
        return False
    if remaining[0] not in ("job_requirement", "resume_analysis"):
        return False

    async def _run_isolated_stage(agent_id: str, profile: AgentProfile) -> Dict[str, Any]:
        # Each initial stage only depends on the job/candidate payloads, so we can
        # isolate state mutation and merge successful results back deterministically.
        stage_data = copy.deepcopy(data)
        stage_state: AgenticState = {"messages": [], "trace": []}
        output = await _execute_stage(
            agent_id=agent_id,
            profile=profile,
            job=job,
            candidate=candidate,
            data=stage_data,
            state=stage_state,
            post_json=post_json,
            stage_callback=stage_callback,
            retry_event_callback=retry_event_callback,
            degraded_event_callback=degraded_event_callback,
            failure_event_callback=failure_event_callback,
            recovered_event_callback=recovered_event_callback,
            completed_event_callback=completed_event_callback,
            log_id=log_id,
        )
        return {
            "agent_id": agent_id,
            "tool_name": profile["tools"][0],
            "output": output,
            "state": stage_state,
        }

    post_tasks: Dict[str, asyncio.Task[Dict[str, Any]]] = {}
    for agent_id in ("job_requirement", "resume_analysis"):
        profile = AGENT_PROFILES.get(agent_id)
        if not profile:
            return False
        post_tasks[agent_id] = asyncio.create_task(
            _run_isolated_stage(agent_id, profile)
        )

    isolated_results = await asyncio.gather(
        post_tasks["job_requirement"],
        post_tasks["resume_analysis"],
    )
    by_agent = {str(item["agent_id"]): item for item in isolated_results if isinstance(item, dict)}
    for agent_id in ("job_requirement", "resume_analysis"):
        merged = by_agent.get(agent_id)
        if not merged:
            continue
        local_state = merged.get("state")
        if not isinstance(local_state, dict) or not local_state.get("trace"):
            continue
        tool_name = str(merged.get("tool_name") or "").strip()
        output = merged.get("output")
        if not tool_name or not isinstance(output, dict):
            continue
        _update_data(tool_name, output, data)
        state["messages"].extend(
            message for message in local_state.get("messages", []) if isinstance(message, dict)
        )
        state["trace"].extend(
            entry for entry in local_state.get("trace", []) if isinstance(entry, dict)
        )

    for agent_id in ("job_requirement", "resume_analysis"):
        remaining.remove(agent_id)

    return True


def _build_tool_payload(
    tool_name: str,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    data: Dict[str, Any],
) -> Dict[str, Any]:
    created_at = str(job.get("created_at") or datetime.now(timezone.utc).isoformat())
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
        jr_review = data.get("job_requirement_review", {})
        ra_review = data.get("resume_analysis_review", {})
        return {
            "candidate_profile": data.get("candidate_profile", {}),
            "structured_job_requirements": data.get("structured_job_requirements", {}),
            "job_requirement_review": jr_review,
            "resume_analysis_review": ra_review,
            "job_requirement_remarks": str(
                (jr_review.get("detailed_remarks") if isinstance(jr_review, dict) else "")
                or (jr_review.get("summary") if isinstance(jr_review, dict) else "")
                or ""
            ),
            "resume_analysis_remarks": str(
                (ra_review.get("detailed_remarks") if isinstance(ra_review, dict) else "")
                or (ra_review.get("summary") if isinstance(ra_review, dict) else "")
                or ""
            ),
        }
    if tool_name == "fairness":
        m_review = data.get("matching_review", {})
        jr_review = data.get("job_requirement_review", {})
        ra_review = data.get("resume_analysis_review", {})
        return {
            "matching_score": data.get("matching_score", {}),
            "candidate_profile": data.get("candidate_profile", {}),
            "matching_review": m_review,
            "job_requirement_review": jr_review,
            "resume_analysis_review": ra_review,
            "matching_remarks": str(
                (m_review.get("detailed_remarks") if isinstance(m_review, dict) else "")
                or (m_review.get("summary") if isinstance(m_review, dict) else "")
                or ""
            ),
            "job_requirement_remarks": str(
                (jr_review.get("detailed_remarks") if isinstance(jr_review, dict) else "")
                or (jr_review.get("summary") if isinstance(jr_review, dict) else "")
                or ""
            ),
            "resume_analysis_remarks": str(
                (ra_review.get("detailed_remarks") if isinstance(ra_review, dict) else "")
                or (ra_review.get("summary") if isinstance(ra_review, dict) else "")
                or ""
            ),
        }
    if tool_name == "explanation":
        return {
            "matching_score": data.get("matching_score", {}),
            "fairness_audit": data.get("fairness_audit", {}),
            "candidate_profile": data.get("candidate_profile", {}),
            "job_requirement_review": data.get("job_requirement_review", {}),
            "resume_analysis_review": data.get("resume_analysis_review", {}),
            "matching_review": data.get("matching_review", {}),
            "fairness_review": data.get("fairness_review", {}),
        }
    if tool_name == "escalation":
        _fa_adjusted = data.get("fairness_audit", {}).get("adjusted_score")
        _ms_score = data.get("matching_score", {}).get("score", 0)
        return {
            "adjusted_score": _fa_adjusted if _fa_adjusted is not None else _ms_score,
            "matching_score": data.get("matching_score", {}),
            "fairness_audit": data.get("fairness_audit", {}),
            "explanation": data.get("explanation", {}),
            "explanation_review": data.get("explanation_review", {}),
            "job_requirement_review": data.get("job_requirement_review", {}),
            "resume_analysis_review": data.get("resume_analysis_review", {}),
            "matching_review": data.get("matching_review", {}),
            "fairness_review": data.get("fairness_review", {}),
        }
    return {}


def _as_mapping(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    return {}


def _as_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    cleaned: list[str] = []
    for item in value:
        text = str(item).strip()
        if text:
            cleaned.append(text)
    return cleaned


def _unique_strings(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in values:
        text = str(item).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _normalize_reason_code(value: Any) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", str(value or "").strip()).strip("_").upper()
    return cleaned[:80]


def _stage_payload(tool_name: str, output: Dict[str, Any]) -> Dict[str, Any]:
    payload_key = _AGENT_OUTPUT_KEYS.get(tool_name)
    if not payload_key:
        return {}
    payload = output.get(payload_key)
    return dict(payload) if isinstance(payload, dict) else {}


def _stage_flags(tool_name: str, output: Dict[str, Any]) -> list[str]:
    payload = _stage_payload(tool_name, output)
    review = _as_mapping(output.get("review"))
    if tool_name == "job_requirement":
        return _unique_strings(
            _as_string_list(payload.get("ambiguous_terms")) or _as_string_list(review.get("ambiguities"))
        )
    if tool_name == "resume_analysis":
        return _unique_strings(
            _as_string_list(review.get("ambiguities")) or _as_string_list(review.get("unresolved_concerns"))
        )
    if tool_name == "matching":
        return _unique_strings(
            _as_string_list(payload.get("insufficient_evidence_reasons")) or _as_string_list(review.get("ambiguities"))
        )
    if tool_name == "fairness":
        return _unique_strings(_as_string_list(payload.get("flags")) or _as_string_list(review.get("ambiguities")))
    if tool_name == "explanation":
        return _unique_strings(
            _as_string_list(review.get("ambiguities")) or _as_string_list(review.get("unresolved_concerns"))
        )
    if tool_name == "escalation":
        return _unique_strings(
            _as_string_list(payload.get("decision_path")) or _as_string_list(review.get("ambiguities"))
        )
    return []


def _stage_reason_codes(tool_name: str, output: Dict[str, Any], *, flags: list[str]) -> list[str]:
    payload = _stage_payload(tool_name, output)
    runtime = _as_mapping(output.get("analysis_runtime"))
    codes: list[str] = []
    runtime_error_code = _normalize_reason_code(runtime.get("error_code"))
    if runtime_error_code:
        codes.append(runtime_error_code)
    if tool_name == "job_requirement" and flags:
        codes.append("AMBIGUOUS_TERMS_PRESENT")
    elif tool_name == "resume_analysis" and flags:
        codes.append("RESUME_ANALYSIS_REQUIRES_REVIEW")
    elif tool_name == "matching":
        codes.extend(_as_string_list(payload.get("insufficient_evidence_reasons")))
    elif tool_name == "fairness":
        risk_level = str(payload.get("fairness_risk") or payload.get("risk_level") or "").strip().upper()
        if risk_level and risk_level != "LOW":
            codes.append(f"FAIRNESS_{risk_level}_RISK")
        if bool(payload.get("needs_review")):
            codes.append("FAIRNESS_REVIEW_REQUIRED")
    elif tool_name == "explanation" and flags:
        codes.append("EXPLANATION_REQUIRES_REVIEW")
    elif tool_name == "escalation":
        codes.append(str(payload.get("reason_code") or ""))
    codes.extend(flags)
    normalized = [_normalize_reason_code(item) for item in codes]
    return [item for item in _unique_strings(normalized) if item]


def _stage_score(tool_name: str, output: Dict[str, Any]) -> float | None:
    payload = _stage_payload(tool_name, output)
    if tool_name == "matching":
        raw_score = payload.get("score")
    elif tool_name == "fairness":
        raw_score = payload.get("adjusted_score")
    else:
        raw_score = None
    if not isinstance(raw_score, (int, float)):
        return None
    return max(0.0, min(100.0, float(raw_score)))


def _stage_confidence(tool_name: str, output: Dict[str, Any]) -> float | None:
    payload = _stage_payload(tool_name, output)
    review = _as_mapping(output.get("review"))
    if tool_name == "matching":
        raw_confidence = payload.get("confidence", review.get("confidence"))
    elif tool_name == "escalation":
        raw_confidence = payload.get("confidence", review.get("confidence"))
    else:
        raw_confidence = review.get("confidence")
    if not isinstance(raw_confidence, (int, float)):
        return None
    confidence = float(raw_confidence)
    if confidence > 1.0:
        confidence = confidence / 100.0
    return max(0.0, min(1.0, confidence))


def _canonical_status(output: Dict[str, Any]) -> str:
    runtime = _as_mapping(output.get("analysis_runtime"))
    review = _as_mapping(output.get("review"))
    runtime_status = str(runtime.get("status") or "").strip().lower()
    review_status = str(review.get("status") or "").strip().lower()
    if runtime_status == "degraded" or review_status == "degraded":
        return "degraded"
    return "completed"


def _build_agent_output_envelope(
    tool_name: str,
    output: Dict[str, Any],
    data: Dict[str, Any],
) -> Dict[str, Any] | None:
    if tool_name not in _AGENT_OUTPUT_KEYS:
        return None
    payload = _stage_payload(tool_name, output)
    review = _as_mapping(output.get("review"))
    runtime = _as_mapping(output.get("analysis_runtime"))
    flags = _stage_flags(tool_name, output)
    reason_codes = _stage_reason_codes(tool_name, output, flags=flags)[:24]
    candidate_id = (
        str(payload.get("candidate_id") or data.get("candidate_id") or data.get("candidate_profile", {}).get("candidate_id") or "")
        .strip()
    )
    persona_version = str(review.get("persona_version") or _PERSONA_VERSION_FALLBACKS.get(tool_name, "")).strip()
    model_version = str(runtime.get("model_version") or runtime.get("model") or "").strip()
    try:
        return AgentOutputEnvelope(
            workflow_id=str(data.get("workflow_id") or data.get("trace_id") or "").strip(),
            candidate_id=candidate_id,
            stage_name=tool_name,
            agent_name=str(AGENT_PROFILES.get(tool_name, {}).get("name") or tool_name).strip(),
            canonical_status=_canonical_status(output),
            score=_stage_score(tool_name, output),
            confidence=_stage_confidence(tool_name, output),
            reason_codes=reason_codes,
            flags=flags[:24],
            structured_output=payload,
            detailed_remarks=str(review.get("detailed_remarks") or "").strip(),
            model_version=model_version,
            persona_version=persona_version,
            started_at=str(runtime.get("started_at") or "").strip(),
            completed_at=str(runtime.get("completed_at") or "").strip(),
        ).model_dump()
    except ValidationError as exc:
        raise DownstreamContractError(f"{tool_name} output envelope is invalid") from exc


def _extract_analysis_runtime(output: Dict[str, Any]) -> Dict[str, Any] | None:
    runtime = output.get("analysis_runtime")
    if not isinstance(runtime, dict):
        return None
    model = str(runtime.get("model") or "").strip()
    model_version = str(runtime.get("model_version") or model).strip()
    reasoning_effort = str(runtime.get("reasoning_effort") or "").strip().lower()
    provider = str(runtime.get("provider") or "openai").strip().lower()
    latency_raw = runtime.get("latency_ms", 0)
    try:
        latency_ms = int(latency_raw)
    except (TypeError, ValueError):
        latency_ms = 0
    error_code = str(runtime.get("error_code") or "").strip().upper()
    fallback_used = bool(runtime.get("fallback_used"))
    provider_status = str(runtime.get("provider_status") or ("failed" if error_code else "ok")).strip().lower()
    status = str(runtime.get("status") or "degraded").strip().lower()
    if status not in {"ok", "degraded", "fallback"}:
        status = "degraded"
    if status == "ok" and (provider_status == "failed" or error_code):
        status = "degraded"
    output_source = str(runtime.get("output_source") or "openai").strip().lower() or "openai"
    error_detail = str(runtime.get("error_detail") or "").strip()
    response_status = str(runtime.get("response_status") or "").strip().lower()
    incomplete_reason = str(runtime.get("incomplete_reason") or "").strip().lower()
    failure_bucket = str(runtime.get("failure_bucket") or "").strip().lower()
    started_at = str(runtime.get("started_at") or "").strip()
    completed_at = str(runtime.get("completed_at") or "").strip()
    return {
        "model": model,
        "model_version": model_version,
        "reasoning_effort": reasoning_effort,
        "provider": provider,
        "latency_ms": max(0, latency_ms),
        "status": status,
        "error_code": error_code,
        "output_source": output_source,
        "fallback_used": fallback_used,
        "provider_status": provider_status,
        "error_detail": error_detail,
        "response_status": response_status,
        "incomplete_reason": incomplete_reason,
        "failure_bucket": failure_bucket,
        "started_at": started_at,
        "completed_at": completed_at,
    }


def _attach_analysis_runtime(normalized: Dict[str, Any], original: Dict[str, Any]) -> Dict[str, Any]:
    runtime = _extract_analysis_runtime(original)
    if runtime is not None:
        normalized["analysis_runtime"] = runtime
    return normalized


def _normalize_unit_interval(value: Any, *, field_name: str) -> float:
    if not isinstance(value, (int, float)):
        raise DownstreamContractError(f"{field_name} must be numeric")
    normalized = float(value)
    if normalized > 1.0:
        normalized = normalized / 100.0
    return max(0.0, min(1.0, normalized))


def _normalize_matching_payload(output: Dict[str, Any]) -> Dict[str, Any]:
    raw_match = output.get("matching_score")
    if isinstance(raw_match, dict):
        payload = dict(raw_match)
    else:
        payload = dict(output)
    review = output.get("review")
    if not isinstance(review, dict):
        raise DownstreamContractError("matching output missing review")

    if "score" not in payload:
        raise DownstreamContractError("matching output missing score")
    score_raw = payload.get("score")
    if not isinstance(score_raw, (int, float)):
        raise DownstreamContractError("matching output score must be numeric")
    score = float(score_raw)

    score_components = _as_mapping(payload.get("score_components"))
    eligibility_components_raw = payload.get("eligibility_components")
    eligibility_components = _as_mapping(eligibility_components_raw)
    missing_skills_raw = payload.get("missing_skills")
    missing_skills = _as_mapping(missing_skills_raw)
    if not missing_skills:
        missing_skills = {"mandatory": [], "preferred": []}

    reasoning = str(payload.get("reasoning") or "").strip()
    if not reasoning:
        raise DownstreamContractError("matching output missing reasoning")

    matched_skills = _as_mapping(payload.get("matched_skills"))
    evidence = _as_string_list(payload.get("evidence"))
    if not evidence:
        raise DownstreamContractError("matching output missing evidence")

    confidence: float | None = None
    confidence_raw = payload.get("confidence")
    if isinstance(confidence_raw, (int, float)):
        confidence = float(confidence_raw)
        if confidence > 1.0:
            confidence = confidence / 100.0
        confidence = max(0.0, min(1.0, confidence))

    evidence_confidence: float | None = None
    evidence_confidence_raw = payload.get("evidence_confidence")
    if isinstance(evidence_confidence_raw, (int, float)):
        evidence_confidence = float(evidence_confidence_raw)
        if evidence_confidence > 1.0:
            evidence_confidence = evidence_confidence / 100.0
        evidence_confidence = max(0.0, min(1.0, evidence_confidence))
    elif confidence is not None:
        evidence_confidence = confidence

    insufficient_evidence_reasons = _as_string_list(payload.get("insufficient_evidence_reasons"))
    role_family = str(payload.get("role_family") or "").strip().lower() or "generalist"
    scoring_profile = str(payload.get("scoring_profile") or "").strip() or role_family
    criteria_version = str(payload.get("criteria_version") or "").strip() or "eligibility_v1"

    return _attach_analysis_runtime({
        "matching_score": {
            "score": score,
            "merit_score": float(payload.get("merit_score", score) or score),
            "score_components": score_components,
            "eligibility_components": eligibility_components,
            "criteria_version": criteria_version,
            "missing_skills": missing_skills,
            "reasoning": reasoning,
            "matched_skills": matched_skills,
            "matched_evidence": _as_string_list(payload.get("matched_evidence")),
            "evidence": evidence,
            "confidence": confidence,
            "evidence_confidence": evidence_confidence,
            "insufficient_evidence_reasons": insufficient_evidence_reasons,
            "role_family": role_family,
            "scoring_profile": scoring_profile,
        },
        "review": review,
    }, output)


def _normalize_escalation_payload(output: Dict[str, Any]) -> Dict[str, Any]:
    decision_raw = output.get("escalation_decision")
    if not isinstance(decision_raw, dict):
        raise DownstreamContractError("escalation output missing escalation_decision")

    review = output.get("review")
    if not isinstance(review, dict):
        raise DownstreamContractError("escalation output missing review")

    action = str(decision_raw.get("action") or "").strip().upper()
    if action not in _DECISION_ACTIONS:
        raise DownstreamContractError("escalation output action is invalid")

    reason = str(decision_raw.get("reason") or "").strip()
    if not reason:
        raise DownstreamContractError("escalation output missing reason")

    if "confidence" not in decision_raw:
        raise DownstreamContractError("escalation output missing confidence")
    confidence = _normalize_unit_interval(
        decision_raw.get("confidence"),
        field_name="escalation output confidence",
    )

    normalized_reason_code = str(decision_raw.get("reason_code") or "MANUAL_REVIEW_BAND").strip().upper()
    decision_path = _as_string_list(decision_raw.get("decision_path"))

    try:
        normalized_decision = EscalationDecision(
            action=action,
            confidence=confidence,
            reason=reason,
            reason_code=normalized_reason_code,
            decision_path=decision_path,
            fairness_hard_gate_applied=bool(decision_raw.get("fairness_hard_gate_applied", False)),
            policy_version=str(decision_raw.get("policy_version") or "").strip(),
            score=decision_raw.get("score"),
            confidence_pct=decision_raw.get("confidence_pct"),
            fairness_risk_score=decision_raw.get("fairness_risk_score"),
            fairness_signal_available=decision_raw.get("fairness_signal_available"),
            evidence_signal_available=decision_raw.get("evidence_signal_available"),
            mandatory_gap_signal_available=decision_raw.get("mandatory_gap_signal_available"),
            fairness_findings=list(decision_raw.get("fairness_findings") or []),
            fairness_routing_reason=str(decision_raw.get("fairness_routing_reason") or ""),
            evidence_status=str(decision_raw.get("evidence_status") or ""),
            blocking_mandatory_gaps=list(decision_raw.get("blocking_mandatory_gaps") or []),
            insufficient_evidence_reasons=list(decision_raw.get("insufficient_evidence_reasons") or []),
            auto_approve_eligible=decision_raw.get("auto_approve_eligible"),
            auto_approve_blockers=list(decision_raw.get("auto_approve_blockers") or []),
        ).model_dump()
    except ValidationError as exc:
        raise DownstreamContractError("escalation output is invalid") from exc

    return _attach_analysis_runtime(
        {
            "escalation_decision": normalized_decision,
            "review": review,
        },
        output,
    )


def _normalize_tool_output(tool_name: str, output: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(output, dict):
        raise DownstreamContractError(f"{tool_name} output must be an object")

    if tool_name == "job_requirement":
        requirements = output.get("structured_job_requirements")
        if not isinstance(requirements, dict):
            raise DownstreamContractError("job_requirement output missing structured_job_requirements")
        if not isinstance(output.get("review"), dict):
            raise DownstreamContractError("job_requirement output missing review")
        return _attach_analysis_runtime(dict(output), output)

    if tool_name == "resume_analysis":
        candidate_profile = output.get("candidate_profile")
        if not isinstance(candidate_profile, dict):
            raise DownstreamContractError("resume_analysis output missing candidate_profile")
        if not isinstance(output.get("review"), dict):
            raise DownstreamContractError("resume_analysis output missing review")
        return _attach_analysis_runtime(dict(output), output)

    if tool_name == "matching":
        return _normalize_matching_payload(output)

    if tool_name == "fairness":
        audit = output.get("fairness_audit")
        if not isinstance(audit, dict):
            raise DownstreamContractError("fairness output missing fairness_audit")

        risk_level = str(audit.get("risk_level") or "").strip().upper()
        if risk_level not in {"LOW", "MEDIUM", "HIGH"}:
            risk_level = "HIGH" if bool(audit.get("bias_detected", False)) else "LOW"

        needs_review = bool(audit.get("needs_review", False))
        if risk_level != "LOW":
            needs_review = True

        recommendation = str(audit.get("recommendation") or "").strip().upper()
        if recommendation not in _DECISION_ACTIONS:
            recommendation = "ESCALATE" if needs_review else "ACCEPT"

        normalized = dict(output)
        normalized["fairness_audit"] = {
            "is_fair": bool(audit.get("is_fair", False)),
            "flags": _as_string_list(audit.get("flags")),
            "bias_detected": bool(audit.get("bias_detected", False)),
            "recommendation": recommendation,
            "risk_level": risk_level,
            "fairness_risk": risk_level,
            "fairness_penalty_points": int(audit.get("fairness_penalty_points", 0) or 0),
            "adjusted_score": audit.get("adjusted_score"),
            "needs_review": needs_review,
        }
        normalized["review"] = _as_mapping(output.get("review"))
        return _attach_analysis_runtime(normalized, output)

    if tool_name == "explanation":
        explanation = output.get("explanation")
        if not isinstance(explanation, dict):
            raise DownstreamContractError("explanation output missing explanation")
        summary = str(explanation.get("summary") or "").strip()
        if not summary:
            raise DownstreamContractError("explanation.summary is required")
        review = output.get("review")
        if not isinstance(review, dict):
            raise DownstreamContractError("explanation output missing review")
        normalized = dict(output)
        normalized["explanation"] = {
            "summary": summary,
            "detailed_explanation": str(explanation.get("detailed_explanation") or summary).strip(),
            "key_points": _as_string_list(explanation.get("key_points")),
            "evidence_citations": _as_string_list(explanation.get("evidence_citations")),
        }
        return _attach_analysis_runtime(normalized, output)

    if tool_name == "escalation":
        return _normalize_escalation_payload(output)

    return _attach_analysis_runtime(dict(output), output)


def _update_data(tool_name: str, output: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
    normalized_output = _normalize_tool_output(tool_name, output)
    runtime = normalized_output.get("analysis_runtime")
    if isinstance(runtime, dict):
        analysis_runtime = data.setdefault("analysis_runtime", {})
        analysis_runtime[tool_name] = runtime
        if str(runtime.get("status") or "").strip().lower() == "degraded":
            degraded = data.setdefault("analysis_degraded", [])
            degraded.append(
                {
                    "agent": tool_name,
                    "error_code": str(runtime.get("error_code") or "MODEL_UNAVAILABLE"),
                }
            )
        elif bool(runtime.get("fallback_used")):
            fallbacks = data.setdefault("analysis_fallbacks", [])
            fallbacks.append(
                {
                    "agent": tool_name,
                    "error_code": str(runtime.get("error_code") or "").strip().upper(),
                    "output_source": str(runtime.get("output_source") or "").strip().lower(),
                }
            )
    envelope = _build_agent_output_envelope(tool_name, normalized_output, data)
    if isinstance(envelope, dict):
        normalized_output["agent_output_envelope"] = envelope
        envelopes = data.setdefault("agent_output_envelopes", {})
        envelopes[tool_name] = envelope
    if tool_name == "job_requirement":
        data["structured_job_requirements"] = normalized_output.get("structured_job_requirements", {})
        data["job_requirement_review"] = normalized_output.get("review", {})
    elif tool_name == "resume_analysis":
        data["candidate_profile"] = normalized_output.get("candidate_profile", {})
        data["resume_analysis_review"] = normalized_output.get("review", {})
    elif tool_name == "matching":
        data["matching_score"] = normalized_output.get("matching_score", {})
        data["matching_review"] = normalized_output.get("review", {})
    elif tool_name == "fairness":
        data["fairness_audit"] = normalized_output.get("fairness_audit", {})
        data["fairness_review"] = normalized_output.get("review", {})
    elif tool_name == "explanation":
        data["explanation"] = normalized_output.get("explanation", {})
        data["explanation_review"] = normalized_output.get("review", {})
    elif tool_name == "escalation":
        data["escalation_decision"] = normalized_output.get("escalation_decision", {})
        data["escalation_review"] = normalized_output.get("review", {})

    # Capture verbose log entry for verifier audit trail
    verbose_entry = {
        "agent": tool_name,
        "output_keys": list(normalized_output.keys()),
        "analysis_runtime": runtime if isinstance(runtime, dict) else {},
    }
    if isinstance(envelope, dict):
        verbose_entry.update(
            {
                "workflow_id": envelope.get("workflow_id"),
                "candidate_id": envelope.get("candidate_id"),
                "canonical_status": envelope.get("canonical_status"),
                "model_version": envelope.get("model_version"),
                "persona_version": envelope.get("persona_version"),
                "reason_codes": list(envelope.get("reason_codes") or []),
                "flags": list(envelope.get("flags") or []),
            }
        )
    if tool_name == "job_requirement":
        verbose_entry["remarks"] = str(normalized_output.get("review", {}).get("detailed_remarks", ""))
    elif tool_name == "resume_analysis":
        verbose_entry["remarks"] = str(normalized_output.get("review", {}).get("detailed_remarks", ""))
    elif tool_name == "matching":
        verbose_entry["remarks"] = str(normalized_output.get("review", {}).get("detailed_remarks", ""))
    elif tool_name == "fairness":
        verbose_entry["remarks"] = str(normalized_output.get("review", {}).get("detailed_remarks", ""))
    elif tool_name == "explanation":
        verbose_entry["remarks"] = str(normalized_output.get("review", {}).get("detailed_remarks", ""))
    elif tool_name == "escalation":
        verbose_entry["remarks"] = str(normalized_output.get("review", {}).get("detailed_remarks", ""))
    verbose_log = data.setdefault("agent_verbose_log", [])
    verbose_log.append(verbose_entry)

    return normalized_output


def _agentic_summary(data: Dict[str, Any]) -> str:
    decision = data.get("escalation_decision", {}).get("action", "ESCALATE")
    fairness = data.get("fairness_audit", {}).get("is_fair", True)
    degraded_count = len(data.get("analysis_degraded", [])) if isinstance(data.get("analysis_degraded"), list) else 0
    fallback_count = len(data.get("analysis_fallbacks", [])) if isinstance(data.get("analysis_fallbacks"), list) else 0
    return f"Decision {decision}. Fairness ok={fairness}. Degraded stages={degraded_count}. Fallback stages={fallback_count}."


def build_reasoning_trace(
    *,
    data: Dict[str, Any],
    trace_entries: List[Dict[str, Any]],
    trace_id: str,
    orchestration: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    analysis_runtime = data.get("analysis_runtime", {}) if isinstance(data.get("analysis_runtime"), dict) else {}
    degraded_entries = data.get("analysis_degraded", []) if isinstance(data.get("analysis_degraded"), list) else []
    fallback_entries = data.get("analysis_fallbacks", []) if isinstance(data.get("analysis_fallbacks"), list) else []
    stage_envelopes = (
        data.get("agent_output_envelopes", {}) if isinstance(data.get("agent_output_envelopes"), dict) else {}
    )
    adjusted_score = max(
        0.0,
        float(data.get("matching_score", {}).get("score", 0.0) or 0.0)
        - float(data.get("fairness_audit", {}).get("fairness_penalty_points", 0) or 0.0),
    )
    trace = {
        "workflow_id": data.get("workflow_id"),
        "public_workflow_id": data.get("public_workflow_id"),
        "workflow_state": data.get("workflow_state"),
        "candidate_id": data.get("candidate_id"),
        "job_requirement_review": {
            "structured_job_requirements": data.get("structured_job_requirements", {}),
            "review": data.get("job_requirement_review", {}),
            "analysis_runtime": analysis_runtime.get("job_requirement"),
            "agent_output_envelope": stage_envelopes.get("job_requirement"),
        },
        "resume_analysis_review": {
            "candidate_profile": data.get("candidate_profile", {}),
            "review": data.get("resume_analysis_review", {}),
            "analysis_runtime": analysis_runtime.get("resume_analysis"),
            "agent_output_envelope": stage_envelopes.get("resume_analysis"),
        },
        "matching_review": {
            "matching_score": data.get("matching_score", {}),
            "review": data.get("matching_review", {}),
            "analysis_runtime": analysis_runtime.get("matching"),
            "agent_output_envelope": stage_envelopes.get("matching"),
        },
        "fairness_review": {
            "fairness_audit": data.get("fairness_audit", {}),
            "review": data.get("fairness_review", {}),
            "analysis_runtime": analysis_runtime.get("fairness"),
            "agent_output_envelope": stage_envelopes.get("fairness"),
        },
        "explanation_review": {
            "explanation": data.get("explanation", {}),
            "review": data.get("explanation_review", {}),
            "analysis_runtime": analysis_runtime.get("explanation"),
            "agent_output_envelope": stage_envelopes.get("explanation"),
        },
        "job_requirement_interpretation": {
            "structured_job_requirements": data.get("structured_job_requirements", {}),
            "agent_output_envelope": stage_envelopes.get("job_requirement"),
        },
        "resume_analysis": {
            "candidate_profile": data.get("candidate_profile", {}),
            "agent_output_envelope": stage_envelopes.get("resume_analysis"),
        },
        "candidate_matching": {
            "matching_score": data.get("matching_score", {}),
            "agent_output_envelope": stage_envelopes.get("matching"),
        },
        "explanation": {
            "explanation": data.get("explanation", {}),
            "agent_output_envelope": stage_envelopes.get("explanation"),
        },
        "escalation_decision": {
            "escalation_decision": data.get("escalation_decision", {}),
            "review": data.get("escalation_review", {}),
            "analysis_runtime": analysis_runtime.get("escalation"),
            "agent_output_envelope": stage_envelopes.get("escalation"),
        },
        "agent_output_envelopes": stage_envelopes,
        "agent_verbose_log": data.get("agent_verbose_log", []),
        "agentic_trace": trace_entries,
        "agentic_summary": _agentic_summary(data),
        "analysis_runtime": analysis_runtime,
        "analysis_engine": "gpt-5.4",
        "analysis_runtime_version": "2",
        "analysis_degraded": degraded_entries,
        "analysis_fallbacks": fallback_entries,
        "adjusted_score": adjusted_score,
        "trace_id": trace_id,
    }
    if isinstance(orchestration, dict):
        trace["orchestration"] = orchestration
    return trace


async def run_agentic_pipeline(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
    job_id: str,
    post_json: PostJson,
    stage_callback: Optional[StageCallback] = None,
    retry_event_callback: StageEventCallback | None = None,
    degraded_event_callback: StageEventCallback | None = None,
    failure_event_callback: StageEventCallback | None = None,
    recovered_event_callback: StageEventCallback | None = None,
    completed_event_callback: StageEventCallback | None = None,
    log_id: str | None = None,
) -> Dict[str, Any]:
    state: AgenticState = {"messages": [], "trace": [], "log_id": log_id}
    data: Dict[str, Any] = build_pipeline_context(job=job, candidate=candidate, trace_id=trace_id)
    remaining = list(EXECUTION_AGENT_ORDER)
    while remaining:
        if await _run_initial_agents_in_parallel(
            remaining=remaining,
            state=state,
            data=data,
            job=job,
            candidate=candidate,
            post_json=post_json,
            stage_callback=stage_callback,
            retry_event_callback=retry_event_callback,
            degraded_event_callback=degraded_event_callback,
            failure_event_callback=failure_event_callback,
            recovered_event_callback=recovered_event_callback,
            completed_event_callback=completed_event_callback,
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

        await _execute_stage(
            agent_id=next_agent,
            profile=profile,
            job=job,
            candidate=candidate,
            data=data,
            state=state,
            post_json=post_json,
            stage_callback=stage_callback,
            retry_event_callback=retry_event_callback,
            degraded_event_callback=degraded_event_callback,
            failure_event_callback=failure_event_callback,
            recovered_event_callback=recovered_event_callback,
            completed_event_callback=completed_event_callback,
            log_id=log_id
        )

        remaining.remove(next_agent)

    analysis_runtime = data.get("analysis_runtime", {}) if isinstance(data.get("analysis_runtime"), dict) else {}
    degraded_entries = data.get("analysis_degraded", []) if isinstance(data.get("analysis_degraded"), list) else []
    fallback_entries = data.get("analysis_fallbacks", []) if isinstance(data.get("analysis_fallbacks"), list) else []
    degraded_agents = [str(item.get("agent") or "").strip() for item in degraded_entries if isinstance(item, dict)]

    matching_score = data.get("matching_score", {}).get("score", 0)
    explanation = data.get("explanation", {}).get("summary", "")
    adjusted_score = max(
        0.0,
        float(matching_score or 0.0) - float(data.get("fairness_audit", {}).get("fairness_penalty_points", 0) or 0.0),
    )
    resolved_action = str(data.get("escalation_decision", {}).get("action") or "").strip().upper()
    if resolved_action in _DECISION_ACTIONS:
        provisional_action = resolved_action
    else:
        provisional_action = (
            "ESCALATE"
            if degraded_agents
            else str(
                data.get("fairness_audit", {}).get("recommendation")
                or "ESCALATE"
            )
        )
    confidence = data.get("escalation_decision", {}).get("confidence")
    if not isinstance(confidence, (int, float)):
        confidence = data.get("matching_score", {}).get("confidence")

    trace = build_reasoning_trace(data=data, trace_entries=state["trace"], trace_id=trace_id)

    screening_result = ScreeningResult(
        candidate_id=candidate["candidate_id"],
        job_id=str(job_id),
        action=provisional_action if provisional_action in _DECISION_ACTIONS else "ESCALATE",
        score=matching_score,
        confidence=confidence,
        explanation=explanation,
        reasoning_trace=trace,
        should_escalate=provisional_action == "ESCALATE",
    ).model_dump()

    return {
        "screening_result": screening_result,
        "trace": trace,
    }
