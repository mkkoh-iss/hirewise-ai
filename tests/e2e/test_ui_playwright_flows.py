"""Playwright-based UI telemetry flow tests for standalone admin pages."""
from __future__ import annotations

import os
import sys
import time
from typing import Any

import httpx
import pytest


def _request_headers() -> dict[str, str]:
    api_key = os.getenv("BREAK_GLASS_API_AUTH_KEY", "").strip() or os.getenv("API_AUTH_KEY", "").strip()
    return {"X-API-Key": api_key} if api_key else {}


def _base_url() -> str:
    return os.getenv("ORCHESTRATOR_URL", "http://localhost:8000").rstrip("/")


def _event_total(
    client: httpx.Client,
    *,
    base_url: str,
    route: str,
    event_name: str,
    headers: dict[str, str],
) -> int:
    response = client.get(
        f"{base_url}/api/admin/ui-analytics/funnels",
        params={"days": 1, "route": route, "steps": "deep_link_open,form_start,form_submit,task_completed"},
        headers=headers,
    )
    if response.status_code in {401, 403}:
        pytest.skip("Admin analytics endpoint requires BREAK_GLASS_API_AUTH_KEY with admin access")
    assert response.status_code == 200
    payload = response.json()
    totals = payload.get("event_totals", [])
    if not isinstance(totals, list):
        return 0
    for row in totals:
        if str(row.get("event_name") or "") == event_name:
            return int(row.get("total") or 0)
    return 0


def _wait_for_event_delta(
    client: httpx.Client,
    *,
    base_url: str,
    route: str,
    event_name: str,
    baseline: int,
    headers: dict[str, str],
    timeout_s: float = 20.0,
) -> int:
    deadline = time.time() + timeout_s
    latest = baseline
    while time.time() < deadline:
        latest = _event_total(
            client,
            base_url=base_url,
            route=route,
            event_name=event_name,
            headers=headers,
        )
        if latest > baseline:
            return latest
        time.sleep(1.0)
    return latest


def _require_playwright() -> Any:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - optional runtime dependency
        pytest.skip(f"playwright is not installed: {exc}")
    return sync_playwright


@pytest.mark.e2e
def test_ui_screenings_desktop_emits_time_to_first_action_and_rage_click():
    if os.getenv("RUN_E2E_UI_PLAYWRIGHT") != "1":
        pytest.skip("RUN_E2E_UI_PLAYWRIGHT not enabled")

    base_url = _base_url()
    headers = _request_headers()
    sync_playwright = _require_playwright()

    with httpx.Client(timeout=20.0) as analytics_client:
        baseline_tffa = _event_total(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/screenings",
            event_name="time_to_first_action",
            headers=headers,
        )
        baseline_rage = _event_total(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/screenings",
            event_name="rage_click",
            headers=headers,
        )

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 900})
            page = context.new_page()
            page.goto(f"{base_url}/ui/admin/screenings", wait_until="domcontentloaded")

            page.evaluate(
                """
                () => {
                  const trigger = document.querySelector("[data-command-trigger]");
                  if (!trigger) {
                    return;
                  }
                  trigger.click();
                  trigger.click();
                  trigger.click();
                }
                """
            )

            page.wait_for_timeout(4000)
            context.close()
            browser.close()

        after_tffa = _wait_for_event_delta(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/screenings",
            event_name="time_to_first_action",
            baseline=baseline_tffa,
            headers=headers,
        )
        after_rage = _wait_for_event_delta(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/screenings",
            event_name="rage_click",
            baseline=baseline_rage,
            headers=headers,
        )

    assert after_tffa > baseline_tffa
    assert after_rage > baseline_rage


@pytest.mark.e2e
def test_ui_reviews_mobile_emits_time_to_first_action_and_backtrack():
    if os.getenv("RUN_E2E_UI_PLAYWRIGHT") != "1":
        pytest.skip("RUN_E2E_UI_PLAYWRIGHT not enabled")

    base_url = _base_url()
    headers = _request_headers()
    sync_playwright = _require_playwright()

    with httpx.Client(timeout=20.0) as analytics_client:
        baseline_tffa = _event_total(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/reviews",
            event_name="time_to_first_action",
            headers=headers,
        )
        baseline_backtrack = _event_total(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/reviews",
            event_name="backtrack",
            headers=headers,
        )

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            iphone = playwright.devices["iPhone 13"]
            context = browser.new_context(**iphone)
            page = context.new_page()
            page.goto(f"{base_url}/ui/admin/reviews", wait_until="domcontentloaded")

            page.locator("#policy-pill").click()
            page.wait_for_url("**/ui/admin/screenings**", timeout=8000)
            page.go_back(wait_until="domcontentloaded")
            page.evaluate("history.pushState({ui_playwright: true}, '', '?ui_playwright=1')")
            page.go_back(wait_until="domcontentloaded")
            page.wait_for_timeout(4000)

            context.close()
            browser.close()

        after_tffa = _wait_for_event_delta(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/reviews",
            event_name="time_to_first_action",
            baseline=baseline_tffa,
            headers=headers,
        )
        after_backtrack = _wait_for_event_delta(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/reviews",
            event_name="backtrack",
            baseline=baseline_backtrack,
            headers=headers,
        )

    assert after_tffa > baseline_tffa
    assert after_backtrack > baseline_backtrack


@pytest.mark.e2e
def test_ui_jobs_command_palette_keyboard_emits_search_submit():
    if os.getenv("RUN_E2E_UI_PLAYWRIGHT") != "1":
        pytest.skip("RUN_E2E_UI_PLAYWRIGHT not enabled")

    base_url = _base_url()
    headers = _request_headers()
    sync_playwright = _require_playwright()

    with httpx.Client(timeout=20.0) as analytics_client:
        baseline_search = _event_total(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/jobs",
            event_name="search_submit",
            headers=headers,
        )

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 900})
            page = context.new_page()
            page.goto(f"{base_url}/ui/admin/jobs?ui_variant=redesign", wait_until="domcontentloaded")

            modifier = "Meta" if sys.platform == "darwin" else "Control"
            page.keyboard.press(f"{modifier}+K")
            page.locator("[data-command-palette]").wait_for(state="visible", timeout=8000)
            page.locator("[data-command-search]").fill("screenings")
            page.keyboard.press("Enter")
            page.wait_for_url("**/ui/admin/screenings**", timeout=8000)
            assert "ui_variant=redesign" in page.url
            page.wait_for_timeout(3500)

            context.close()
            browser.close()

        after_search = _wait_for_event_delta(
            analytics_client,
            base_url=base_url,
            route="/ui/admin/jobs",
            event_name="search_submit",
            baseline=baseline_search,
            headers=headers,
        )

    assert after_search > baseline_search


@pytest.mark.e2e
def test_ui_candidate_applications_filters_emit_time_to_first_action_and_backtrack():
    if os.getenv("RUN_E2E_UI_PLAYWRIGHT") != "1":
        pytest.skip("RUN_E2E_UI_PLAYWRIGHT not enabled")

    base_url = _base_url()
    headers = _request_headers()
    sync_playwright = _require_playwright()

    with httpx.Client(timeout=20.0) as analytics_client:
        baseline_tffa = _event_total(
            analytics_client,
            base_url=base_url,
            route="/ui/candidate/applications",
            event_name="time_to_first_action",
            headers=headers,
        )
        baseline_backtrack = _event_total(
            analytics_client,
            base_url=base_url,
            route="/ui/candidate/applications",
            event_name="backtrack",
            headers=headers,
        )

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1024, "height": 768})
            page = context.new_page()
            page.goto(f"{base_url}/ui/candidate/applications?ui_variant=redesign", wait_until="domcontentloaded")

            job_filter = page.locator('input[name="job_id"]')
            job_filter.focus()
            job_filter.fill("1")
            page.get_by_role("button", name="Apply Filters").click()
            page.wait_for_url("**/ui/candidate/applications**job_id=1**", timeout=8000)
            page.evaluate("history.pushState({ui_playwright: true}, '', '?ui_playwright=1')")
            page.go_back(wait_until="domcontentloaded")
            page.wait_for_timeout(3500)

            context.close()
            browser.close()

        after_tffa = _wait_for_event_delta(
            analytics_client,
            base_url=base_url,
            route="/ui/candidate/applications",
            event_name="time_to_first_action",
            baseline=baseline_tffa,
            headers=headers,
        )
        after_backtrack = _wait_for_event_delta(
            analytics_client,
            base_url=base_url,
            route="/ui/candidate/applications",
            event_name="backtrack",
            baseline=baseline_backtrack,
            headers=headers,
        )

    assert after_tffa > baseline_tffa
    assert after_backtrack > baseline_backtrack
