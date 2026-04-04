"""Deprecated milestone parity shim. Use services.orchestrator.contracts instead."""
from __future__ import annotations

from services.orchestrator.contracts import (
    ADMIN_OPERATIONS_CONTRACT_CHECKLIST as MILESTONE_3_PARITY_CHECKLIST,
    CANDIDATE_WORKFLOWS_CONTRACT_CHECKLIST as MILESTONE_2_PARITY_CHECKLIST,
    DECISION_INTELLIGENCE_CONTRACT_CHECKLIST as MILESTONE_4_PARITY_CHECKLIST,
    FOUNDATION_CONTRACT_CHECKLIST as MILESTONE_1_PARITY_CHECKLIST,
    collect_route_inventory,
    evaluate_admin_operations_contract,
    evaluate_candidate_workflows_contract,
    evaluate_decision_intelligence_contract,
    evaluate_foundation_contract,
)


def evaluate_milestone_1_parity(app):
    return evaluate_foundation_contract(app)


def evaluate_milestone_2_parity(app):
    return evaluate_candidate_workflows_contract(app)


def evaluate_milestone_3_parity(app):
    return evaluate_admin_operations_contract(app)


def evaluate_milestone_4_parity(app):
    return evaluate_decision_intelligence_contract(app)
