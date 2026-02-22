"""API/UI parity checklist gates for roadmap milestones."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from fastapi import FastAPI
from fastapi.routing import APIRoute


@dataclass(frozen=True)
class ParityCheckItem:
    task_id: str
    description: str
    api_routes: tuple[str, ...]
    ui_routes: tuple[str, ...]


MILESTONE_1_PARITY_CHECKLIST: tuple[ParityCheckItem, ...] = (
    ParityCheckItem(
        task_id="R0",
        description="Parity gate endpoint available for admin release checks.",
        api_routes=("GET /api/admin/parity/milestone-1",),
        ui_routes=("GET /ui/admin",),
    ),
    ParityCheckItem(
        task_id="R1",
        description="Role-separated admin/candidate route groups and portals.",
        api_routes=("GET /api/admin/health", "GET /api/candidate/health"),
        ui_routes=("GET /ui/admin", "GET /ui/candidate"),
    ),
    ParityCheckItem(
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


MILESTONE_2_PARITY_CHECKLIST: tuple[ParityCheckItem, ...] = (
    ParityCheckItem(
        task_id="R3",
        description="Candidate jobs listing and one-apply-per-job workflow are wired.",
        api_routes=("GET /api/candidate/jobs", "POST /api/candidate/applications"),
        ui_routes=("GET /ui/candidate", "POST /ui/candidate/apply"),
    ),
    ParityCheckItem(
        task_id="R4",
        description="Candidate auto-review supports run creation and all-or-nothing decisions.",
        api_routes=(
            "POST /api/candidate/auto-review",
            "POST /api/candidate/auto-review/{run_id}/decision",
        ),
        ui_routes=("POST /ui/candidate/auto-review", "POST /ui/candidate/auto-review/decision"),
    ),
    ParityCheckItem(
        task_id="R6",
        description="Candidate status listing endpoint and single-page status view are available.",
        api_routes=("GET /api/candidate/applications", "GET /api/admin/parity/milestone-2"),
        ui_routes=("GET /ui/candidate",),
    ),
)


MILESTONE_3_PARITY_CHECKLIST: tuple[ParityCheckItem, ...] = (
    ParityCheckItem(
        task_id="R5",
        description="Admin assignment and delegation flows are available with auditable events.",
        api_routes=("POST /api/admin/reviews/{review_id}/assign", "POST /api/admin/reviews/assign-bulk"),
        ui_routes=("POST /ui/reviews/assign",),
    ),
    ParityCheckItem(
        task_id="R7",
        description="Admin one-job-to-many-candidates batch screening endpoint and UI control exist.",
        api_routes=("POST /api/admin/jobs/{job_id}/screenings/batch",),
        ui_routes=("POST /ui/matches",),
    ),
    ParityCheckItem(
        task_id="R8",
        description="Admin one-candidate-to-many-jobs reciprocal batch workflow is available.",
        api_routes=("POST /api/admin/candidates/{candidate_id}/screenings/batch",),
        ui_routes=("POST /ui/screenings/candidate-batch",),
    ),
    ParityCheckItem(
        task_id="R10",
        description="Admin final sign-off requires reason and persists final decision artifacts.",
        api_routes=("POST /api/admin/reviews/{review_id}/finalize", "GET /api/admin/parity/milestone-3"),
        ui_routes=("POST /ui/reviews/finalize",),
    ),
)


MILESTONE_4_PARITY_CHECKLIST: tuple[ParityCheckItem, ...] = (
    ParityCheckItem(
        task_id="R9",
        description="Admin deterministic top-candidates ranking supports 3/4/5 selector on API and UI.",
        api_routes=("GET /api/admin/jobs/{job_id}/top-candidates", "GET /api/admin/parity/milestone-4"),
        ui_routes=("POST /ui/top-candidates",),
    ),
    ParityCheckItem(
        task_id="R11",
        description="GPT-4o summary generation path is available with admin finalize workflow parity.",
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


def evaluate_milestone_1_parity(app: FastAPI) -> dict[str, object]:
    inventory = collect_route_inventory(app)
    task_results: list[dict[str, object]] = []
    missing_total = 0

    for item in MILESTONE_1_PARITY_CHECKLIST:
        missing_api = sorted(route for route in item.api_routes if route not in inventory)
        missing_ui = sorted(route for route in item.ui_routes if route not in inventory)
        missing_total += len(missing_api) + len(missing_ui)
        task_results.append(
            {
                "task_id": item.task_id,
                "description": item.description,
                "missing_api_routes": missing_api,
                "missing_ui_routes": missing_ui,
                "passed": not missing_api and not missing_ui,
            }
        )

    return {
        "milestone": "1",
        "status": "pass" if missing_total == 0 else "fail",
        "missing_total": missing_total,
        "tasks": task_results,
    }


def evaluate_milestone_2_parity(app: FastAPI) -> dict[str, object]:
    inventory = collect_route_inventory(app)
    task_results: list[dict[str, object]] = []
    missing_total = 0

    for item in MILESTONE_2_PARITY_CHECKLIST:
        missing_api = sorted(route for route in item.api_routes if route not in inventory)
        missing_ui = sorted(route for route in item.ui_routes if route not in inventory)
        missing_total += len(missing_api) + len(missing_ui)
        task_results.append(
            {
                "task_id": item.task_id,
                "description": item.description,
                "missing_api_routes": missing_api,
                "missing_ui_routes": missing_ui,
                "passed": not missing_api and not missing_ui,
            }
        )

    return {
        "milestone": "2",
        "status": "pass" if missing_total == 0 else "fail",
        "missing_total": missing_total,
        "tasks": task_results,
    }


def evaluate_milestone_3_parity(app: FastAPI) -> dict[str, object]:
    inventory = collect_route_inventory(app)
    task_results: list[dict[str, object]] = []
    missing_total = 0

    for item in MILESTONE_3_PARITY_CHECKLIST:
        missing_api = sorted(route for route in item.api_routes if route not in inventory)
        missing_ui = sorted(route for route in item.ui_routes if route not in inventory)
        missing_total += len(missing_api) + len(missing_ui)
        task_results.append(
            {
                "task_id": item.task_id,
                "description": item.description,
                "missing_api_routes": missing_api,
                "missing_ui_routes": missing_ui,
                "passed": not missing_api and not missing_ui,
            }
        )

    return {
        "milestone": "3",
        "status": "pass" if missing_total == 0 else "fail",
        "missing_total": missing_total,
        "tasks": task_results,
    }


def evaluate_milestone_4_parity(app: FastAPI) -> dict[str, object]:
    inventory = collect_route_inventory(app)
    task_results: list[dict[str, object]] = []
    missing_total = 0

    for item in MILESTONE_4_PARITY_CHECKLIST:
        missing_api = sorted(route for route in item.api_routes if route not in inventory)
        missing_ui = sorted(route for route in item.ui_routes if route not in inventory)
        missing_total += len(missing_api) + len(missing_ui)
        task_results.append(
            {
                "task_id": item.task_id,
                "description": item.description,
                "missing_api_routes": missing_api,
                "missing_ui_routes": missing_ui,
                "passed": not missing_api and not missing_ui,
            }
        )

    return {
        "milestone": "4",
        "status": "pass" if missing_total == 0 else "fail",
        "missing_total": missing_total,
        "tasks": task_results,
    }
