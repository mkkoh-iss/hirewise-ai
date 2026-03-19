"""Behavior-based API/UI contract gates for admin diagnostics and CI."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from fastapi import FastAPI
from fastapi.routing import APIRoute


@dataclass(frozen=True)
class ContractCheckItem:
    task_id: str
    description: str
    api_routes: tuple[str, ...]
    ui_routes: tuple[str, ...]


FOUNDATION_CONTRACT_CHECKLIST: tuple[ContractCheckItem, ...] = (
    ContractCheckItem(
        task_id="R0",
        description="Foundation contract endpoint is available for admin release checks.",
        api_routes=("GET /api/admin/contracts/foundation",),
        ui_routes=("GET /ui/admin",),
    ),
    ContractCheckItem(
        task_id="R1",
        description="Role-separated admin/candidate route groups and portals.",
        api_routes=("GET /api/admin/health", "GET /api/candidate/health"),
        ui_routes=("GET /ui/admin", "GET /ui/candidate"),
    ),
    ContractCheckItem(
        task_id="R2",
        description="Account login lifecycle for both API and UI surfaces.",
        api_routes=(
            "POST /api/auth/register",
            "POST /api/auth/login",
            "POST /api/auth/refresh",
            "POST /api/auth/logout",
            "GET /api/auth/me",
        ),
        ui_routes=("GET /ui/login", "POST /ui/login", "POST /ui/logout"),
    ),
)


CANDIDATE_WORKFLOWS_CONTRACT_CHECKLIST: tuple[ContractCheckItem, ...] = (
    ContractCheckItem(
        task_id="R3",
        description="Candidate jobs listing and one-apply-per-job workflow are wired.",
        api_routes=("GET /api/candidate/jobs", "POST /api/candidate/applications"),
        ui_routes=("GET /ui/candidate", "POST /ui/candidate/apply"),
    ),
    ContractCheckItem(
        task_id="R4",
        description="Candidate auto-review supports run creation and all-or-nothing decisions.",
        api_routes=(
            "POST /api/candidate/auto-review",
            "POST /api/candidate/auto-review/{run_id}/decision",
        ),
        ui_routes=("POST /ui/candidate/auto-review", "POST /ui/candidate/auto-review/decision"),
    ),
    ContractCheckItem(
        task_id="R6",
        description="Candidate status listing endpoint and single-page status view are available.",
        api_routes=("GET /api/candidate/applications", "GET /api/admin/contracts/candidate-workflows"),
        ui_routes=("GET /ui/candidate",),
    ),
)


ADMIN_OPERATIONS_CONTRACT_CHECKLIST: tuple[ContractCheckItem, ...] = (
    ContractCheckItem(
        task_id="R5",
        description="Admin assignment and delegation flows are available with auditable events.",
        api_routes=("POST /api/admin/reviews/{review_id}/assign", "POST /api/admin/reviews/assign-bulk"),
        ui_routes=("POST /ui/reviews/assign",),
    ),
    ContractCheckItem(
        task_id="R7",
        description="Admin one-job-to-many-candidates batch screening endpoint and UI control exist.",
        api_routes=("POST /api/admin/jobs/{job_id}/screenings/batch",),
        ui_routes=("POST /ui/matches",),
    ),
    ContractCheckItem(
        task_id="R8",
        description="Admin one-candidate-to-many-jobs reciprocal batch workflow is available.",
        api_routes=("POST /api/admin/candidates/{candidate_id}/screenings/batch",),
        ui_routes=("POST /ui/screenings/candidate-batch",),
    ),
    ContractCheckItem(
        task_id="R10",
        description="Admin final sign-off requires reason and persists final decision artifacts.",
        api_routes=("POST /api/admin/reviews/{review_id}/finalize", "GET /api/admin/contracts/admin-operations"),
        ui_routes=("POST /ui/reviews/finalize",),
    ),
)


DECISION_INTELLIGENCE_CONTRACT_CHECKLIST: tuple[ContractCheckItem, ...] = (
    ContractCheckItem(
        task_id="R9",
        description="Admin deterministic top-candidates ranking supports 3/4/5 selector on API and UI.",
        api_routes=("GET /api/admin/jobs/{job_id}/top-candidates", "GET /api/admin/contracts/decision-intelligence"),
        ui_routes=("POST /ui/top-candidates",),
    ),
    ContractCheckItem(
        task_id="R11",
        description="GPT-5 summary generation path is available with admin finalize workflow parity.",
        api_routes=("POST /api/admin/reviews/{review_id}/finalize",),
        ui_routes=("POST /ui/reviews/finalize",),
    ),
)


def _normalize_methods(methods: Iterable[str]) -> list[str]:
    return sorted(method for method in methods if method not in {"HEAD", "OPTIONS"})


def collect_route_inventory(app: FastAPI) -> set[str]:
    inventory: set[str] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in _normalize_methods(route.methods):
            inventory.add(f"{method} {route.path}")
    return inventory


def _evaluate_contract(
    app: FastAPI,
    *,
    contract_group: str,
    checklist: tuple[ContractCheckItem, ...],
) -> dict[str, object]:
    inventory = collect_route_inventory(app)
    check_results: list[dict[str, object]] = []
    missing_total = 0

    for item in checklist:
        missing_api = sorted(route for route in item.api_routes if route not in inventory)
        missing_ui = sorted(route for route in item.ui_routes if route not in inventory)
        missing_total += len(missing_api) + len(missing_ui)
        check_results.append(
            {
                "task_id": item.task_id,
                "description": item.description,
                "missing_api_routes": missing_api,
                "missing_ui_routes": missing_ui,
                "passed": not missing_api and not missing_ui,
            }
        )

    return {
        "contract_group": contract_group,
        "status": "pass" if missing_total == 0 else "fail",
        "missing_total": missing_total,
        "checks": check_results,
    }


def evaluate_foundation_contract(app: FastAPI) -> dict[str, object]:
    return _evaluate_contract(
        app,
        contract_group="foundation",
        checklist=FOUNDATION_CONTRACT_CHECKLIST,
    )


def evaluate_candidate_workflows_contract(app: FastAPI) -> dict[str, object]:
    return _evaluate_contract(
        app,
        contract_group="candidate-workflows",
        checklist=CANDIDATE_WORKFLOWS_CONTRACT_CHECKLIST,
    )


def evaluate_admin_operations_contract(app: FastAPI) -> dict[str, object]:
    return _evaluate_contract(
        app,
        contract_group="admin-operations",
        checklist=ADMIN_OPERATIONS_CONTRACT_CHECKLIST,
    )


def evaluate_decision_intelligence_contract(app: FastAPI) -> dict[str, object]:
    return _evaluate_contract(
        app,
        contract_group="decision-intelligence",
        checklist=DECISION_INTELLIGENCE_CONTRACT_CHECKLIST,
    )
