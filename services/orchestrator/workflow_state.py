"""Canonical workflow-state helpers for screening workflows."""
from __future__ import annotations

from typing import Any, Mapping

from shared.schemas import WorkflowState

WORKFLOW_STATE_PENDING = WorkflowState.PENDING.value
WORKFLOW_STATE_IN_PROGRESS = WorkflowState.IN_PROGRESS.value
WORKFLOW_STATE_COMPLETED = WorkflowState.COMPLETED.value
WORKFLOW_STATE_FAILED = WorkflowState.FAILED.value
WORKFLOW_STATE_RETRYING = WorkflowState.RETRYING.value
WORKFLOW_STATE_BLOCKED = WorkflowState.BLOCKED.value
WORKFLOW_STATE_ESCALATED = WorkflowState.ESCALATED.value
WORKFLOW_STATES = tuple(state.value for state in WorkflowState)
TERMINAL_WORKFLOW_STATES = {
    WORKFLOW_STATE_COMPLETED,
    WORKFLOW_STATE_FAILED,
    WORKFLOW_STATE_ESCALATED,
}
LEGACY_SCREENING_STATUS_TO_WORKFLOW_STATE = {
    "QUEUED": WORKFLOW_STATE_PENDING,
    "RUNNING": WORKFLOW_STATE_IN_PROGRESS,
    "SUCCEEDED": WORKFLOW_STATE_COMPLETED,
    "FAILED": WORKFLOW_STATE_FAILED,
}
ALLOWED_WORKFLOW_TRANSITIONS = {
    WORKFLOW_STATE_PENDING: {
        WORKFLOW_STATE_PENDING,
        WORKFLOW_STATE_IN_PROGRESS,
        WORKFLOW_STATE_COMPLETED,
        WORKFLOW_STATE_FAILED,
        WORKFLOW_STATE_RETRYING,
        WORKFLOW_STATE_BLOCKED,
        WORKFLOW_STATE_ESCALATED,
    },
    WORKFLOW_STATE_IN_PROGRESS: {
        WORKFLOW_STATE_IN_PROGRESS,
        WORKFLOW_STATE_COMPLETED,
        WORKFLOW_STATE_FAILED,
        WORKFLOW_STATE_RETRYING,
        WORKFLOW_STATE_BLOCKED,
        WORKFLOW_STATE_ESCALATED,
    },
    WORKFLOW_STATE_COMPLETED: {
        WORKFLOW_STATE_COMPLETED,
        WORKFLOW_STATE_ESCALATED,
    },
    WORKFLOW_STATE_FAILED: {
        WORKFLOW_STATE_FAILED,
        WORKFLOW_STATE_RETRYING,
        WORKFLOW_STATE_BLOCKED,
        WORKFLOW_STATE_ESCALATED,
    },
    WORKFLOW_STATE_RETRYING: {
        WORKFLOW_STATE_RETRYING,
        WORKFLOW_STATE_IN_PROGRESS,
        WORKFLOW_STATE_COMPLETED,
        WORKFLOW_STATE_FAILED,
        WORKFLOW_STATE_BLOCKED,
        WORKFLOW_STATE_ESCALATED,
    },
    WORKFLOW_STATE_BLOCKED: {
        WORKFLOW_STATE_BLOCKED,
        WORKFLOW_STATE_IN_PROGRESS,
        WORKFLOW_STATE_RETRYING,
        WORKFLOW_STATE_COMPLETED,
        WORKFLOW_STATE_FAILED,
        WORKFLOW_STATE_ESCALATED,
    },
    WORKFLOW_STATE_ESCALATED: {
        WORKFLOW_STATE_ESCALATED,
        WORKFLOW_STATE_COMPLETED,
        WORKFLOW_STATE_FAILED,
        WORKFLOW_STATE_RETRYING,
        WORKFLOW_STATE_BLOCKED,
    },
}


class WorkflowStateTransitionError(RuntimeError):
    """Raised when a workflow transition violates the canonical contract."""


def normalize_workflow_state(value: str | None, *, default: str = WORKFLOW_STATE_PENDING) -> str:
    normalized = str(value or default).strip().lower()
    if normalized not in WORKFLOW_STATES:
        allowed = ", ".join(WORKFLOW_STATES)
        raise ValueError(f"workflow state must be one of: {allowed}")
    return normalized


def workflow_requires_escalation(
    *,
    screening_result: Mapping[str, Any] | None = None,
    review_status: str | None = None,
) -> bool:
    normalized_review_status = str(review_status or "").strip().upper()
    if normalized_review_status == "OPEN":
        return True
    if normalized_review_status == "RESOLVED":
        return False
    if not isinstance(screening_result, Mapping):
        return False
    action = str(screening_result.get("action") or "").strip().upper()
    return action == "ESCALATE" or bool(screening_result.get("should_escalate", False))


def map_screening_workflow_state(
    legacy_status: str | None,
    *,
    screening_result: Mapping[str, Any] | None = None,
    review_status: str | None = None,
    stored_state: str | None = None,
) -> str:
    normalized_review_status = str(review_status or "").strip().upper()
    if normalized_review_status == "OPEN":
        return WORKFLOW_STATE_ESCALATED
    if stored_state:
        try:
            resolved_stored_state = normalize_workflow_state(stored_state)
            if not (
                normalized_review_status == "RESOLVED"
                and resolved_stored_state == WORKFLOW_STATE_ESCALATED
            ):
                return resolved_stored_state
        except ValueError:
            pass
    if workflow_requires_escalation(screening_result=screening_result, review_status=review_status):
        return WORKFLOW_STATE_ESCALATED
    normalized_status = str(legacy_status or "").strip().upper()
    return LEGACY_SCREENING_STATUS_TO_WORKFLOW_STATE.get(
        normalized_status,
        WORKFLOW_STATE_PENDING,
    )


def can_transition_workflow_state(current_state: str | None, next_state: str | None) -> bool:
    resolved_current = normalize_workflow_state(current_state)
    resolved_next = normalize_workflow_state(next_state)
    return resolved_next in ALLOWED_WORKFLOW_TRANSITIONS[resolved_current]


def assert_workflow_transition(current_state: str | None, next_state: str | None) -> str:
    resolved_current = normalize_workflow_state(current_state)
    resolved_next = normalize_workflow_state(next_state)
    if not can_transition_workflow_state(resolved_current, resolved_next):
        raise WorkflowStateTransitionError(
            f"invalid workflow transition: {resolved_current} -> {resolved_next}"
        )
    return resolved_next


def is_terminal_workflow_state(state: str | None) -> bool:
    return normalize_workflow_state(state) in TERMINAL_WORKFLOW_STATES
