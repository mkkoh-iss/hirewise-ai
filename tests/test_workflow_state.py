import pytest

from services.orchestrator.workflow_state import (
    WORKFLOW_STATE_BLOCKED,
    WORKFLOW_STATE_COMPLETED,
    WORKFLOW_STATE_ESCALATED,
    WORKFLOW_STATE_FAILED,
    WORKFLOW_STATE_IN_PROGRESS,
    WORKFLOW_STATE_PENDING,
    WORKFLOW_STATE_RETRYING,
    WorkflowStateTransitionError,
    assert_workflow_transition,
    map_screening_workflow_state,
)


def test_map_screening_workflow_state_prefers_escalation_contract():
    assert map_screening_workflow_state("SUCCEEDED") == WORKFLOW_STATE_COMPLETED
    assert (
        map_screening_workflow_state(
            "SUCCEEDED",
            screening_result={"action": "ESCALATE", "should_escalate": True},
        )
        == WORKFLOW_STATE_ESCALATED
    )
    assert map_screening_workflow_state("FAILED") == WORKFLOW_STATE_FAILED
    assert (
        map_screening_workflow_state(
            "SUCCEEDED",
            screening_result={"action": "ESCALATE", "should_escalate": True},
            review_status="RESOLVED",
            stored_state=WORKFLOW_STATE_ESCALATED,
        )
        == WORKFLOW_STATE_COMPLETED
    )


def test_assert_workflow_transition_allows_supported_lifecycle_and_rejects_invalid_transition():
    assert (
        assert_workflow_transition(WORKFLOW_STATE_PENDING, WORKFLOW_STATE_IN_PROGRESS)
        == WORKFLOW_STATE_IN_PROGRESS
    )
    assert (
        assert_workflow_transition(WORKFLOW_STATE_COMPLETED, WORKFLOW_STATE_ESCALATED)
        == WORKFLOW_STATE_ESCALATED
    )

    with pytest.raises(WorkflowStateTransitionError):
        assert_workflow_transition(WORKFLOW_STATE_COMPLETED, WORKFLOW_STATE_IN_PROGRESS)


@pytest.mark.parametrize(
    ("current_state", "next_state"),
    [
        (WORKFLOW_STATE_PENDING, WORKFLOW_STATE_FAILED),
        (WORKFLOW_STATE_IN_PROGRESS, WORKFLOW_STATE_RETRYING),
        (WORKFLOW_STATE_RETRYING, WORKFLOW_STATE_IN_PROGRESS),
        (WORKFLOW_STATE_IN_PROGRESS, WORKFLOW_STATE_BLOCKED),
        (WORKFLOW_STATE_BLOCKED, WORKFLOW_STATE_ESCALATED),
        (WORKFLOW_STATE_ESCALATED, WORKFLOW_STATE_COMPLETED),
    ],
)
def test_assert_workflow_transition_covers_operational_governance_paths(
    current_state: str,
    next_state: str,
):
    assert assert_workflow_transition(current_state, next_state) == next_state


@pytest.mark.parametrize(
    ("current_state", "next_state"),
    [
        (WORKFLOW_STATE_COMPLETED, WORKFLOW_STATE_IN_PROGRESS),
        (WORKFLOW_STATE_COMPLETED, WORKFLOW_STATE_RETRYING),
        (WORKFLOW_STATE_ESCALATED, WORKFLOW_STATE_IN_PROGRESS),
    ],
)
def test_assert_workflow_transition_rejects_terminal_regressions(
    current_state: str,
    next_state: str,
):
    with pytest.raises(WorkflowStateTransitionError):
        assert_workflow_transition(current_state, next_state)
