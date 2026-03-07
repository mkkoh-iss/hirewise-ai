"""Agentic orchestration helpers inspired by SAMPLE_PROJECT."""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, TypedDict

from pydantic import ValidationError

from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    safe_json_loads,
)
from shared.schemas import EscalationDecision, Resume, ScreeningResult
from services.orchestrator.client import (
    ESCALATION_URL,
    EXPLANATION_URL,
    FAIRNESS_URL,
    JOB_REQUIREMENT_URL,
    MATCHING_URL,
    RESUME_ANALYSIS_URL,
    SSE_EVALUATE_V2_URL,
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


EXECUTION_AGENT_ORDER = [
    "job_requirement",
    "resume_analysis",
    "matching",
    "fairness",
    "explanation",
]
PIPELINE_AGENT_ORDER = EXECUTION_AGENT_ORDER + ["deliberation", "escalation"]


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
    "deliberation": {
        "name": "Deliberative Council",
        "role": "Runs multi-round SSE deliberation across stage reviews",
        "tools": ["sse_deliberation"],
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
    "sse_deliberation": SSE_EVALUATE_V2_URL,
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
    if tool_name == "sse_deliberation":
        deliberation = output.get("sse_deliberation", {})
        recommendation = deliberation.get("council_recommendation")
        confidence = deliberation.get("council_confidence")
        if isinstance(confidence, (int, float)):
            return f"recommendation={recommendation or 'ESCALATE'} confidence={float(confidence):.2f}{runtime_suffix}"
        return f"recommendation={recommendation or 'ESCALATE'}{runtime_suffix}"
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


async def _run_initial_agents_in_parallel(
    *,
    remaining: List[str],
    state: AgenticState,
    data: Dict[str, Any],
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    post_json: PostJson,
    stage_callback: Optional[StageCallback],
) -> bool:
    """Run job_requirement and resume_analysis in parallel as the first pipeline step."""
    if not ({"job_requirement", "resume_analysis"} <= set(remaining)):
        return False
    if remaining[0] not in ("job_requirement", "resume_analysis"):
        return False

    post_tasks: Dict[str, asyncio.Task[Dict[str, Any]]] = {}
    for agent_id in ("job_requirement", "resume_analysis"):
        profile = AGENT_PROFILES.get(agent_id)
        if not profile:
            return False
        tool_name = profile["tools"][0]
        if stage_callback:
            stage_callback(agent_id)
        payload = _build_tool_payload(tool_name, job, candidate, data)
        post_tasks[agent_id] = asyncio.create_task(post_json(TOOL_ENDPOINTS[tool_name], payload))

    outputs = await asyncio.gather(
        post_tasks["job_requirement"],
        post_tasks["resume_analysis"],
    )
    output_by_agent = {
        "job_requirement": outputs[0],
        "resume_analysis": outputs[1],
    }

    for agent_id in ("job_requirement", "resume_analysis"):
        output = output_by_agent[agent_id]
        tool_name = AGENT_PROFILES[agent_id]["tools"][0]
        normalized_output = _update_data(tool_name, output, data)
        _record_agent_result(
            state=state,
            agent_id=agent_id,
            profile=AGENT_PROFILES[agent_id],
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
        return {
            "candidate_profile": data.get("candidate_profile", {}),
            "structured_job_requirements": data.get("structured_job_requirements", {}),
            "job_requirement_review": data.get("job_requirement_review", {}),
            "resume_analysis_review": data.get("resume_analysis_review", {}),
        }
    if tool_name == "fairness":
        return {
            "matching_score": data.get("matching_score", {}),
            "candidate_profile": data.get("candidate_profile", {}),
            "matching_review": data.get("matching_review", {}),
            "job_requirement_review": data.get("job_requirement_review", {}),
            "resume_analysis_review": data.get("resume_analysis_review", {}),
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
    if tool_name == "sse_deliberation":
        return {
            "job_package": {
                "job_id": int(job.get("id") or 0),
                "job_family": str(job.get("title") or "generalist"),
                "stage": "APPLICATION",
                "requirements": dict(data.get("structured_job_requirements", {})),
                "role_success_profile": {
                    "mandatory_skills": list(job.get("mandatory_skills", [])),
                    "preferred_skills": list(job.get("preferred_skills", [])),
                },
                "created_at": created_at,
            },
            "candidate_package": {
                "candidate_id": str(candidate.get("candidate_id") or ""),
                "resume_artifacts": [
                    {
                        "source_type": str(candidate.get("source_type") or "resume"),
                        "text": str(candidate.get("extracted_text") or ""),
                    }
                ],
                "portfolio_links": [],
                "application_metadata": {},
                "stage_inputs": {},
            },
            "deliberation_inputs": {
                "stage_reviews": {
                    "job_requirement_review": {
                        "structured_job_requirements": data.get("structured_job_requirements", {}),
                        "review": data.get("job_requirement_review", {}),
                    },
                    "resume_analysis_review": {
                        "candidate_profile": data.get("candidate_profile", {}),
                        "review": data.get("resume_analysis_review", {}),
                    },
                    "matching_review": {
                        "matching_score": data.get("matching_score", {}),
                        "review": data.get("matching_review", {}),
                    },
                    "fairness_review": {
                        "fairness_audit": data.get("fairness_audit", {}),
                        "review": data.get("fairness_review", {}),
                    },
                    "explanation_review": {
                        "explanation": data.get("explanation", {}),
                        "review": data.get("explanation_review", {}),
                    },
                },
                "matching_score": dict(data.get("matching_score", {})),
                "fairness_audit": dict(data.get("fairness_audit", {})),
                "explanation": dict(data.get("explanation", {})),
            },
        }
    if tool_name == "escalation":
        return {
            "adjusted_score": data.get("fairness_audit", {}).get(
                "adjusted_score",
                data.get("matching_score", {}).get("score", 0),
            ),
            "matching_score": data.get("matching_score", {}),
            "fairness_audit": data.get("fairness_audit", {}),
            "explanation": data.get("explanation", {}),
            "explanation_review": data.get("explanation_review", {}),
            "sse_deliberation": data.get("sse_deliberation", {}),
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


def _normalize_sse_deliberation_payload(output: Dict[str, Any]) -> Dict[str, Any]:
    package = output.get("package")
    if not isinstance(package, dict):
        raise DownstreamContractError("sse_deliberation output missing package")

    council_recommendation = str(
        package.get("council_recommendation") or package.get("final_action") or package.get("decision") or "ESCALATE"
    ).strip().upper()
    if council_recommendation not in _DECISION_ACTIONS:
        council_recommendation = "ESCALATE"

    confidence_raw = package.get("council_confidence", 0.0)
    if isinstance(confidence_raw, (int, float)):
        council_confidence = float(confidence_raw)
    else:
        council_confidence = 0.0

    return {
        "sse_deliberation": {
            "council_recommendation": council_recommendation,
            "council_confidence": council_confidence,
            "deliberation_v2": _as_mapping(package.get("deliberation_v2")),
            "deliberation_v3": _as_mapping(package.get("deliberation_v3")),
            "verifier_refs": _as_string_list(package.get("verifier_refs")),
            "package_id": str(package.get("package_id") or "").strip(),
        }
    }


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

    if tool_name == "sse_deliberation":
        return _normalize_sse_deliberation_payload(output)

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
    elif tool_name == "sse_deliberation":
        data["sse_deliberation"] = normalized_output.get("sse_deliberation", {})
    elif tool_name == "escalation":
        data["escalation_decision"] = normalized_output.get("escalation_decision", {})
        data["escalation_review"] = normalized_output.get("review", {})

    # Capture verbose log entry for verifier audit trail
    verbose_entry = {
        "agent": tool_name,
        "output_keys": list(normalized_output.keys()),
        "analysis_runtime": runtime if isinstance(runtime, dict) else {},
    }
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
    elif tool_name == "sse_deliberation":
        verbose_entry["remarks"] = str(normalized_output.get("sse_deliberation", {}).get("council_recommendation", ""))
    elif tool_name == "escalation":
        verbose_entry["remarks"] = str(normalized_output.get("review", {}).get("detailed_remarks", ""))
    verbose_log = data.setdefault("agent_verbose_log", [])
    verbose_log.append(verbose_entry)

    return normalized_output


def _agentic_summary(data: Dict[str, Any]) -> str:
    decision = data.get("escalation_decision", {}).get("action", "ESCALATE")
    fairness = data.get("fairness_audit", {}).get("is_fair", True)
    degraded_count = len(data.get("analysis_degraded", [])) if isinstance(data.get("analysis_degraded"), list) else 0
    return f"Decision {decision}. Fairness ok={fairness}. Degraded stages={degraded_count}."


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
                data.get("sse_deliberation", {}).get("council_recommendation")
                or data.get("fairness_audit", {}).get("recommendation")
                or "ESCALATE"
            )
        )
    confidence = data.get("escalation_decision", {}).get("confidence")
    if not isinstance(confidence, (int, float)):
        confidence = data.get("matching_score", {}).get("confidence")

    trace = {
        "job_requirement_review": {
            "structured_job_requirements": data.get("structured_job_requirements", {}),
            "review": data.get("job_requirement_review", {}),
            "analysis_runtime": analysis_runtime.get("job_requirement"),
        },
        "resume_analysis_review": {
            "candidate_profile": data.get("candidate_profile", {}),
            "review": data.get("resume_analysis_review", {}),
            "analysis_runtime": analysis_runtime.get("resume_analysis"),
        },
        "matching_review": {
            "matching_score": data.get("matching_score", {}),
            "review": data.get("matching_review", {}),
            "analysis_runtime": analysis_runtime.get("matching"),
        },
        "fairness_review": {
            "fairness_audit": data.get("fairness_audit", {}),
            "review": data.get("fairness_review", {}),
            "analysis_runtime": analysis_runtime.get("fairness"),
        },
        "explanation_review": {
            "explanation": data.get("explanation", {}),
            "review": data.get("explanation_review", {}),
            "analysis_runtime": analysis_runtime.get("explanation"),
        },
        "sse_deliberation": data.get("sse_deliberation", {}),
        "escalation_decision": {
            "escalation_decision": data.get("escalation_decision", {}),
            "review": data.get("escalation_review", {}),
            "analysis_runtime": analysis_runtime.get("escalation"),
        },
        "agent_verbose_log": data.get("agent_verbose_log", []),
        "agentic_trace": state["trace"],
        "agentic_summary": _agentic_summary(data),
        "analysis_runtime": analysis_runtime,
        "analysis_engine": "gpt-5.4",
        "analysis_runtime_version": "2",
        "analysis_degraded": degraded_entries,
        "adjusted_score": adjusted_score,
        "trace_id": trace_id,
    }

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
