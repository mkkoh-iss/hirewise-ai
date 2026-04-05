"""
Playwright UI-only E2E test against the live DOKS deployment.

Creates 3 jobs, 3 candidates, and 3 screenings entirely through the browser UI.
Expects: 1 ACCEPT, 1 REJECT, 1 ESCALATE.

Usage:
    ORCHESTRATOR_URL=http://167.99.30.237 \
    .venv/bin/python -m pytest tests/e2e/test_doks_screening_ui.py -v --timeout=600
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import pytest


ORCHESTRATOR_URL = os.getenv("ORCHESTRATOR_URL", "http://167.99.30.237")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@hirewise.ai")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "HireWise2026!Secure")
SCREENING_TIMEOUT_S = 300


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


# ---------------------------------------------------------------------------
# Fixtures: crafted to hit the three decision outcomes
# ---------------------------------------------------------------------------

def _fixtures():
    ts = str(int(time.time()))

    accept_job = JobFixture(
        title=f"Senior Backend Engineer {ts}",
        description=(
            "Senior backend engineering role focused on Python/Django and cloud-native "
            "infrastructure. Must ship Python, Django, PostgreSQL, REST APIs, Docker, "
            "Kubernetes, AWS, and Redis in production. Celery is preferred."
        ),
        mandatory_skills="python, django, postgresql, rest apis, docker, kubernetes, aws, redis",
        preferred_skills="celery",
    )
    reject_job = JobFixture(
        title=f"Senior DevOps Engineer {ts}",
        description=(
            "Senior DevOps role focused on cloud infrastructure, automation, Kubernetes, "
            "Terraform, CI/CD, AWS, and Linux administration."
        ),
        mandatory_skills="kubernetes, terraform, ci/cd pipelines, aws, linux server administration, linux administration",
        preferred_skills="docker, jenkins, ansible, prometheus, grafana",
    )
    escalate_job = JobFixture(
        title=f"Data Engineer {ts}",
        description=(
            "Data Engineer role building data pipelines with cloud data warehouses. "
            "Must use Python, SQL, Spark or Airflow, cloud data warehouses "
            "(BigQuery, Redshift, or Snowflake), Docker, Kubernetes, and data "
            "pipeline development and maintenance."
        ),
        mandatory_skills=(
            "python, sql, spark or airflow, cloud data warehouses (bigquery, redshift, or snowflake), "
            "docker, kubernetes, data pipeline development and maintenance"
        ),
        preferred_skills="",
    )

    accept_candidate = CandidateFixture(
        candidate_id=f"doks_accept_{ts}",
        resume_text=(
            "Name: Avery Chen\n"
            "Backend Engineer at Acme Cloud since 2018, building and operating Python/Django "
            "backend services. Owns PostgreSQL schema design and query optimization, designs "
            "production REST APIs, and supports distributed systems using Docker, Kubernetes, "
            "Redis, AWS, and Celery. Also handles incident response and backend operational "
            "reliability.\n"
            "Education: Bachelor of Computer Science."
        ),
    )
    reject_candidate = CandidateFixture(
        candidate_id=f"doks_reject_{ts}",
        resume_text=(
            "Name: Jamie Lee\n"
            "Product designer and frontend specialist with 1 year of experience, focused on "
            "interface design, design systems, frontend implementation, accessibility evaluation, "
            "and user research. Hands-on capability in Figma, HTML, and CSS, with a profile "
            "oriented toward design-to-development collaboration rather than infrastructure or "
            "DevOps ownership.\n"
            "Education: Bachelor of Design."
        ),
    )
    escalate_candidate = CandidateFixture(
        candidate_id=f"doks_escalate_{ts}",
        resume_text=(
            "Name: Morgan Patel\n"
            "Data Engineer with 1.5 years of professional experience. Holds a BS in Computer "
            "Science. Proficient across the complete required stack: Python, SQL, Apache Spark, "
            "Apache Airflow, BigQuery, Docker, and Kubernetes. Also uses dbt for transformation "
            "and Kafka for event streaming. Contributed a merged pull request to the dbt-utils "
            "open-source project and owned a production pipeline processing 150M+ events per day "
            "at a startup.\n"
            "Experience: Data Engineer at StreamFlow Inc (Feb 2023 - Aug 2024) for 18 months, "
            "owning daily Airflow-orchestrated ETL pipelines ingesting 10+ sources into BigQuery, "
            "writing advanced SQL for downstream analytics tables, building Spark jobs on GCP "
            "Dataproc, containerizing services with Docker, and managing workloads on Kubernetes.\n"
            "Education: BS Computer Science, City University, 2022 (GPA 3.8)."
        ),
    )

    return (
        (accept_job, accept_candidate, "ACCEPT"),
        (reject_job, reject_candidate, "REJECT"),
        (escalate_job, escalate_candidate, "ESCALATE"),
    )


# ---------------------------------------------------------------------------
# UI helpers — all interaction goes through the browser
# ---------------------------------------------------------------------------

def _login(page) -> None:
    """Log in as admin via the UI login form."""
    page.goto(f"{ORCHESTRATOR_URL}/ui/login", wait_until="domcontentloaded")
    page.locator('input[name="email"]').fill(ADMIN_EMAIL)
    page.locator('input[name="password"]').fill(ADMIN_PASSWORD)
    page.locator('button[type="submit"]').click()
    page.wait_for_url(f"**/{ORCHESTRATOR_URL.split('://', 1)[-1]}/**", timeout=15_000)
    assert "/ui/login" not in page.url, f"Login failed — still on login page: {page.url}"
    print(f"  Logged in as {ADMIN_EMAIL}")


def _create_job(page, fixture: JobFixture) -> int:
    """Create a job via the admin UI and return the job ID."""
    page.goto(f"{ORCHESTRATOR_URL}/ui/admin/jobs", wait_until="domcontentloaded")
    form = page.locator('form[action="/ui/jobs"]').first
    form.locator('input[name="title"]').fill(fixture.title)
    form.locator('textarea[name="description"]').fill(fixture.description)
    form.locator('input[name="mandatory_skills"]').fill(fixture.mandatory_skills)
    form.locator('input[name="preferred_skills"]').fill(fixture.preferred_skills)
    form.get_by_role("button", name="Create Job").click()
    page.wait_for_url("**/ui/admin/jobs**", timeout=15_000)

    query = parse_qs(urlsplit(page.url).query)
    message = query.get("message", [""])[0]
    marker = "Created job #"
    assert marker in message, f"Unexpected redirect after job creation: {page.url}"
    job_id = int(message.split(marker, 1)[1].split()[0])
    print(f"  Created job #{job_id}: {fixture.title}")
    return job_id


def _create_candidate(page, fixture: CandidateFixture) -> str:
    """Create a candidate via the admin UI and return the candidate ID."""
    page.goto(f"{ORCHESTRATOR_URL}/ui/admin/candidates", wait_until="domcontentloaded")
    form = page.locator('form[action="/ui/candidates"]').first
    form.locator('input[name="candidate_id"]').fill(fixture.candidate_id)
    form.locator('textarea[name="resume_text"]').fill(fixture.resume_text)
    form.get_by_role("button", name="Create Candidate").click()
    page.wait_for_url("**/ui/admin/candidates**", timeout=15_000)

    query = parse_qs(urlsplit(page.url).query)
    assert query.get("message") == [f"Created candidate {fixture.candidate_id}"], (
        f"Unexpected redirect after candidate creation: {page.url}"
    )
    print(f"  Created candidate: {fixture.candidate_id}")
    return fixture.candidate_id


def _queue_screening(page, job_id: int, candidate_id: str) -> int:
    """Queue a screening via the admin UI and return the screening ID."""
    page.goto(f"{ORCHESTRATOR_URL}/ui/admin/screenings", wait_until="domcontentloaded")
    page.locator('select[name="job_id"]').select_option(str(job_id))
    page.locator("#candidate-ids-select").select_option([candidate_id])
    page.get_by_role("button", name="Queue Screening Jobs").click()
    page.wait_for_url("**/ui/admin/screenings**", timeout=15_000)

    query = parse_qs(urlsplit(page.url).query)
    message = query.get("message", [""])[0]
    assert message.startswith("Queued screening job #"), (
        f"Unexpected redirect after queuing screening: {page.url}"
    )
    screening_id = int(query["screening_id"][0])
    print(f"  Queued screening #{screening_id}: job={job_id} candidate={candidate_id}")
    return screening_id


def _wait_for_screening_decision(page, screening_id: int) -> str:
    """
    Poll the screening detail page until a terminal decision appears.
    Returns the decision text (ACCEPT, REJECT, or ESCALATE).
    """
    url = f"{ORCHESTRATOR_URL}/ui/admin/screenings/{screening_id}"
    deadline = time.time() + SCREENING_TIMEOUT_S

    while time.time() < deadline:
        page.goto(url, wait_until="domcontentloaded")

        # Read status from the first summary card
        status_card = page.locator(".summary-card").first
        status_text = (status_card.text_content() or "").upper()

        if "SUCCEEDED" in status_text or "FAILED" in status_text:
            # Read decision from the second summary card
            decision_card = page.locator(".summary-card").nth(1)
            decision_text = (decision_card.text_content() or "").upper()

            for action in ("ACCEPT", "REJECT", "ESCALATE"):
                if action in decision_text:
                    return action

            # If status is terminal but no clear action, return raw text for debugging
            return decision_text.strip()

        # Not done yet — wait before polling again
        page.wait_for_timeout(3_000)

    raise AssertionError(
        f"Screening #{screening_id} did not reach a terminal state within {SCREENING_TIMEOUT_S}s"
    )


# ---------------------------------------------------------------------------
# Test
# ---------------------------------------------------------------------------

@pytest.mark.e2e
def test_doks_three_screenings_accept_reject_escalate():
    """
    End-to-end UI test: create 3 jobs + 3 candidates + 3 screenings through
    the browser, then verify the outcomes are ACCEPT, REJECT, and ESCALATE.
    """
    from playwright.sync_api import sync_playwright

    cases = _fixtures()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()

        # -- Step 0: Log in --
        print("\n--- Logging in ---")
        _login(page)

        # -- Step 1: Create jobs --
        print("\n--- Creating jobs ---")
        job_ids = {}
        for job_fixture, _, expected in cases:
            job_ids[expected] = _create_job(page, job_fixture)

        # -- Step 2: Create candidates --
        print("\n--- Creating candidates ---")
        candidate_ids = {}
        for _, cand_fixture, expected in cases:
            candidate_ids[expected] = _create_candidate(page, cand_fixture)

        # -- Step 3: Queue screenings --
        print("\n--- Queuing screenings ---")
        screening_ids = {}
        for _, _, expected in cases:
            screening_ids[expected] = _queue_screening(
                page, job_ids[expected], candidate_ids[expected]
            )

        # -- Step 4: Wait for decisions --
        print("\n--- Waiting for screening decisions ---")
        results = {}
        for expected, sid in screening_ids.items():
            print(f"  Polling screening #{sid} (expecting {expected})...")
            decision = _wait_for_screening_decision(page, sid)
            results[expected] = decision
            print(f"  Screening #{sid} → {decision}")

        # -- Step 5: Assert outcomes --
        print("\n--- Results ---")
        for expected, actual in results.items():
            status = "PASS" if actual == expected else "FAIL"
            print(f"  [{status}] Expected {expected}, got {actual}")

        browser.close()

    assert results["ACCEPT"] == "ACCEPT", f"Expected ACCEPT, got {results['ACCEPT']}"
    assert results["REJECT"] == "REJECT", f"Expected REJECT, got {results['REJECT']}"
    assert results["ESCALATE"] == "ESCALATE", f"Expected ESCALATE, got {results['ESCALATE']}"
