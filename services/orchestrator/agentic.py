"""Agentic orchestration helpers inspired by SAMPLE_PROJECT."""
from __future__ import annotations

import asyncio
import os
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
_DECISION_ACTIONS = {"ACCEPT", "REJECT", "ESCALATE"}


class DownstreamContractError(RuntimeError):
    """Raised when a downstream service violates the orchestrator contract."""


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
    runtime = output.get("analysis_runtime")
    runtime_suffix = ""
    if isinstance(runtime, dict):
        status = str(runtime.get("status") or "").strip().lower()
        if status:
            runtime_suffix = f" runtime={status}"
    if tool_name == "job_requirement":
        req = output.get("structured_job_requirements", {})
        mandatory = req.get("mandatory_skills", [])
        preferred = req.get("preferred_skills", [])
        return f"mandatory={len(mandatory)} preferred={len(preferred)}{runtime_suffix}"
    if tool_name == "resume_analysis":
        profile = output.get("candidate_profile", {})
        skills = profile.get("skills", [])
        return f"skills={len(skills)}{runtime_suffix}"
    if tool_name == "localization":
        result = output.get("localization_result", {})
        lang = result.get("detected_language", "unknown")
        translated = result.get("translation_applied", False)
        return f"lang={lang} translated={translated}{runtime_suffix}"
    if tool_name == "skill_normalization":
        result = output.get("skill_normalization", {})
        profile = result.get("normalized_candidate_profile", {})
        skills = profile.get("skills", [])
        return f"normalized_skills={len(skills)}{runtime_suffix}"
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


async def _select_next_agent(state: AgenticState, remaining: List[str]) -> str:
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

Choose the most relevant next agent based on completed work and remaining steps.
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
    if agent_id in remaining:
        return agent_id
    return remaining[0]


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
        normalized_output = _update_data(tool_name, output, data)
        _record_agent_result(
            state=state,
            agent_id=agent_id,
            profile=profile_by_agent[agent_id],
            tool_name=tool_name,
            output=normalized_output,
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
        return {
            "matching_score": data.get("matching_score", {}),
            "candidate_profile": data.get("candidate_profile", {}),
        }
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


def _extract_analysis_runtime(output: Dict[str, Any]) -> Dict[str, Any] | None:
    runtime = output.get("analysis_runtime")
    if not isinstance(runtime, dict):
        return None
    model = str(runtime.get("model") or "").strip()
    reasoning_effort = str(runtime.get("reasoning_effort") or "").strip().lower()
    provider = str(runtime.get("provider") or "openai").strip().lower()
    status = str(runtime.get("status") or "degraded").strip().lower()
    if status not in {"ok", "degraded"}:
        status = "degraded"
    latency_raw = runtime.get("latency_ms", 0)
    try:
        latency_ms = int(latency_raw)
    except (TypeError, ValueError):
        latency_ms = 0
    error_code = str(runtime.get("error_code") or "").strip().upper()
    return {
        "model": model,
        "reasoning_effort": reasoning_effort,
        "provider": provider,
        "latency_ms": max(0, latency_ms),
        "status": status,
        "error_code": error_code,
    }


def _attach_analysis_runtime(normalized: Dict[str, Any], original: Dict[str, Any]) -> Dict[str, Any]:
    runtime = _extract_analysis_runtime(original)
    if runtime is not None:
        normalized["analysis_runtime"] = runtime
    return normalized


def _normalize_matching_payload(output: Dict[str, Any]) -> Dict[str, Any]:
    raw_match = output.get("matching_score")
    if isinstance(raw_match, dict):
        payload = dict(raw_match)
    else:
        payload = dict(output)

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
            "score_components": score_components,
            "eligibility_components": eligibility_components,
            "criteria_version": criteria_version,
            "missing_skills": missing_skills,
            "reasoning": reasoning,
            "matched_skills": matched_skills,
            "evidence": evidence,
            "confidence": confidence,
            "evidence_confidence": evidence_confidence,
            "insufficient_evidence_reasons": insufficient_evidence_reasons,
            "role_family": role_family,
            "scoring_profile": scoring_profile,
        }
    }, output)


def _normalize_tool_output(tool_name: str, output: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(output, dict):
        raise DownstreamContractError(f"{tool_name} output must be an object")

    if tool_name == "job_requirement":
        requirements = output.get("structured_job_requirements")
        if not isinstance(requirements, dict):
            raise DownstreamContractError("job_requirement output missing structured_job_requirements")
        return _attach_analysis_runtime(dict(output), output)

    if tool_name == "localization":
        localization = output.get("localization_result")
        if not isinstance(localization, dict):
            raise DownstreamContractError("localization output missing localization_result")
        if not isinstance(localization.get("normalized_text"), str):
            raise DownstreamContractError("localization_result.normalized_text must be a string")
        return _attach_analysis_runtime(dict(output), output)

    if tool_name == "resume_analysis":
        candidate_profile = output.get("candidate_profile")
        if not isinstance(candidate_profile, dict):
            raise DownstreamContractError("resume_analysis output missing candidate_profile")
        return _attach_analysis_runtime(dict(output), output)

    if tool_name == "skill_normalization":
        normalized = output.get("skill_normalization")
        if not isinstance(normalized, dict):
            raise DownstreamContractError("skill_normalization output missing skill_normalization")
        if not isinstance(normalized.get("normalized_candidate_profile"), dict):
            raise DownstreamContractError("skill_normalization missing normalized_candidate_profile")
        if not isinstance(normalized.get("normalized_job_requirements"), dict):
            raise DownstreamContractError("skill_normalization missing normalized_job_requirements")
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
            "needs_review": needs_review,
        }
        return _attach_analysis_runtime(normalized, output)

    if tool_name == "explanation":
        explanation = output.get("explanation")
        if not isinstance(explanation, dict):
            raise DownstreamContractError("explanation output missing explanation")
        summary = str(explanation.get("summary") or "").strip()
        if not summary:
            raise DownstreamContractError("explanation.summary is required")
        normalized = dict(output)
        normalized["explanation"] = {
            "summary": summary,
            "key_points": _as_string_list(explanation.get("key_points")),
            "evidence_citations": _as_string_list(explanation.get("evidence_citations")),
        }
        return _attach_analysis_runtime(normalized, output)

    if tool_name == "escalation":
        decision = output.get("escalation_decision")
        if not isinstance(decision, dict):
            raise DownstreamContractError("escalation output missing escalation_decision")
        action = str(decision.get("action") or "").strip().upper()
        if action not in _DECISION_ACTIONS:
            raise DownstreamContractError("escalation_decision.action is invalid")
        confidence_raw = decision.get("confidence")
        if not isinstance(confidence_raw, (int, float)):
            raise DownstreamContractError("escalation_decision.confidence must be numeric")
        confidence = float(confidence_raw)
        if confidence > 1.0:
            confidence = confidence / 100.0
        confidence = max(0.0, min(1.0, confidence))
        reason = str(decision.get("reason") or "").strip()
        if not reason:
            raise DownstreamContractError("escalation_decision.reason is required")
        reason_code = str(decision.get("reason_code") or "").strip().upper() or "MANUAL_REVIEW_BAND"
        decision_path = _as_string_list(decision.get("decision_path"))
        normalized = dict(output)
        normalized["escalation_decision"] = {
            "action": action,
            "confidence": confidence,
            "reason": reason,
            "reason_code": reason_code,
            "decision_path": decision_path,
        }
        normalized["should_escalate"] = action == "ESCALATE"
        return _attach_analysis_runtime(normalized, output)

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
    if tool_name == "job_requirement":
        data["structured_job_requirements"] = normalized_output.get("structured_job_requirements", {})
    elif tool_name == "localization":
        data["localization_result"] = normalized_output.get("localization_result", {})
    elif tool_name == "resume_analysis":
        data["candidate_profile"] = normalized_output.get("candidate_profile", {})
    elif tool_name == "skill_normalization":
        skill_result = normalized_output.get("skill_normalization", {})
        data["skill_normalization"] = skill_result
        data["normalized_candidate_profile"] = skill_result.get("normalized_candidate_profile", {})
        data["normalized_job_requirements"] = skill_result.get("normalized_job_requirements", {})
    elif tool_name == "matching":
        data["matching_score"] = normalized_output.get("matching_score", {})
    elif tool_name == "fairness":
        data["fairness_audit"] = normalized_output.get("fairness_audit", {})
    elif tool_name == "explanation":
        data["explanation"] = normalized_output.get("explanation", {})
    elif tool_name == "escalation":
        data["escalation_decision"] = normalized_output.get("escalation_decision", {})
    return normalized_output


def _agentic_summary(data: Dict[str, Any]) -> str:
    decision = data.get("escalation_decision", {}).get("action", "ESCALATE")
    score = data.get("matching_score", {}).get("score", 0)
    fairness = data.get("fairness_audit", {}).get("is_fair", True)
    degraded_count = len(data.get("analysis_degraded", [])) if isinstance(data.get("analysis_degraded"), list) else 0
    return f"Decision {decision} (score {score}). Fairness ok={fairness}. Degraded stages={degraded_count}."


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
        ):
            continue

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
        normalized_output = _update_data(tool_name, output, data)
        _record_agent_result(
            state=state,
            agent_id=next_agent,
            profile=profile,
            tool_name=tool_name,
            output=normalized_output,
        )

        remaining.remove(next_agent)

    analysis_runtime = data.get("analysis_runtime", {}) if isinstance(data.get("analysis_runtime"), dict) else {}
    degraded_entries = data.get("analysis_degraded", []) if isinstance(data.get("analysis_degraded"), list) else []
    degraded_agents = [str(item.get("agent") or "").strip() for item in degraded_entries if isinstance(item, dict)]

    decision = data.get("escalation_decision", {})
    if degraded_agents:
        decision = {
            "action": "ESCALATE",
            "confidence": max(0.5, float(decision.get("confidence", 0.5) or 0.5)),
            "reason": (
                "Model degradation detected in stage(s): "
                + ", ".join(sorted(set(agent for agent in degraded_agents if agent)))
            ),
            "reason_code": "MODEL_STAGE_DEGRADED",
            "decision_path": list(decision.get("decision_path", [])) + ["model_degraded_escalate"],
        }
        data["escalation_decision"] = decision
        fairness_audit = data.get("fairness_audit")
        if isinstance(fairness_audit, dict):
            fairness_audit["needs_review"] = True
            fairness_audit["recommendation"] = "ESCALATE"
            data["fairness_audit"] = fairness_audit

    matching_score = data.get("matching_score", {}).get("score", 0)
    explanation = data.get("explanation", {}).get("summary", "")

    trace = {
        "job_requirement_interpretation": {
            "structured_job_requirements": data.get("structured_job_requirements", {}),
            "analysis_runtime": analysis_runtime.get("job_requirement"),
        },
        "localization": {
            "localization_result": data.get("localization_result", {}),
            "analysis_runtime": analysis_runtime.get("localization"),
        },
        "resume_analysis": {
            "candidate_profile": data.get("candidate_profile", {}),
            "analysis_runtime": analysis_runtime.get("resume_analysis"),
        },
        "skill_normalization": {
            "skill_normalization": data.get("skill_normalization", {}),
            "analysis_runtime": analysis_runtime.get("skill_normalization"),
        },
        "candidate_matching": {
            "matching_score": data.get("matching_score", {}),
            "analysis_runtime": analysis_runtime.get("matching"),
        },
        "fairness_review": {
            "fairness_audit": data.get("fairness_audit", {}),
            "analysis_runtime": analysis_runtime.get("fairness"),
        },
        "explanation": {
            "explanation": data.get("explanation", {}),
            "analysis_runtime": analysis_runtime.get("explanation"),
        },
        "escalation_decision": {
            "escalation_decision": decision,
            "analysis_runtime": analysis_runtime.get("escalation"),
        },
        "agentic_trace": state["trace"],
        "agentic_summary": _agentic_summary(data),
        "analysis_runtime": analysis_runtime,
        "analysis_engine": "gpt-5.2",
        "analysis_runtime_version": "1",
        "analysis_degraded": degraded_entries,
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
