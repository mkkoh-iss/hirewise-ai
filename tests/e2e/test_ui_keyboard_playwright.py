"""Keyboard operability regression tests for primary UI workflows."""
from __future__ import annotations

import os

import httpx
import pytest

from tests.e2e.ui_playwright_utils import (
    base_url,
    create_candidate_application_fixture,
    create_job_fixture,
    create_screening_fixture,
    request_headers,
    require_playwright,
    require_playwright_gate_enabled,
)


def _keyboard_modifier() -> str:
    return "Meta" if os.getenv("OSTYPE", "").lower().startswith("darwin") else "Control"


@pytest.mark.e2e
def test_command_palette_is_fully_keyboard_operable():
    require_playwright_gate_enabled()
    sync_playwright = require_playwright()
    app_base_url = base_url()
    modifier = _keyboard_modifier()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(f"{app_base_url}/ui/admin/jobs?ui_variant=redesign", wait_until="domcontentloaded")

        page.keyboard.press(f"{modifier}+K")
        search_input = page.locator("[data-command-search]")
        search_input.wait_for(state="visible", timeout=8000)
        search_input.fill("candidates")
        page.keyboard.press("Enter")
        page.wait_for_url("**/ui/admin/candidates**", timeout=8000)
        final_url = page.url

        context.close()
        browser.close()

    assert "/ui/admin/candidates" in final_url


@pytest.mark.e2e
def test_command_palette_escape_restores_focus_to_trigger_button():
    require_playwright_gate_enabled()
    sync_playwright = require_playwright()
    app_base_url = base_url()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(f"{app_base_url}/ui/admin/jobs?ui_variant=redesign", wait_until="domcontentloaded")

        trigger = page.locator("[data-command-trigger]").first
        trigger.wait_for(state="visible", timeout=8000)
        trigger.focus()
        page.keyboard.press("Enter")
        page.locator("[data-command-palette].is-visible").wait_for(state="visible", timeout=8000)

        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        is_trigger_focused = page.evaluate(
            """
            () => {
              const trigger = document.querySelector('[data-command-trigger]');
              return document.activeElement === trigger;
            }
            """
        )

        context.close()
        browser.close()

    assert is_trigger_focused is True


@pytest.mark.e2e
def test_screening_detail_selection_button_supports_keyboard_activation():
    require_playwright_gate_enabled()
    sync_playwright = require_playwright()
    app_base_url = base_url()
    headers = request_headers()
    fixture_screening_id = create_screening_fixture(orchestrator_base_url=app_base_url, headers=headers)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(f"{app_base_url}/ui/admin/screenings?ui_variant=redesign", wait_until="domcontentloaded")

        button = page.locator(f'[data-screening-detail-button][data-screening-detail-id="{fixture_screening_id}"]')
        button.wait_for(state="visible", timeout=10000)
        button.focus()
        page.keyboard.press("Enter")
        page.wait_for_url(f"**/ui/admin/screenings/{fixture_screening_id}**", timeout=10000)
        final_url = page.url

        context.close()
        browser.close()

    assert f"/ui/admin/screenings/{fixture_screening_id}" in final_url


@pytest.mark.e2e
def test_destructive_modal_supports_keyboard_cancel_and_confirm():
    require_playwright_gate_enabled()
    sync_playwright = require_playwright()
    app_base_url = base_url()
    headers = request_headers()
    fixture_job_id = create_job_fixture(orchestrator_base_url=app_base_url, headers=headers)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(f"{app_base_url}/ui/admin/jobs?ui_variant=redesign", wait_until="domcontentloaded")

        delete_button = page.locator(
            f'form[action="/ui/jobs/delete"]:has(input[name="job_id"][value="{fixture_job_id}"]) button[type="submit"]'
        ).first
        delete_button.wait_for(state="visible", timeout=10000)

        # Cancel path keeps the modal dismissible without submitting.
        delete_button.focus()
        page.keyboard.press("Enter")
        page.locator("[data-destructive-confirm-modal].is-visible").wait_for(state="visible", timeout=8000)
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        modal_hidden_after_cancel = page.evaluate(
            """
            () => {
              const modal = document.querySelector('[data-destructive-confirm-modal]');
              return !!modal && modal.getAttribute('aria-hidden') === 'true';
            }
            """
        )

        # Confirm path submits the form and removes the fixture job.
        delete_button.focus()
        page.keyboard.press("Enter")
        page.locator("[data-destructive-confirm-modal].is-visible").wait_for(state="visible", timeout=8000)
        page.keyboard.press("Enter")
        page.wait_for_url("**/ui/admin/jobs**", timeout=10000)

        context.close()
        browser.close()

    with httpx.Client(timeout=20.0) as client:
        delete_again = client.delete(f"{app_base_url}/api/jobs/{fixture_job_id}", headers=headers)

    assert modal_hidden_after_cancel is True
    assert delete_again.status_code == 404


@pytest.mark.e2e
def test_candidate_applications_filters_and_appeal_affordance_are_keyboard_operable():
    require_playwright_gate_enabled()
    sync_playwright = require_playwright()
    app_base_url = base_url()
    headers = request_headers()
    fixture = create_candidate_application_fixture(orchestrator_base_url=app_base_url, headers=headers)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(f"{app_base_url}/ui/candidate/applications?ui_variant=redesign", wait_until="domcontentloaded")

        job_filter = page.locator('input[name="job_id"]')
        job_filter.wait_for(state="visible", timeout=10000)
        job_filter.focus()
        page.keyboard.type(str(fixture["job_id"]))

        submit_filters = page.get_by_role("button", name="Apply Filters")
        submit_filters.focus()
        page.keyboard.press("Enter")
        page.wait_for_url(lambda url: f"job_id={fixture['job_id']}" in url, timeout=10000)

        appeal_summary = page.locator("summary", has_text="Submit Appeal")
        if appeal_summary.count() > 0:
            appeal_summary.first.focus()
            page.keyboard.press("Enter")
            textarea = page.locator('form[action="/ui/candidate/applications/appeal"] textarea[name="addendum"]').first
            textarea.wait_for(state="visible", timeout=8000)
            textarea.focus()
            page.keyboard.type("Additional context for appeal keyboard flow validation.")
            appeal_submit = page.locator('form[action="/ui/candidate/applications/appeal"] button[type="submit"]').first
            appeal_submit.focus()
            page.keyboard.press("Enter")
            page.wait_for_load_state("domcontentloaded")
            appeal_state_visible = True
        else:
            unavailable = page.locator("text=Appeal unavailable")
            already_submitted = page.locator("text=Appeal already submitted.")
            appeal_state_visible = unavailable.count() > 0 or already_submitted.count() > 0

        context.close()
        browser.close()

    assert appeal_state_visible is True
