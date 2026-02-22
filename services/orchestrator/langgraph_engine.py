"""LangGraph orchestration engine with durable checkpointing."""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Awaitable, Callable, Dict, Literal, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from shared.schemas import ScreeningResult
from services.orchestrator import agentic
from services.orchestrator.checkpoints import (
    checkpoint_namespace_for_mode,
    get_langgraph_durability_mode,
    open_checkpoint_saver,
    validate_checkpoint_runtime_config,
)
from services.orchestrator.observability import hash_identifier, maybe_trace_orchestration

PostJson = Callable[[str, Dict[str, Any]], Awaitable[Dict[str, Any]]]
StageCallback = Callable[[str], None]

logger = logging.getLogger(__name__)


class LangGraphState(TypedDict, total=False):
    job: Dict[str, Any]
    candidate: Dict[str, Any]
    job_id: str
    trace_id: str
    remaining_agents: list[str]
    next_agent: str
    data: Dict[str, Any]
    trace_entries: list[Dict[str, Any]]
    messages: list[Dict[str, str]]
    errors: list[str]
    flags: Dict[str, Any]


def _build_thread_id(*, trace_id: str, screening_id: int | None) -> str:
    if screening_id is not None:
        return f"screening:{int(screening_id)}"
    return f"sync:{trace_id}"


def _terminal_parallel_enabled(remaining: list[str]) -> bool:
    if set(remaining) != {"explanation", "escalation"}:
        return False
    if not agentic._env_flag("AGENTIC_ENABLE_TERMINAL_PARALLELISM", True):
        return False
    if os.getenv("AGENTIC_COORDINATOR_MODEL", "").strip():
        return False
    return True


def _route_key(state: LangGraphState) -> str:
    flags = state.get("flags", {})
    route = flags.get("route", "done") if isinstance(flags, dict) else "done"
    if route in {"agent", "terminal_parallel", "done"}:
        return str(route)
    return "done"


def _build_initial_state(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    job_id: str,
    trace_id: str,
) -> LangGraphState:
    return {
        "job": job,
        "candidate": candidate,
        "job_id": str(job_id),
        "trace_id": trace_id,
        "remaining_agents": agentic.build_agent_order(),
        "next_agent": "",
        "data": {},
        "trace_entries": [],
        "messages": [],
        "errors": [],
        "flags": {
            "route": "agent",
            "attempt": 1,
        },
    }


def _build_graph(
    *,
    post_json: PostJson,
    stage_callback: Optional[StageCallback],
    checkpointer: object,
):
    graph = StateGraph(LangGraphState)

    async def _router_node(state: LangGraphState) -> Dict[str, Any]:
        remaining = list(state.get("remaining_agents") or [])
        flags = dict(state.get("flags") or {})

        if not remaining:
            flags["route"] = "done"
            return {"flags": flags}

        if _terminal_parallel_enabled(remaining):
            flags["route"] = "terminal_parallel"
            return {"flags": flags}

        coordinator_state = {
            "messages": list(state.get("messages") or []),
            "trace": list(state.get("trace_entries") or []),
        }
        next_agent = await agentic._select_next_agent(coordinator_state, remaining)
        if not next_agent:
            flags["route"] = "done"
            return {"flags": flags}

        flags["route"] = "agent"
        return {
            "flags": flags,
            "next_agent": next_agent,
        }

    async def _execute_agent_node(state: LangGraphState) -> Dict[str, Any]:
        remaining = list(state.get("remaining_agents") or [])
        data = dict(state.get("data") or {})
        messages = list(state.get("messages") or [])
        trace_entries = list(state.get("trace_entries") or [])

        agent_id = str(state.get("next_agent") or "").strip()
        profile = agentic.AGENT_PROFILES.get(agent_id)
        if not profile:
            if agent_id in remaining:
                remaining.remove(agent_id)
            return {
                "remaining_agents": remaining,
                "next_agent": "",
            }

        tool_name = profile["tools"][0]
        if tool_name not in profile["tools"]:
            raise RuntimeError(f"Tool {tool_name} not allowed for {agent_id}")

        if stage_callback:
            stage_callback(agent_id)

        payload = agentic._build_tool_payload(
            tool_name,
            state.get("job") or {},
            state.get("candidate") or {},
            data,
        )
        output = await post_json(agentic.TOOL_ENDPOINTS[tool_name], payload)

        agentic._update_data(tool_name, output, data)

        record_state = {
            "messages": messages,
            "trace": trace_entries,
        }
        agentic._record_agent_result(
            state=record_state,
            agent_id=agent_id,
            profile=profile,
            tool_name=tool_name,
            output=output,
        )

        if agent_id in remaining:
            remaining.remove(agent_id)

        return {
            "data": data,
            "messages": record_state["messages"],
            "trace_entries": record_state["trace"],
            "remaining_agents": remaining,
            "next_agent": "",
        }

    async def _terminal_parallel_node(state: LangGraphState) -> Dict[str, Any]:
        remaining = list(state.get("remaining_agents") or [])
        data = dict(state.get("data") or {})
        messages = list(state.get("messages") or [])
        trace_entries = list(state.get("trace_entries") or [])

        record_state = {
            "messages": messages,
            "trace": trace_entries,
        }

        ran_parallel = await agentic._run_terminal_agents_in_parallel(
            remaining=remaining,
            state=record_state,
            data=data,
            job=state.get("job") or {},
            candidate=state.get("candidate") or {},
            post_json=post_json,
            stage_callback=stage_callback,
        )

        if not ran_parallel and remaining:
            # Defensive fallback for unexpected routing combinations.
            return {
                "data": data,
                "messages": record_state["messages"],
                "trace_entries": record_state["trace"],
                "remaining_agents": remaining,
                "next_agent": remaining[0],
                "flags": {**dict(state.get("flags") or {}), "route": "agent"},
            }

        return {
            "data": data,
            "messages": record_state["messages"],
            "trace_entries": record_state["trace"],
            "remaining_agents": remaining,
            "next_agent": "",
            "flags": {**dict(state.get("flags") or {}), "route": "agent"},
        }

    graph.add_node("router", _router_node)
    graph.add_node("execute_agent", _execute_agent_node)
    graph.add_node("terminal_parallel", _terminal_parallel_node)

    graph.add_edge(START, "router")
    graph.add_conditional_edges(
        "router",
        _route_key,
        {
            "agent": "execute_agent",
            "terminal_parallel": "terminal_parallel",
            "done": END,
        },
    )
    graph.add_edge("execute_agent", "router")
    graph.add_edge("terminal_parallel", "router")

    return graph.compile(checkpointer=checkpointer)


def validate_langgraph_runtime_config() -> None:
    validate_checkpoint_runtime_config()
    _ = get_langgraph_durability_mode()


async def run_langgraph_pipeline(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    trace_id: str,
    job_id: str,
    post_json: PostJson,
    stage_callback: Optional[StageCallback] = None,
    screening_id: int | None = None,
    mode: Literal["sync", "async"] = "sync",
) -> Dict[str, Any]:
    validate_langgraph_runtime_config()

    thread_id = _build_thread_id(trace_id=trace_id, screening_id=screening_id)
    checkpoint_namespace = checkpoint_namespace_for_mode(mode)
    durability_mode = get_langgraph_durability_mode()

    config = {
        "configurable": {
            "thread_id": thread_id,
        }
    }

    async with open_checkpoint_saver() as saver:
        compiled_graph = _build_graph(
            post_json=post_json,
            stage_callback=stage_callback,
            checkpointer=saver,
        )

        snapshot = await compiled_graph.aget_state(config)
        resumed_from_checkpoint = bool(snapshot.values or snapshot.next)
        attempt = 2 if resumed_from_checkpoint else 1
        graph_input = None
        if not resumed_from_checkpoint:
            graph_input = _build_initial_state(
                job=job,
                candidate=candidate,
                job_id=job_id,
                trace_id=trace_id,
            )

        started = time.perf_counter()
        trace_metadata = {
            "trace_id": trace_id,
            "screening_id": screening_id,
            "job_id": str(job_id),
            "candidate_id_hash": hash_identifier(str(candidate.get("candidate_id", ""))),
            "engine": "langgraph",
            "stage": "orchestration",
            "status": "started",
            "attempt": attempt,
        }
        with maybe_trace_orchestration(
            logger=logger,
            tags=["hirewise", "orchestration", "langgraph"],
            metadata=trace_metadata,
        ):
            final_state = await compiled_graph.ainvoke(
                graph_input,
                config=config,
                durability=durability_mode,
            )

    latency_ms = round((time.perf_counter() - started) * 1000.0, 3)

    if not isinstance(final_state, dict):
        raise RuntimeError("LangGraph orchestration returned an invalid state payload")

    data = dict(final_state.get("data") or {})
    trace_entries = list(final_state.get("trace_entries") or [])

    decision = data.get("escalation_decision", {})
    matching_score = data.get("matching_score", {}).get("score", 0)
    explanation = data.get("explanation", {}).get("summary", "")

    orchestration = {
        "engine": "langgraph",
        "thread_id": thread_id,
        "resumed_from_checkpoint": resumed_from_checkpoint,
        "checkpoint_namespace": checkpoint_namespace,
        "durability_mode": durability_mode,
    }

    trace = {
        "job_requirement_interpretation": {"structured_job_requirements": data.get("structured_job_requirements", {})},
        "localization": {"localization_result": data.get("localization_result", {})},
        "resume_analysis": {"candidate_profile": data.get("candidate_profile", {})},
        "skill_normalization": {"skill_normalization": data.get("skill_normalization", {})},
        "candidate_matching": {"matching_score": data.get("matching_score", {})},
        "fairness_review": {"fairness_audit": data.get("fairness_audit", {})},
        "explanation": {"explanation": data.get("explanation", {})},
        "escalation_decision": {"escalation_decision": decision},
        "agentic_trace": trace_entries,
        "agentic_summary": agentic._agentic_summary(data),
        "trace_id": trace_id,
        "orchestration": orchestration,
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

    logger.info(
        "LangGraph orchestration completed",
        extra={
            "trace_id": trace_id,
            "thread_id": thread_id,
            "resumed": resumed_from_checkpoint,
            "latency_ms": latency_ms,
        },
    )

    return {
        "screening_result": screening_result,
        "trace": trace,
        "orchestration": orchestration,
    }


# --- NEW: Direct Agent Integration (Assignment/Tutorial Step) ---
from services.resume_analysis.agent import ResumeAnalysisAgent

class AgentState(TypedDict, total=False):
    """The Clipboard for our direct LangGraph pipeline."""
    resume_content: str
    candidate_profile: Dict[str, Any]
    audit_trail: Dict[str, Any]

async def analyze_resume_node(state: AgentState) -> Dict[str, Any]:
    """Node that instantiates and runs the ResumeAnalysisAgent."""
    agent = ResumeAnalysisAgent()
    
    # The agent expects a dict with a "text" key containing the raw resume content
    result = await agent.execute({"text": state.get("resume_content", "")})
    
    return {
        "candidate_profile": result.get("candidate_profile", {}),
        "audit_trail": result.get("audit_trail", {})
    }

def build_direct_workflow():
    """Builds the direct LangGraph workflow starting with ResumeAnalysisAgent."""
    workflow = StateGraph(AgentState)
    
    # Add the node
    workflow.add_node("analyze_resume_node", analyze_resume_node)
    
    # Set the entry point
    workflow.add_edge(START, "analyze_resume_node")
    
    # Deterministic edge routing to the next agent (or END if not built yet)
    workflow.add_edge("analyze_resume_node", END)
    
    # Compile the graph
    return workflow.compile()

async def execute_workflow(resume_content: str) -> Dict[str, Any]:
    """Executes the direct workflow."""
    app = build_direct_workflow()
    initial_state = {"resume_content": resume_content}
    final_state = await app.ainvoke(initial_state)
    return final_state
