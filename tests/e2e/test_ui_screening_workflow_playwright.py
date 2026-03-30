"""End-to-end UI regression for the admin screening workflow."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from .ui_playwright_utils import base_url, request_headers, require_playwright, require_playwright_gate_enabled


DEFAULT_PREFS = {
    "mandatory": "40",
    "preferred": "20",
    "experience": "20",
    "education": "20",
}

AGGRESSIVE_PREFS = {
    "mandatory": "95",
    "preferred": "0",
    "experience": "5",
    "education": "0",
}


@dataclass(frozen=True)
class JobFixture:
    title: str
    description: str
    mandatory_skills: str
    preferred_skills: str


@dataclass(frozen=True)
class CandidateFixture:
    candidate_id: str
    resume_text: str


def _wait_for_terminal_screening(
    client: httpx.Client,
    *,
    orchestrator_base_url: str,
    screening_id: int,
    headers: dict[str, str],
    timeout_s: float = 150.0,
) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    latest: dict[str, Any] | None = None
    while time.time() < deadline:
        response = client.get(
            f"{orchestrator_base_url}/api/screenings/{screening_id}",
            params={"include_result": "true"},
            headers=headers,
        )
        assert response.status_code == 200
        latest = response.json()
        if str(latest.get("status") or "").upper() in {"SUCCEEDED", "FAILED"}:
            return latest
        time.sleep(1.0)
    raise AssertionError(f"Screening #{screening_id} did not finish within {timeout_s:.0f}s: {latest}")


def _wait_for_pref_values(page, expected: dict[str, str], *, timeout_ms: int = 12_000) -> None:
    deadline = time.time() + (timeout_ms / 1000)
    selectors = {
        "mandatory": "#mandatory",
        "preferred": "#preferred",
        "experience": "#experience",
        "education": "#education",
    }
    while time.time() < deadline:
        current = {name: page.locator(selector).input_value() for name, selector in selectors.items()}
        if current == expected:
            return
        page.wait_for_timeout(250)
    raise AssertionError(f"Preferences never reached expected values: {expected}")


def _update_preferences_via_ui(page, expected: dict[str, str], client: httpx.Client, *, orchestrator_base_url: str, headers: dict[str, str]) -> None:
    current_response = client.get(f"{orchestrator_base_url}/api/prefs", headers=headers)
    assert current_response.status_code == 200
    current_payload = current_response.json()
    current_values = {
        "mandatory": str(current_payload["skills_mandatory"]),
        "preferred": str(current_payload["skills_preferred"]),
        "experience": str(current_payload["experience"]),
        "education": str(current_payload["education"]),
    }

    page.goto(f"{orchestrator_base_url}/ui/admin/screenings", wait_until="domcontentloaded")
    page.locator("#prefs-form").wait_for(state="visible", timeout=12_000)
    _wait_for_pref_values(page, current_values)

    page.locator("#mandatory").fill(expected["mandatory"])
    page.locator("#preferred").fill(expected["preferred"])
    page.locator("#experience").fill(expected["experience"])
    page.locator("#education").fill(expected["education"])

    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response(lambda response: response.url.endswith("/api/prefs") and response.request.method == "POST") as prefs_response:
        page.get_by_role("button", name="Update preferences").click()
    assert prefs_response.value.ok

    _wait_for_pref_values(page, expected)
    response = client.get(f"{orchestrator_base_url}/api/prefs", headers=headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload == {
        "skills_mandatory": int(expected["mandatory"]),
        "skills_preferred": int(expected["preferred"]),
        "experience": int(expected["experience"]),
        "education": int(expected["education"]),
    }


def _create_job_via_ui(page, *, orchestrator_base_url: str, fixture: JobFixture) -> int:
    page.goto(f"{orchestrator_base_url}/ui/admin/jobs", wait_until="domcontentloaded")
    create_job_form = page.locator('form[action="/ui/jobs"]').first
    create_job_form.locator('input[name="title"]').fill(fixture.title)
    create_job_form.locator('textarea[name="description"]').fill(fixture.description)
    create_job_form.locator('input[name="mandatory_skills"]').fill(fixture.mandatory_skills)
    create_job_form.locator('input[name="preferred_skills"]').fill(fixture.preferred_skills)
    create_job_form.get_by_role("button", name="Create Job").click()
    page.wait_for_url("**/ui/admin/jobs**", timeout=12_000)

    redirect = urlsplit(page.url)
    query = parse_qs(redirect.query)
    message = query.get("message", [""])[0]
    marker = "Created job #"
    assert marker in message, page.url
    return int(message.split(marker, 1)[1].split()[0])


def _create_candidate_via_ui(page, *, orchestrator_base_url: str, fixture: CandidateFixture) -> None:
    page.goto(f"{orchestrator_base_url}/ui/admin/candidates", wait_until="domcontentloaded")
    create_candidate_form = page.locator('form[action="/ui/candidates"]').first
    create_candidate_form.locator('input[name="candidate_id"]').fill(fixture.candidate_id)
    create_candidate_form.locator('textarea[name="resume_text"]').fill(fixture.resume_text)
    create_candidate_form.get_by_role("button", name="Create Candidate").click()
    page.wait_for_url("**/ui/admin/candidates**", timeout=12_000)

    redirect = urlsplit(page.url)
    query = parse_qs(redirect.query)
    assert query.get("message") == [f"Created candidate {fixture.candidate_id}"]


def _queue_screening_via_ui(page, *, orchestrator_base_url: str, job_id: int, candidate_id: str) -> int:
    page.goto(f"{orchestrator_base_url}/ui/admin/screenings", wait_until="domcontentloaded")
    page.locator('select[name="job_id"]').select_option(str(job_id))
    page.locator("#candidate-ids-select").select_option([candidate_id])
    page.get_by_role("button", name="Queue Screening Jobs").click()
    page.wait_for_url("**/ui/admin/screenings**", timeout=12_000)

    redirect = urlsplit(page.url)
    query = parse_qs(redirect.query)
    message = query.get("message", [""])[0]
    assert message.startswith("Queued screening job #"), page.url
    return int(query["screening_id"][0])


def _assert_screening_detail(page, *, orchestrator_base_url: str, screening_id: int, expected_action: str) -> None:
    page.goto(f"{orchestrator_base_url}/ui/admin/screenings/{screening_id}", wait_until="domcontentloaded")
    decision_card = page.locator(".summary-card").filter(has_text="Decision").first
    decision_text = (decision_card.text_content() or "").upper()
    assert expected_action.upper() in decision_text


@pytest.mark.e2e
def test_ui_screening_workflow_hits_all_terminal_actions_and_flips_with_updated_preferences() -> None:
    require_playwright_gate_enabled()

    orchestrator_base_url = base_url()
    headers = request_headers()
    sync_playwright = require_playwright()
    unique_suffix = str(int(time.time()))

    accept_job = JobFixture(
        title=f"UI Workflow Backend {unique_suffix}",
        description=(
            "Senior backend engineering role focused on implementation and production operations using "
            "Python/Django and cloud-native infrastructure. Must ship Python, Django, PostgreSQL, REST APIs, "
            "Docker, Kubernetes, AWS, and Redis in production. Celery is a preferred tool."
        ),
        mandatory_skills="python, django, postgresql, rest apis, docker, kubernetes, aws, redis",
        preferred_skills="celery",
    )
    escalate_job = JobFixture(
        title=f"UI Workflow Data {unique_suffix}",
        description=(
            "Data Engineer role focused on building data pipelines and working with cloud data warehouses in "
            "an analytics platform team. Must use Python, SQL, Spark or Airflow, cloud data warehouses "
            "(BigQuery, Redshift, or Snowflake), Docker, Kubernetes, and data pipeline development and maintenance."
        ),
        mandatory_skills=(
            "python, sql, spark or airflow, cloud data warehouses (bigquery, redshift, or snowflake), "
            "docker, kubernetes, data pipeline development and maintenance"
        ),
        preferred_skills="",
    )
    reject_job = JobFixture(
        title=f"UI Workflow DevOps {unique_suffix}",
        description=(
            "Senior DevOps role focused on cloud infrastructure, automation, Kubernetes, Terraform, CI/CD, "
            "AWS, and Linux administration."
        ),
        mandatory_skills="kubernetes, terraform, ci/cd pipelines, aws, linux server administration, linux administration",
        preferred_skills="docker, jenkins, ansible, prometheus, grafana",
    )

    accept_candidate = CandidateFixture(
        candidate_id=f"ui_workflow_{unique_suffix}_accept_candidate",
        resume_text=(
            "Name: Avery Chen\n"
            "Backend Engineer at Acme Cloud since 2018, building and operating Python/Django backend services. "
            "Owns PostgreSQL schema design and query optimization, designs production REST APIs, and supports "
            "distributed systems using Docker, Kubernetes, Redis, AWS, and Celery. Also handles incident response "
            "and backend operational reliability.\n"
            "Education: Bachelor of Computer Science."
        ),
    )
    escalate_candidate = CandidateFixture(
        candidate_id=f"ui_workflow_{unique_suffix}_escalate_candidate",
        resume_text=(
            "Name: Morgan Patel\n"
            "Data Engineer with 1.5 years of professional experience. Holds a BS in Computer Science. Proficient "
            "across the complete required stack: Python, SQL, Apache Spark, Apache Airflow, BigQuery, Docker, and "
            "Kubernetes. Also uses dbt for transformation and Kafka for event streaming. Contributed a merged pull "
            "request to the dbt-utils open-source project and owned a production pipeline processing 150M+ events "
            "per day at a startup.\n"
            "Experience: Data Engineer at StreamFlow Inc (Feb 2023 - Aug 2024) for 18 months, owning daily "
            "Airflow-orchestrated ETL pipelines ingesting 10+ sources into BigQuery, writing advanced SQL for "
            "downstream analytics tables, building Spark jobs on GCP Dataproc, containerizing services with Docker, "
            "and managing workloads on Kubernetes.\n"
            "Education: BS Computer Science, City University, 2022 (GPA 3.8)."
        ),
    )
    reject_candidate = CandidateFixture(
        candidate_id=f"ui_workflow_{unique_suffix}_reject_candidate",
        resume_text=(
            "Name: Jamie Lee\n"
            "Product designer and frontend specialist with 1 year of experience, focused on interface design, "
            "design systems, frontend implementation, accessibility evaluation, and user research. The resume "
            "highlights hands-on capability in Figma, HTML, and CSS, with a profile oriented toward design-to-development "
            "collaboration rather than infrastructure or DevOps ownership.\n"
            "Education: Bachelor of Design."
        ),
    )

    with httpx.Client(timeout=30.0) as client:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 900})
            page = context.new_page()

            _update_preferences_via_ui(
                page,
                DEFAULT_PREFS,
                client,
                orchestrator_base_url=orchestrator_base_url,
                headers=headers,
            )

            accept_job_id = _create_job_via_ui(page, orchestrator_base_url=orchestrator_base_url, fixture=accept_job)
            escalate_job_id = _create_job_via_ui(page, orchestrator_base_url=orchestrator_base_url, fixture=escalate_job)
            reject_job_id = _create_job_via_ui(page, orchestrator_base_url=orchestrator_base_url, fixture=reject_job)

            _create_candidate_via_ui(page, orchestrator_base_url=orchestrator_base_url, fixture=accept_candidate)
            _create_candidate_via_ui(page, orchestrator_base_url=orchestrator_base_url, fixture=escalate_candidate)
            _create_candidate_via_ui(page, orchestrator_base_url=orchestrator_base_url, fixture=reject_candidate)

            accept_screening_id = _queue_screening_via_ui(
                page,
                orchestrator_base_url=orchestrator_base_url,
                job_id=accept_job_id,
                candidate_id=accept_candidate.candidate_id,
            )
            escalate_screening_id = _queue_screening_via_ui(
                page,
                orchestrator_base_url=orchestrator_base_url,
                job_id=escalate_job_id,
                candidate_id=escalate_candidate.candidate_id,
            )
            reject_screening_id = _queue_screening_via_ui(
                page,
                orchestrator_base_url=orchestrator_base_url,
                job_id=reject_job_id,
                candidate_id=reject_candidate.candidate_id,
            )

            accept_payload = _wait_for_terminal_screening(
                client,
                orchestrator_base_url=orchestrator_base_url,
                screening_id=accept_screening_id,
                headers=headers,
            )
            escalate_payload = _wait_for_terminal_screening(
                client,
                orchestrator_base_url=orchestrator_base_url,
                screening_id=escalate_screening_id,
                headers=headers,
            )
            reject_payload = _wait_for_terminal_screening(
                client,
                orchestrator_base_url=orchestrator_base_url,
                screening_id=reject_screening_id,
                headers=headers,
            )

            assert accept_payload["display_final_action"] == "ACCEPT"
            assert escalate_payload["display_final_action"] == "ESCALATE"
            assert reject_payload["display_final_action"] == "REJECT"

            _assert_screening_detail(
                page,
                orchestrator_base_url=orchestrator_base_url,
                screening_id=accept_screening_id,
                expected_action="ACCEPT",
            )
            _assert_screening_detail(
                page,
                orchestrator_base_url=orchestrator_base_url,
                screening_id=escalate_screening_id,
                expected_action="ESCALATE",
            )
            _assert_screening_detail(
                page,
                orchestrator_base_url=orchestrator_base_url,
                screening_id=reject_screening_id,
                expected_action="REJECT",
            )

            _update_preferences_via_ui(
                page,
                AGGRESSIVE_PREFS,
                client,
                orchestrator_base_url=orchestrator_base_url,
                headers=headers,
            )

            flipped_screening_id = _queue_screening_via_ui(
                page,
                orchestrator_base_url=orchestrator_base_url,
                job_id=escalate_job_id,
                candidate_id=escalate_candidate.candidate_id,
            )
            flipped_payload = _wait_for_terminal_screening(
                client,
                orchestrator_base_url=orchestrator_base_url,
                screening_id=flipped_screening_id,
                headers=headers,
            )

            assert flipped_payload["display_final_action"] == "ACCEPT"
            assert float(flipped_payload["final_score"]) > float(escalate_payload["final_score"])

            _assert_screening_detail(
                page,
                orchestrator_base_url=orchestrator_base_url,
                screening_id=flipped_screening_id,
                expected_action="ACCEPT",
            )

            context.close()
            browser.close()
