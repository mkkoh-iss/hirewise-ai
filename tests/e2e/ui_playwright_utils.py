"""Shared helpers for Playwright-backed UI quality gates."""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

_AXE_SOURCE_CACHE: str | None = None
_AXE_VENDOR_PATH = Path(__file__).resolve().parent / "vendor" / "axe.min.js"


def request_headers() -> dict[str, str]:
    api_key = os.getenv("BREAK_GLASS_API_AUTH_KEY", "").strip() or os.getenv("API_AUTH_KEY", "").strip()
    return {"X-API-Key": api_key} if api_key else {}


def base_url() -> str:
    return os.getenv("ORCHESTRATOR_URL", "http://localhost:8000").rstrip("/")


def require_playwright() -> Any:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - optional runtime dependency
        pytest.skip(f"playwright is not installed: {exc}")
    return sync_playwright


def require_playwright_gate_enabled() -> None:
    if os.getenv("RUN_E2E_UI_PLAYWRIGHT") != "1":
        pytest.skip("RUN_E2E_UI_PLAYWRIGHT not enabled")


def _load_axe_source() -> str:
    global _AXE_SOURCE_CACHE
    if _AXE_SOURCE_CACHE:
        return _AXE_SOURCE_CACHE

    local_path = os.getenv("AXE_CORE_SOURCE_PATH", "").strip()
    source_path = Path(local_path).expanduser().resolve() if local_path else _AXE_VENDOR_PATH.resolve()
    if not source_path.is_file():
        raise AssertionError(
            f"axe-core source not found at {source_path}. "
            "Set AXE_CORE_SOURCE_PATH to a valid local axe.min.js file."
        )

    _AXE_SOURCE_CACHE = source_path.read_text(encoding="utf-8")
    return _AXE_SOURCE_CACHE


def run_axe_audit(page, *, tags: list[str] | None = None) -> list[dict[str, Any]]:
    axe_source = _load_axe_source()
    page.add_script_tag(content=axe_source)
    axe_tags = tags or ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]
    result = page.evaluate(
        """
        async ({ runTags }) => {
          const output = await axe.run(document, {
            runOnly: {
              type: "tag",
              values: runTags
            }
          });
          return output.violations.map((violation) => ({
            id: violation.id,
            impact: violation.impact || "unknown",
            help: violation.help,
            helpUrl: violation.helpUrl,
            nodes: violation.nodes.map((node) => ({
              target: node.target,
              failureSummary: node.failureSummary || ""
            }))
          }));
        }
        """,
        {"runTags": axe_tags},
    )
    return result if isinstance(result, list) else []


def create_screening_fixture(*, orchestrator_base_url: str, headers: dict[str, str]) -> int:
    candidate_id = f"ui_gate_{uuid.uuid4().hex[:8]}"
    with httpx.Client(timeout=30.0) as client:
        job_resp = client.post(
            f"{orchestrator_base_url}/api/jobs",
            json={
                "title": "UI Gate Keyboard Job",
                "description": "Must support keyboard-first workflows.",
                "mandatory_skills": ["Python"],
                "preferred_skills": ["Accessibility"],
            },
            headers=headers,
        )
        assert job_resp.status_code == 200
        job_id = int(job_resp.json()["id"])

        cand_resp = client.post(
            f"{orchestrator_base_url}/api/candidates",
            data={"candidate_id": candidate_id, "resume_text": "Python engineer focused on accessibility"},
            headers=headers,
        )
        assert cand_resp.status_code == 200

        screening_resp = client.post(
            f"{orchestrator_base_url}/api/screenings",
            json={"job_id": job_id, "candidate_id": candidate_id},
            headers=headers,
        )
        assert screening_resp.status_code == 200
        return int(screening_resp.json()["id"])


def create_job_fixture(*, orchestrator_base_url: str, headers: dict[str, str], title: str | None = None) -> int:
    job_title = title or f"UI Gate Job {uuid.uuid4().hex[:6]}"
    with httpx.Client(timeout=30.0) as client:
        response = client.post(
            f"{orchestrator_base_url}/api/jobs",
            json={
                "title": job_title,
                "description": "Keyboard and destructive-flow test fixture.",
                "mandatory_skills": ["Python"],
                "preferred_skills": ["Accessibility"],
            },
            headers=headers,
        )
        assert response.status_code == 200
        return int(response.json()["id"])


def create_candidate_application_fixture(*, orchestrator_base_url: str, headers: dict[str, str]) -> dict[str, int]:
    job_id = create_job_fixture(
        orchestrator_base_url=orchestrator_base_url,
        headers=headers,
        title=f"UI Gate Candidate Job {uuid.uuid4().hex[:6]}",
    )
    with httpx.Client(timeout=30.0) as client:
        response = client.post(
            f"{orchestrator_base_url}/api/candidate/applications",
            json={"job_id": job_id},
            headers={},
        )
        if response.status_code in {401, 403}:
            pytest.skip("Candidate application fixture requires loginless/authenticated candidate access")
        assert response.status_code == 200
        payload = response.json()
        application = payload.get("application", {})
        application_id = int(application.get("id") or 0)
        assert application_id > 0
        return {
            "job_id": job_id,
            "application_id": application_id,
        }
