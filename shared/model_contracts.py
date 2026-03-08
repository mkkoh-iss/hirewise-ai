"""Shared JSON-schema fragments for compact model-facing role-agent contracts."""
from __future__ import annotations

from typing import Any, Iterable

DECISION_ENUM = ("ACCEPT", "REJECT", "ESCALATE")
FAIRNESS_RISK_ENUM = ("LOW", "MEDIUM", "HIGH", "CRITICAL")


def bounded_string(
    *,
    max_length: int,
    min_length: int | None = None,
    enum: Iterable[str] | None = None,
) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "string", "maxLength": max_length}
    if min_length is not None:
        schema["minLength"] = min_length
    if enum is not None:
        schema["enum"] = list(enum)
    return schema


def bounded_number(
    *,
    minimum: float | int | None = None,
    maximum: float | int | None = None,
    integer: bool = False,
) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "integer" if integer else "number"}
    if minimum is not None:
        schema["minimum"] = minimum
    if maximum is not None:
        schema["maximum"] = maximum
    return schema


def bounded_string_array(*, max_items: int, item_max_length: int) -> dict[str, Any]:
    return {
        "type": "array",
        "items": bounded_string(max_length=item_max_length),
        "maxItems": max_items,
    }


def compact_review_schema() -> dict[str, Any]:
    properties = {
        "domain_lens": bounded_string(max_length=160),
        "summary": bounded_string(max_length=240, min_length=1),
        "detailed_remarks": bounded_string(max_length=900),
        "strengths": bounded_string_array(max_items=3, item_max_length=160),
        "weaknesses": bounded_string_array(max_items=3, item_max_length=160),
        "risks": bounded_string_array(max_items=3, item_max_length=160),
        "tradeoffs": bounded_string_array(max_items=3, item_max_length=160),
        "ambiguities": bounded_string_array(max_items=3, item_max_length=160),
        "evidence_refs": bounded_string_array(max_items=4, item_max_length=120),
        "confidence": bounded_number(minimum=0.0, maximum=1.0),
        "recommendation": bounded_string(max_length=20, enum=DECISION_ENUM),
        "rationale": bounded_string(max_length=600),
        "unresolved_concerns": bounded_string_array(max_items=3, item_max_length=160),
    }
    return {
        "type": "object",
        "properties": properties,
        "required": sorted(properties.keys()),
        "additionalProperties": False,
    }

