#!/usr/bin/env python3
"""Collect repeatable output-budget metrics for the six structured role agents."""
from __future__ import annotations

import asyncio
import copy
import json
import sys
from pathlib import Path
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any, Awaitable, Callable
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import services.escalation.agent as escalation_agent_module
import services.explanation.agent as explanation_agent_module
import services.fairness.agent as fairness_agent_module
import services.job_requirement.agent as job_requirement_agent_module
import services.matching.nodes as matching_nodes
import services.resume_analysis.agent as resume_analysis_agent_module
from services.escalation.agent import EscalationAgent
from services.explanation.agent import ExplanationAgent
from services.fairness.agent import FairnessAgent
from services.job_requirement.agent import JobRequirementAgent
from services.resume_analysis.agent import ResumeAnalysisAgent
from shared.schemas import JobDescription, Resume

_PINNED_MODEL = "gpt-5.4-2026-03-05"
_LONG_TEXT = " ".join(
    [
        "Python",
        "FastAPI",
        "SQL",
        "Postgres",
        "Docker",
        "Kubernetes",
        "distributed",
        "systems",
        "observability",
        "mentoring",
        "delivery",
        "analytics",
        "compliance",
        "security",
        "stakeholders",
    ]
) + " "


class _CapturedResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.status = "completed"
        self.output_text = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


@dataclass(frozen=True)
class StageCapture:
    name: str
    module: Any
    invoke: Callable[[], Awaitable[dict[str, Any]]]
    fake_payload: dict[str, Any]


def _inflate_text(target_chars: int) -> str:
    repeats = max(1, target_chars // len(_LONG_TEXT) + 2)
    return (_LONG_TEXT * repeats)[:target_chars]


def _review_stub(label: str) -> dict[str, Any]:
    return {
        "summary": f"{label} summary.",
        "detailed_remarks": f"{label} detailed remarks.",
        "domain_lens": f"{label} lens.",
        "strengths": [f"{label} strength a", f"{label} strength b"],
        "weaknesses": [f"{label} weakness"],
        "risks": [f"{label} risk"],
        "tradeoffs": [f"{label} tradeoff"],
        "ambiguities": [f"{label} ambiguity"],
        "evidence_refs": [f"{label}_evidence_1", f"{label}_evidence_2"],
        "confidence": 0.78,
        "recommendation": "ESCALATE",
        "rationale": f"{label} rationale.",
        "unresolved_concerns": [f"{label} concern"],
    }


async def _invoke_job_requirement() -> dict[str, Any]:
    return await JobRequirementAgent().execute(
        {
            "job_description": JobDescription(
                title="Senior Platform Backend Engineer",
                description=_inflate_text(19000),
            )
        }
    )


async def _invoke_resume_analysis() -> dict[str, Any]:
    return await ResumeAnalysisAgent().execute(
        {
            "resume": Resume(
                candidate_id="cand-budget-audit",
                content=_inflate_text(48000),
                skills=[f"skill_{index}" for index in range(120)],
                experience_years=12.0,
            )
        }
    )


async def _invoke_matching() -> dict[str, Any]:
    return await matching_nodes.matching_node(
        {
            "candidate_profile": {
                "candidate_id": "cand-budget-audit",
                "candidate_name": "Candidate Budget Audit",
                "skills": [f"candidate_skill_{index}" for index in range(90)],
                "experience_summary": _inflate_text(5000),
                "experience_years": 11.0,
                "education_level": "bachelor",
                "school": _inflate_text(250),
                "proficiency_levels": {f"candidate_skill_{index}": "advanced" for index in range(45)},
            },
            "structured_job_requirements": {
                "mandatory_skills": [f"required_skill_{index}" for index in range(24)],
                "preferred_skills": [f"preferred_skill_{index}" for index in range(20)],
                "nice_to_have": [f"nice_skill_{index}" for index in range(12)],
                "experience_level": "senior",
                "position": "Senior Platform Backend Engineer",
                "summary": _inflate_text(2500),
                "seniority": "senior",
            },
            "job_requirement_remarks": _inflate_text(1600),
            "resume_analysis_remarks": _inflate_text(1600),
            "messages": [],
        }
    )


async def _invoke_fairness() -> dict[str, Any]:
    return await FairnessAgent().execute(
        {
            "matching_score": {
                "score": 82.0,
                "confidence": 0.81,
                "reasoning": _inflate_text(5000),
                "evidence": [f"evidence_{index}: {_inflate_text(180)}" for index in range(24)],
                "matched_skills": {f"skill_{index}": "primary" for index in range(40)},
                "missing_skills": {
                    "mandatory": [f"required_gap_{index}" for index in range(18)],
                    "preferred": [f"preferred_gap_{index}" for index in range(18)],
                },
            },
            "candidate_profile": {
                "candidate_id": "cand-budget-audit",
                "candidate_name": "Candidate Budget Audit",
                "skills": [f"candidate_skill_{index}" for index in range(60)],
                "experience_summary": _inflate_text(4500),
                "experience_years": 11.0,
                "education_level": "bachelor",
                "school": _inflate_text(300),
            },
            "matching_remarks": _inflate_text(4000),
            "job_requirement_remarks": _inflate_text(4000),
            "resume_analysis_remarks": _inflate_text(4000),
        }
    )


async def _invoke_explanation() -> dict[str, Any]:
    return await ExplanationAgent().execute(
        {
            "matching_score": {
                "score": 82.0,
                "confidence": 0.81,
                "reasoning": _inflate_text(5000),
                "evidence": [f"evidence_{index}: {_inflate_text(180)}" for index in range(24)],
                "matched_skills": {f"skill_{index}": "primary" for index in range(80)},
                "missing_skills": {
                    "mandatory": [f"required_gap_{index}" for index in range(16)],
                    "preferred": [f"preferred_gap_{index}" for index in range(16)],
                },
            },
            "fairness_audit": {
                "recommendation": "ESCALATE",
                "fairness_risk": "MEDIUM",
                "needs_review": True,
                "bias_detected": False,
                "flags": [f"flag_{index}: {_inflate_text(140)}" for index in range(16)],
            },
            "candidate_profile": {
                "skills": [f"candidate_skill_{index}" for index in range(50)],
                "experience_years": 11.0,
                "experience_summary": _inflate_text(5000),
                "education_level": "bachelor",
                "school": _inflate_text(300),
            },
            "fairness_remarks": _inflate_text(1200),
            "job_requirement_remarks": _inflate_text(1200),
            "resume_analysis_remarks": _inflate_text(1200),
            "matching_remarks": _inflate_text(1200),
        }
    )


async def _invoke_escalation() -> dict[str, Any]:
    return await EscalationAgent().execute(
        {
            "adjusted_score": 82.0,
            "matching_score": {
                "score": 82.0,
                "confidence": 0.81,
                "evidence_confidence": 0.79,
                "reasoning": _inflate_text(4500),
                "matched_skills": {f"skill_{index}": "primary" for index in range(60)},
                "missing_skills": {
                    "mandatory": [f"required_gap_{index}" for index in range(16)],
                    "preferred": [f"preferred_gap_{index}" for index in range(16)],
                },
                "evidence": [f"evidence_{index}: {_inflate_text(180)}" for index in range(20)],
                "role_family": "engineering",
            },
            "fairness_audit": {
                "recommendation": "ESCALATE",
                "fairness_risk": "MEDIUM",
                "needs_review": True,
                "bias_detected": False,
                "flags": [f"flag_{index}: {_inflate_text(120)}" for index in range(12)],
            },
            "explanation": {
                "summary": _inflate_text(600),
                "detailed_explanation": _inflate_text(2600),
                "key_points": [f"key_point_{index}: {_inflate_text(140)}" for index in range(10)],
                "evidence_citations": [f"citation_{index}: {_inflate_text(120)}" for index in range(12)],
            },
            "sse_deliberation": {
                "council_recommendation": "ESCALATE",
                "council_confidence": 0.79,
                "council_summary": _inflate_text(1500),
                "claims": [f"claim_{index}: {_inflate_text(160)}" for index in range(12)],
            },
        }
    )


STAGES: tuple[StageCapture, ...] = (
    StageCapture(
        name="job_requirement",
        module=job_requirement_agent_module,
        invoke=_invoke_job_requirement,
        fake_payload={
            "mandatory_skills": ["python", "fastapi", "sql"],
            "preferred_skills": ["docker", "kubernetes"],
            "nice_to_have": ["mentoring"],
            "experience_level": "senior",
            "position": "Senior Platform Backend Engineer",
            "summary": "Needs strong backend delivery and platform reliability experience.",
            "seniority": "senior",
            "review": _review_stub("job_requirement"),
            "ambiguous_terms": ["fast-paced", "ownership mindset"],
            "cultural_fit_scores": {"teamwork": 0.7, "ownership": 0.8, "communication": 0.75},
            "prompt_version": "v1",
        },
    ),
    StageCapture(
        name="resume_analysis",
        module=resume_analysis_agent_module,
        invoke=_invoke_resume_analysis,
        fake_payload={
            "candidate_name": "",
            "skills": ["python", "fastapi", "sql", "docker"],
            "experience_summary": "Built regulated backend systems with Python and SQL.",
            "experience_years": 11.0,
            "education_level": "bachelor",
            "school": "State University",
            "proficiency_signals": [
                {"skill": "python", "level": "advanced"},
                {"skill": "fastapi", "level": "advanced"},
            ],
            "review": _review_stub("resume_analysis"),
        },
    ),
    StageCapture(
        name="matching",
        module=matching_nodes,
        invoke=_invoke_matching,
        fake_payload={
            "score": 83.0,
            "confidence": 0.79,
            "reasoning": "Candidate covers core backend requirements with moderate transferable gaps.",
            "evidence": ["Strong Python delivery", "Distributed systems evidence"],
            "missing_mandatory": ["kubernetes"],
            "missing_preferred": ["analytics"],
            "matched_primary": ["python", "fastapi", "sql"],
            "matched_additional": ["docker"],
            "review": _review_stub("matching"),
        },
    ),
    StageCapture(
        name="fairness",
        module=fairness_agent_module,
        invoke=_invoke_fairness,
        fake_payload={
            "is_fair": True,
            "flags": ["needs_human_review"],
            "bias_detected": False,
            "recommendation": "ESCALATE",
            "fairness_risk": "MEDIUM",
            "fairness_penalty_points": 6,
            "needs_review": True,
            "review": _review_stub("fairness"),
        },
    ),
    StageCapture(
        name="explanation",
        module=explanation_agent_module,
        invoke=_invoke_explanation,
        fake_payload={
            "summary": "Candidate shows strong backend fit but still needs manual review.",
            "detailed_explanation": "Matching evidence is strong, but unresolved fairness and policy considerations prevent an automatic disposition.",
            "key_points": ["Strong backend evidence", "Fairness review still open", "Manual review recommended"],
            "evidence_citations": ["matching_review", "fairness_review"],
            "review": _review_stub("explanation"),
        },
    ),
    StageCapture(
        name="escalation",
        module=escalation_agent_module,
        invoke=_invoke_escalation,
        fake_payload={
            "action": "ESCALATE",
            "confidence": 0.79,
            "reason": "Fairness review and policy guardrails require manual review.",
            "reason_code": "FAIRNESS_REVIEW_REQUIRED",
            "decision_path": ["gpt_arbitration", "fairness_escalate", "manual_review"],
            "review": _review_stub("escalation"),
        },
    ),
)


def _json_chars(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=True, separators=(",", ":")))


def _schema_stats(schema: dict[str, Any]) -> dict[str, int]:
    stats = {
        "property_count": 0,
        "required_count": 0,
        "object_count": 0,
        "array_count": 0,
        "string_count": 0,
        "unconstrained_string_count": 0,
        "unconstrained_array_count": 0,
    }

    def _walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        node_type = node.get("type")
        if node_type == "object":
            stats["object_count"] += 1
            required = node.get("required")
            if isinstance(required, list):
                stats["required_count"] += len(required)
            properties = node.get("properties")
            if isinstance(properties, dict):
                for child in properties.values():
                    stats["property_count"] += 1
                    _walk(child)
            return
        if node_type == "array":
            stats["array_count"] += 1
            if "maxItems" not in node:
                stats["unconstrained_array_count"] += 1
            _walk(node.get("items"))
            return
        if node_type == "string":
            stats["string_count"] += 1
            if "maxLength" not in node:
                stats["unconstrained_string_count"] += 1

    _walk(schema)
    return stats


def _capture_limit_hit(user_text: str) -> bool:
    return len(user_text) in {8000, 12000, 14000, 12014}


async def collect_budget_metrics() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for stage in STAGES:
        captured: dict[str, Any] = {}

        async def _fake_create_model_response(**kwargs: Any) -> Any:
            captured.update(kwargs)
            return _CapturedResponse(copy.deepcopy(stage.fake_payload))

        with ExitStack() as stack:
            stack.enter_context(patch.object(stage.module, "require_openai_client", lambda: object()))
            stack.enter_context(patch.object(stage.module, "get_openai_settings", lambda: {"model": _PINNED_MODEL}))
            stack.enter_context(patch.object(stage.module, "create_model_response", _fake_create_model_response))
            await stage.invoke()

        schema = captured["schema"]
        review_schema = schema.get("properties", {}).get("review", {}) if isinstance(schema, dict) else {}
        schema_stats = _schema_stats(schema)
        review_stats = _schema_stats(review_schema) if isinstance(review_schema, dict) else {}
        system_prompt = str(captured.get("system_prompt") or "")
        user_text = str(captured.get("user_text") or "")
        schema_chars = _json_chars(schema)
        review_schema_chars = _json_chars(review_schema) if review_schema else 0
        results.append(
            {
                "agent": stage.name,
                "system_prompt_chars": len(system_prompt),
                "user_text_chars": len(user_text),
                "user_text_cap_hit": _capture_limit_hit(user_text),
                "schema_chars": schema_chars,
                "review_schema_chars": review_schema_chars,
                "review_schema_share": round((review_schema_chars / schema_chars), 3) if schema_chars else 0.0,
                "request_chars": len(system_prompt) + len(user_text) + schema_chars,
                "schema_required_fields": schema_stats["required_count"],
                "schema_property_count": schema_stats["property_count"],
                "unconstrained_string_fields": schema_stats["unconstrained_string_count"],
                "unconstrained_array_fields": schema_stats["unconstrained_array_count"],
                "review_required_fields": review_stats.get("required_count", 0),
                "review_property_count": review_stats.get("property_count", 0),
                "review_unconstrained_strings": review_stats.get("unconstrained_string_count", 0),
                "review_unconstrained_arrays": review_stats.get("unconstrained_array_count", 0),
                "max_output_tokens": captured["max_output_tokens"],
                "reasoning_effort": captured["reasoning_effort"],
                "temperature": captured["temperature"],
                "schema_name": captured.get("schema_name"),
            }
        )
    return results


def main() -> None:
    metrics = asyncio.run(collect_budget_metrics())
    print(json.dumps({"agents": metrics}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
