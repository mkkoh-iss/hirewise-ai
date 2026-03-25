"""Playwright-based UI telemetry flow tests for standalone admin pages."""
from __future__ import annotations

import os
import re
import sys
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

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


def _wait_for_terminal_screening(
    client: httpx.Client,
    *,
    base_url: str,
    screening_id: int,
    headers: dict[str, str],
    timeout_s: float = 90.0,
) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    latest: dict[str, Any] | None = None
    while time.time() < deadline:
        response = client.get(
            f"{base_url}/api/screenings/{screening_id}",
            params={"include_result": "true"},
            headers=headers,
        )
        if response.status_code in {401, 403}:
            pytest.skip("Detailed screening verification requires sensitive API access")
        assert response.status_code == 200
        latest = response.json()
        if str(latest.get("status") or "").upper() in {"SUCCEEDED", "FAILED"}:
            return latest
        time.sleep(1.0)
    raise AssertionError(f"Screening #{screening_id} did not finish within {timeout_s:.0f}s: {latest}")


@pytest.mark.e2e
@pytest.mark.parametrize("variant", ["control", "redesign"])
def test_ui_screenings_desktop_emits_time_to_first_action_and_rage_click(variant: str):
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
            page.goto(f"{base_url}/ui/admin/screenings?ui_variant={variant}", wait_until="domcontentloaded")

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
@pytest.mark.parametrize("variant", ["control", "redesign"])
def test_ui_reviews_mobile_emits_time_to_first_action_and_backtrack(variant: str):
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
            page.goto(f"{base_url}/ui/admin/reviews?ui_variant={variant}", wait_until="domcontentloaded")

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
@pytest.mark.parametrize("variant", ["control", "redesign"])
def test_ui_jobs_command_palette_keyboard_emits_search_submit(variant: str):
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
            page.goto(f"{base_url}/ui/admin/jobs?ui_variant={variant}", wait_until="domcontentloaded")

            modifier = "Meta" if sys.platform == "darwin" else "Control"
            page.keyboard.press(f"{modifier}+K")
            page.locator("[data-command-palette]").wait_for(state="visible", timeout=8000)
            page.locator("[data-command-search]").fill("screenings")
            page.keyboard.press("Enter")
            page.wait_for_url("**/ui/admin/screenings**", timeout=8000)
            assert f"ui_variant={variant}" in page.url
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
@pytest.mark.parametrize("variant", ["control", "redesign"])
def test_ui_candidate_applications_filters_emit_time_to_first_action_and_backtrack(variant: str):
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
            page.goto(f"{base_url}/ui/candidate/applications?ui_variant={variant}", wait_until="domcontentloaded")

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


@pytest.mark.e2e
@pytest.mark.parametrize("variant", ["control", "redesign"])
def test_ui_create_flows_redirect_to_stable_routes_and_render_consistent_screening_summary(variant: str):
    if os.getenv("RUN_E2E_UI_PLAYWRIGHT") != "1":
        pytest.skip("RUN_E2E_UI_PLAYWRIGHT not enabled")

    base_url = _base_url()
    headers = _request_headers()
    sync_playwright = _require_playwright()
    unique_suffix = str(int(time.time()))
    job_title = f"Playwright QA Engineer {unique_suffix}"
    candidate_id = f"playwright_candidate_{unique_suffix}"
    job_description = (
        "Own browser automation, pipeline verification, and recruiter-facing quality gates."
    )
    primary_skills = "playwright, python, qa"
    additional_skills = "fastapi, sqlite, testing"
    resume_text = (
        "Name: Avery Chen\n"
        "Senior QA automation engineer\n"
        "Skills: Playwright, Python, SQL, CI"
    )

    with httpx.Client(timeout=30.0) as api_client:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 900})
            page = context.new_page()

            page.goto(f"{base_url}/ui/admin/jobs?ui_variant={variant}", wait_until="domcontentloaded")
            create_job_form = page.locator('form[action="/ui/jobs"]').first
            create_job_form.locator('input[name="title"]').fill(job_title)
            create_job_form.locator('textarea[name="description"]').fill(job_description)
            create_job_form.locator('input[name="mandatory_skills"]').fill(primary_skills)
            create_job_form.locator('input[name="preferred_skills"]').fill(additional_skills)
            create_job_form.get_by_role("button", name="Create Job").click()
            page.wait_for_url("**/ui/admin/jobs**", timeout=12000)

            job_redirect = urlsplit(page.url)
            assert job_redirect.path == "/ui/admin/jobs"
            job_query = parse_qs(job_redirect.query)
            job_message = job_query.get("message", [""])[0]
            job_match = re.search(r"Created job #(\d+)", job_message)
            assert job_match, page.url
            job_id = int(job_match.group(1))
            assert page.locator("#jobs-list").get_by_text(job_title, exact=False).count() > 0

            page.goto(f"{base_url}/ui/admin/candidates?ui_variant={variant}", wait_until="domcontentloaded")
            create_candidate_form = page.locator('form[action="/ui/candidates"]').first
            create_candidate_form.locator('input[name="candidate_id"]').fill(candidate_id)
            create_candidate_form.locator('textarea[name="resume_text"]').fill(resume_text)
            create_candidate_form.get_by_role("button", name="Create Candidate").click()
            page.wait_for_url("**/ui/admin/candidates**", timeout=12000)

            candidate_redirect = urlsplit(page.url)
            assert candidate_redirect.path == "/ui/admin/candidates"
            candidate_query = parse_qs(candidate_redirect.query)
            assert candidate_query.get("message") == [f"Created candidate {candidate_id}"]
            assert page.locator("#candidates-list").get_by_text(candidate_id, exact=False).count() > 0

            page.goto(f"{base_url}/ui/admin/screenings?ui_variant={variant}", wait_until="domcontentloaded")
            page.locator('select[name="job_id"]').select_option(str(job_id))
            page.locator("#candidate-ids-select").select_option([candidate_id])
            page.get_by_role("button", name="Queue Screening Jobs").click()
            page.wait_for_url("**/ui/admin/screenings**", timeout=12000)

            screening_redirect = urlsplit(page.url)
            assert screening_redirect.path == "/ui/admin/screenings"
            screening_query = parse_qs(screening_redirect.query)
            screening_message = screening_query.get("message", [""])[0]
            assert screening_message.startswith("Queued screening job #")
            screening_id = int(screening_query["screening_id"][0])

            page.goto(f"{base_url}/ui/candidate/jobs?ui_variant={variant}", wait_until="domcontentloaded")
            job_card = page.locator("#candidate-open-jobs li").filter(has_text=job_title).first
            assert job_card.count() == 1
            job_card_text = job_card.text_content() or ""
            assert "Primary skills: playwright, python, qa" in job_card_text
            assert "Additional skills: fastapi, sqlite, testing" in job_card_text
            assert "qafastapi" not in job_card_text
            job_card.get_by_role("button", name="Apply").click()
            page.wait_for_url("**/ui/candidate/applications**", timeout=12000)

            apply_redirect = urlsplit(page.url)
            assert apply_redirect.path == "/ui/candidate/applications"
            apply_query = parse_qs(apply_redirect.query)
            assert apply_query.get("job_id") == [str(job_id)]
            assert apply_query.get("message") == [f"Application submitted for {job_title}"]

            screening_payload = _wait_for_terminal_screening(
                api_client,
                base_url=base_url,
                screening_id=screening_id,
                headers=headers,
            )
            expected_final_action = str(screening_payload.get("display_final_action") or "")
            expected_verifier_status = str(screening_payload.get("display_verifier_status") or "")
            assert expected_final_action
            assert expected_verifier_status
            # The UI applies a humanize filter with a lookup map, then a generic fallback
            _humanize_map = {
                "TRUSTED": "Verified",
                "UNTRUSTED_OUTPUT": "Unverified",
                "ESCALATE": "Escalate",
                "ACCEPT": "Accept",
                "REJECT": "Reject",
            }
            humanized_final_action = _humanize_map.get(expected_final_action, expected_final_action.replace("_", " ").title())
            humanized_verifier_status = _humanize_map.get(expected_verifier_status, expected_verifier_status.replace("_", " ").title())

            page.goto(f"{base_url}/ui/admin/screenings/{screening_id}?ui_variant={variant}", wait_until="domcontentloaded")
            decision_card_text = page.locator(".summary-card").filter(has_text="Decision").first.text_content() or ""
            verifier_card_text = page.locator(".summary-card").filter(has_text="Verifier").first.text_content() or ""
            assert humanized_final_action in decision_card_text
            assert humanized_verifier_status in verifier_card_text

            context.close()
            browser.close()
