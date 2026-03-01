"""UI pipeline step rendering tests."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from services.orchestrator import generation as generation_mod


def _ui_client(monkeypatch) -> TestClient:
    api_key = "u" * 24
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", api_key)
    return TestClient(orchestrator_app.app, headers={"X-API-Key": api_key})


def _render_ui_html(monkeypatch, tmp_path, enable_localization: bool, enable_skill_normalization: bool) -> str:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setenv("ENABLE_LOCALIZATION", "true" if enable_localization else "false")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "true" if enable_skill_normalization else "false")

    client = _ui_client(monkeypatch)
    response = client.get("/ui")
    assert response.status_code == 200
    return response.text


def test_ui_pipeline_includes_optional_steps(monkeypatch, tmp_path):
    html = _render_ui_html(monkeypatch, tmp_path, True, True)

    assert 'data-step="localization"' in html
    assert 'data-step="skill_normalization"' in html


def test_ui_pipeline_hides_disabled_steps(monkeypatch, tmp_path):
    html = _render_ui_html(monkeypatch, tmp_path, False, False)

    assert 'data-step="localization"' not in html
    assert 'data-step="skill_normalization"' not in html


def test_ui_live_status_elements_present(monkeypatch, tmp_path):
    html = _render_ui_html(monkeypatch, tmp_path, True, True)

    assert 'id="screening-status-text"' in html
    assert 'id="screening-stage-text"' in html
    assert 'id="screening-processing-text"' in html
    assert 'id="screening-target-text"' in html
    assert 'id="screening-elapsed-text"' in html
    assert 'id="screening-updated-text"' in html
    assert 'id="admin-workspace-config"' in html
    assert 'src="/static/admin_workspace.js"' in html
    assert "Step 5: Human Review Queue" in html


def test_ui_renders_lifecycle_controls_and_multi_candidate_form(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Lifecycle UI Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_ui_lifecycle", "text", "Resume")
    orchestrator_db.create_screening_job(job["id"], "cand_ui_lifecycle")

    client = _ui_client(monkeypatch)
    response = client.get("/ui")
    assert response.status_code == 200
    html = response.text

    assert 'action="/ui/screenings/archive"' in html
    assert 'action="/ui/screenings/delete"' in html
    assert 'name="candidate_ids"' in html
    assert 'id="candidate-ids-select"' in html
    assert 'id="candidate-selection-count"' in html
    assert "Selected: 0 candidates" in html
    assert 'name="job_ids"' in html
    assert 'id="job-ids-select"' in html
    assert 'id="job-selection-count"' in html
    assert "Selected: 0 jobs" in html
    assert "multiple" in html
    assert 'data-screening-stage' in html
    assert 'data-screening-final-action' in html
    assert 'data-screening-review-state' in html
    assert "Select details" in html
    assert 'data-screening-detail-button' in html
    assert 'data-screening-detail-id="' in html


def test_admin_jobs_and_candidates_pages_render_management_forms(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    orchestrator_db.create_job(
        title="UI Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_ui_page", "text", "Resume")

    client = _ui_client(monkeypatch)

    jobs_page = client.get("/ui/admin/jobs")
    assert jobs_page.status_code == 200
    jobs_html = jobs_page.text
    assert 'action="/ui/jobs"' in jobs_html
    assert 'action="/ui/jobs/edit"' in jobs_html
    assert 'action="/ui/jobs/archive"' in jobs_html
    assert 'action="/ui/jobs/delete"' in jobs_html
    assert 'id="policy-pill"' in jobs_html
    assert 'href="/ui/admin/constitution"' in jobs_html
    assert 'name="job_query"' in jobs_html
    assert 'name="job_skill"' in jobs_html
    assert 'name="job_date_from"' in jobs_html
    assert 'name="job_date_to"' in jobs_html
    assert 'name="job_sort_order"' in jobs_html
    assert 'id="jobs-live-count"' in jobs_html
    assert 'id="jobs-live-total"' in jobs_html
    assert '<details class="entity-details">' in jobs_html
    assert "<summary>Edit</summary>" in jobs_html
    assert "Job ID:</strong> #" in jobs_html
    assert re.search(r"\b\d{2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} (?:AM|PM)\b", jobs_html)
    assert 'data-loading-message="Generating fictional job with GPT-5..."' in jobs_html
    assert 'formaction="/ui/jobs/generate-bulk"' in jobs_html
    assert "Generate Fictional Job Bulk (Up to 100)" in jobs_html
    assert 'name="count"' in jobs_html
    assert 'name="title_prefix"' in jobs_html
    assert 'id="job-generation-jobs-root"' in jobs_html
    assert 'data-cancel-url="/ui/jobs/generation-jobs/cancel"' in jobs_html
    assert 'class="button-secondary button-clear-filters"' in jobs_html
    assert 'id="loading-overlay"' in jobs_html
    assert 'data-command-trigger' in jobs_html
    assert 'data-command-palette' in jobs_html
    assert 'class="shell-footer"' in jobs_html

    candidates_page = client.get("/ui/admin/candidates")
    assert candidates_page.status_code == 200
    candidates_html = candidates_page.text
    assert 'action="/ui/candidates"' in candidates_html
    assert 'action="/ui/candidates/upload"' in candidates_html
    assert 'action="/ui/candidates/archive"' in candidates_html
    assert 'action="/ui/candidates/purge"' in candidates_html
    assert 'action="/ui/candidates/edit"' in candidates_html
    assert 'name="candidate_query"' in candidates_html
    assert 'name="candidate_skill"' in candidates_html
    assert 'name="candidate_source"' in candidates_html
    assert 'name="candidate_date_from"' in candidates_html
    assert 'name="candidate_date_to"' in candidates_html
    assert 'name="candidate_sort_order"' in candidates_html
    assert 'id="candidates-live-count"' in candidates_html
    assert 'id="candidates-live-total"' in candidates_html
    assert '<details class="entity-details">' in candidates_html
    assert "<summary>Edit</summary>" in candidates_html
    assert "ID:</strong> cand_ui_page" in candidates_html
    assert '<select name="candidate_id" required>' in candidates_html
    assert 'option value="cand_ui_page"' in candidates_html
    assert "(cand_ui_page)" in candidates_html
    assert re.search(r"\b\d{2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} (?:AM|PM)\b", candidates_html)
    assert 'data-loading-message="Generating fictional resume with GPT-5..."' in candidates_html
    assert 'formaction="/ui/candidates/generate-resume-bulk"' in candidates_html
    assert "Generate Fictional Resume Bulk (Up to 100)" in candidates_html
    assert 'name="count"' in candidates_html
    assert 'name="candidate_id_prefix"' in candidates_html
    assert 'id="candidate-generation-jobs-root"' in candidates_html
    assert 'data-cancel-url="/ui/candidates/generation-jobs/cancel"' in candidates_html
    assert 'class="button-secondary button-clear-filters"' in candidates_html
    assert 'id="loading-overlay"' in candidates_html
    assert 'data-command-trigger' in candidates_html
    assert 'data-command-palette' in candidates_html
    assert 'class="shell-footer"' in candidates_html


def test_admin_ux_analytics_page_renders_filters_and_metrics(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/ux")
    assert response.status_code == 200
    html = response.text
    assert "UX Analytics" in html
    assert 'name="days"' in html
    assert 'name="route"' in html
    assert 'name="flow_id"' in html
    assert 'name="user_role"' in html
    assert 'name="steps"' in html
    assert "Funnel Conversion" in html
    assert "Friction Totals" in html
    assert "Top Paths" in html
    assert "Entry Point Inventory" in html
    assert "Event Totals" in html
    assert "Journey Audit Snapshot" in html
    assert "Role and Device Coverage" in html
    assert "Prioritized UX Backlog" in html


def test_admin_constitution_page_renders_metadata_and_active_nav(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _fake_get_json(url: str, **kwargs):  # noqa: ARG001
        if url.endswith("/constitution/versions"):
            return {
                "items": [
                    {
                        "version": "2.3.4",
                        "hash": "b" * 64,
                        "effective_at": "2026-02-23T00:00:00+00:00",
                        "created_at": "2026-02-22T00:00:00+00:00",
                        "approved_by": [{"name": "Admin A", "role": "ADMIN"}],
                    }
                ]
            }
        if url.endswith("/constitution/2.3.4/changelog"):
            return {"changelog": [{"id": "SCORING_GUARDRAIL", "summary": "Adjusted reject guardrail thresholds"}]}
        if url.endswith("/constitution/2.3.4/approval-record"):
            return {"approval_record": {"approvers": [{"name": "Admin A", "role": "ADMIN"}]}}
        if url.endswith("/constitution/2.3.4/compatibility"):
            return {"compatibility": {"supported_sse_versions": ["1.0.0"], "decision_summary_required": True}}
        if url.endswith("/constitution/2.3.4"):
            return {
                "version": "2.3.4",
                "hash": "b" * 64,
                "constitution": {
                    "name": "HireWise Constitution",
                    "decision_summary_required": True,
                    "rules": [{"id": "SCORING_GUARDRAIL", "severity": "HIGH"}],
                },
            }
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(orchestrator_app, "get_json", _fake_get_json)
    monkeypatch.setattr(
        orchestrator_app,
        "CONSTITUTION_VERSIONS_URL",
        "http://constitution-api:8101/constitution/versions",
    )

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/constitution")
    assert response.status_code == 200
    body = response.text
    assert "Constitution Authority" in body
    assert re.search(r'href="/ui/admin/constitution"[^>]*class="is-active"[^>]*>Constitution</a>', body)
    assert "v2.3.4" in body
    assert "SCORING_GUARDRAIL" in body
    assert "Adjusted reject guardrail thresholds" in body
    assert "Constitution Document" in body
    assert "HireWise Constitution" in body
    assert "Overview" in body
    assert "Rules" in body
    assert "Decision Summary Required: Yes" in body


def test_admin_constitution_page_falls_back_when_version_document_is_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _fake_get_json(url: str, **kwargs):  # noqa: ARG001
        if url.endswith("/constitution/versions"):
            return {
                "items": [
                    {
                        "version": "3.0.0",
                        "hash": "c" * 64,
                        "effective_at": "2026-02-23T00:00:00+00:00",
                        "created_at": "2026-02-23T00:00:00+00:00",
                        "approved_by": [{"name": "Admin B", "role": "ADMIN"}],
                    }
                ]
            }
        if url.endswith("/constitution/3.0.0/changelog"):
            return {"changelog": [{"id": "POLICY_PATCH", "summary": "Patch summary"}]}
        if url.endswith("/constitution/3.0.0/approval-record"):
            return {"approval_record": {"approvers": [{"name": "Admin B", "role": "ADMIN"}]}}
        if url.endswith("/constitution/3.0.0/compatibility"):
            return {"compatibility": {"supported_sse_versions": ["1.0.1"]}}
        if url.endswith("/constitution/3.0.0"):
            raise RuntimeError("versioned document unavailable")
        if url.endswith("/constitution/current"):
            return {
                "version": "3.0.0",
                "hash": "c" * 64,
                "constitution": {"name": "Fallback Constitution Payload"},
            }
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(orchestrator_app, "get_json", _fake_get_json)
    monkeypatch.setattr(
        orchestrator_app,
        "CONSTITUTION_VERSIONS_URL",
        "http://constitution-api:8101/constitution/versions",
    )
    monkeypatch.setattr(
        orchestrator_app,
        "CONSTITUTION_CURRENT_URL",
        "http://constitution-api:8101/constitution/current",
    )

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/constitution?version=3.0.0")
    assert response.status_code == 200
    body = response.text
    assert "Fallback Constitution Payload" in body
    assert "Showing /constitution/current fallback for version 3.0.0." in body
    assert "#constitution-document" in body


def test_ui_admin_section_pages_render_without_redirect_and_isolate_content(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)

    screenings = client.get("/ui/admin/screenings")
    assert screenings.status_code == 200
    assert not screenings.history
    assert re.search(r'href="/ui/admin/screenings"[^>]*class="is-active"[^>]*>Screenings</a>', screenings.text)
    assert "Step 3: Start Screening" in screenings.text
    assert "Step 5: Human Review Queue" not in screenings.text
    assert 'src="/static/admin_workspace.js"' in screenings.text
    assert 'id="policy-pill"' in screenings.text
    assert 'href="/ui/admin/constitution"' in screenings.text

    reviews = client.get("/ui/admin/reviews")
    assert reviews.status_code == 200
    assert not reviews.history
    assert re.search(r'href="/ui/admin/reviews"[^>]*class="is-active"[^>]*>Reviews</a>', reviews.text)
    assert "Step 5: Human Review Queue" in reviews.text
    assert "Step 3: Start Screening" not in reviews.text
    assert "pollSelectedScreening" not in reviews.text
    assert 'id="policy-pill"' in reviews.text
    assert "False-Negative Feedback Loop" in reviews.text
    assert 'action="/ui/reviews/false-negative-feedback"' in reviews.text
    assert 'name="requirement_skill"' in reviews.text
    assert 'name="candidate_skill"' in reviews.text
    assert 'href="/ui/admin/constitution"' in reviews.text


def test_login_and_candidate_pages_render_shell_navigation(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)

    login = client.get("/ui/login")
    assert login.status_code == 200
    assert "Quick Jump" in login.text
    assert 'data-command-palette' in login.text
    assert 'class="shell-footer"' in login.text

    candidate = client.get("/ui/candidate/jobs")
    assert candidate.status_code == 200
    assert "Candidate Portal" in candidate.text
    assert "Quick Jump" in candidate.text
    assert 'data-command-palette' in candidate.text
    assert 'class="shell-footer"' in candidate.text


def test_shell_quick_links_propagate_ui_variant_query(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)

    admin_jobs = client.get("/ui/admin/jobs?ui_variant=redesign")
    assert admin_jobs.status_code == 200
    assert 'href="/ui/admin/ux?ui_variant=redesign"' in admin_jobs.text
    assert 'id="policy-pill" href="/ui/admin/constitution?ui_variant=redesign"' in admin_jobs.text

    dashboard = client.get("/ui/admin?ui_variant=redesign")
    assert dashboard.status_code == 200
    assert 'href="/ui/admin/ux?ui_variant=redesign"' in dashboard.text
    assert 'href="/ui/admin/constitution?ui_variant=redesign"' in dashboard.text

    candidate = client.get("/ui/candidate/jobs?ui_variant=redesign")
    assert candidate.status_code == 200
    assert 'href="/ui/candidate/jobs?ui_variant=redesign"' in candidate.text
    assert 'href="/ui/login?ui_variant=redesign"' in candidate.text

    login = client.get("/ui/login?ui_variant=redesign")
    assert login.status_code == 200
    assert 'href="/ui/candidate/jobs?ui_variant=redesign"' in login.text
    assert 'href="/ui/admin?ui_variant=redesign"' in login.text


def test_ui_admin_screenings_pagination_links_stay_on_section_route(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Pagination Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_screening_a", "text", "Resume A")
    orchestrator_db.create_candidate("cand_screening_b", "text", "Resume B")
    orchestrator_db.create_screening_job(job["id"], "cand_screening_a")
    orchestrator_db.create_screening_job(job["id"], "cand_screening_b")

    client = _ui_client(monkeypatch)
    first_page = client.get("/ui/admin/screenings?screening_page=1&screening_page_size=1")
    assert first_page.status_code == 200
    first_next = re.search(r'id="screening-next-link"[^>]*href="([^"]+)"', first_page.text)
    assert first_next is not None
    assert first_next.group(1).startswith("/ui/admin/screenings?")

    second_page = client.get("/ui/admin/screenings?screening_page=2&screening_page_size=1")
    assert second_page.status_code == 200
    second_prev = re.search(r'id="screening-prev-link"[^>]*href="([^"]+)"', second_page.text)
    assert second_prev is not None
    assert second_prev.group(1).startswith("/ui/admin/screenings?")


def test_ui_admin_screening_detail_route_selects_requested_screening(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Detail Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_detail_a", "text", "Resume A")
    orchestrator_db.create_candidate("cand_detail_b", "text", "Resume B")
    screening_a = orchestrator_db.create_screening_job(job["id"], "cand_detail_a")
    orchestrator_db.create_screening_job(job["id"], "cand_detail_b")

    client = _ui_client(monkeypatch)
    response = client.get(f"/ui/admin/screenings/{int(screening_a['id'])}")
    assert response.status_code == 200
    body = response.text
    assert f'data-selected-screening-id="{int(screening_a["id"])}"' in body
    assert 'src="/static/admin_workspace.js"' in body
    assert "data-screening-detail-button" in body
    alias = client.get(f"/ui/screenings/{int(screening_a['id'])}")
    assert alias.status_code == 200
    assert f'data-selected-screening-id="{int(screening_a["id"])}"' in alias.text


def test_ui_screenings_post_actions_preserve_screenings_page_mode(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Archive Mode Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_archive_mode", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_archive_mode")

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/screenings")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/screenings/archive",
        data={
            "csrf_token": csrf_token,
            "screening_id": screening["id"],
            "ui_page_mode": "screenings",
        },
    )
    assert response.status_code == 200
    assert "Step 3: Start Screening" in response.text
    assert "Step 5: Human Review Queue" not in response.text
    assert 'name="ui_page_mode" value="screenings"' in response.text


def test_ui_existing_job_edit_updates_record(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Original Job Title",
        description="Original description",
        mandatory_skills=["Python"],
        preferred_skills=["Docker"],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": ["Docker"]},
    )

    async def _fake_post_json(url, payload):  # noqa: ANN001
        assert url == orchestrator_app.JOB_REQUIREMENT_URL
        return {
            "structured_job_requirements": {
                "mandatory_skills": payload.get("mandatory_skills", []),
                "preferred_skills": payload.get("preferred_skills", []),
            }
        }

    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/jobs")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    update = client.post(
        "/ui/jobs/edit",
        data={
            "csrf_token": csrf_token,
            "job_id": str(job["id"]),
            "title": "Updated Job Title",
            "description": "Updated job description body",
            "mandatory_skills": "Python, FastAPI",
            "preferred_skills": "Docker, Terraform",
        },
    )
    assert update.status_code == 200
    assert f"Updated job #{job['id']}." in update.text
    assert "Updated Job Title" in update.text

    updated_job = orchestrator_db.get_job(job["id"])
    assert updated_job is not None
    assert updated_job["title"] == "Updated Job Title"
    assert updated_job["description"] == "Updated job description body"
    assert updated_job["mandatory_skills"] == ["Python", "FastAPI"]
    assert updated_job["preferred_skills"] == ["Docker", "Terraform"]


def test_ui_jobs_filtering_system_filters_results(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    orchestrator_db.create_job(
        title="Data Platform Engineer",
        description="Build warehouse and ETL systems",
        mandatory_skills=["SQL", "Python"],
        preferred_skills=["Airflow"],
        structured_requirements={"mandatory_skills": ["SQL", "Python"], "preferred_skills": ["Airflow"]},
    )
    orchestrator_db.create_job(
        title="Frontend UI Engineer",
        description="Build React interfaces",
        mandatory_skills=["JavaScript", "React"],
        preferred_skills=["CSS"],
        structured_requirements={"mandatory_skills": ["JavaScript", "React"], "preferred_skills": ["CSS"]},
    )

    client = _ui_client(monkeypatch)

    by_query = client.get("/ui/admin/jobs?job_query=Data")
    assert by_query.status_code == 200
    assert "Data Platform Engineer" in by_query.text
    assert "Frontend UI Engineer" not in by_query.text

    by_skill = client.get("/ui/admin/jobs?job_skill=React")
    assert by_skill.status_code == 200
    assert "Frontend UI Engineer" in by_skill.text
    assert "Data Platform Engineer" not in by_skill.text

    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
    future_filter = client.get(f"/ui/admin/jobs?job_date_from={tomorrow}")
    assert future_filter.status_code == 200
    assert "No jobs match current filters." in future_filter.text


def test_ui_candidates_filtering_system_filters_results(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    orchestrator_db.create_candidate("cand_alpha", "generated", "Alex Tan\nSkills\nPython, SQL, FastAPI")
    orchestrator_db.create_candidate("cand_bravo", "text", "Bianca Lee\nSkills\nReact, TypeScript")

    client = _ui_client(monkeypatch)

    by_query = client.get("/ui/admin/candidates?candidate_query=Alex")
    assert by_query.status_code == 200
    assert "cand_alpha" in by_query.text
    assert "ID:</strong> cand_bravo" not in by_query.text

    by_skill = client.get("/ui/admin/candidates?candidate_skill=TypeScript")
    assert by_skill.status_code == 200
    assert "cand_bravo" in by_skill.text
    assert "ID:</strong> cand_alpha" not in by_skill.text

    by_source = client.get("/ui/admin/candidates?candidate_source=generated")
    assert by_source.status_code == 200
    assert "cand_alpha" in by_source.text
    assert "ID:</strong> cand_bravo" not in by_source.text

    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
    future_filter = client.get(f"/ui/admin/candidates?candidate_date_from={tomorrow}")
    assert future_filter.status_code == 200
    assert "No candidates match current filters." in future_filter.text


def test_ui_datetime_format_is_singapore_time_and_uppercase_meridiem():
    utc_value = "2026-02-20T00:05:06+00:00"
    assert orchestrator_app._format_ui_datetime(utc_value) == "20 Feb 2026 08:05:06 AM"

    zulu_value = "2026-02-20T15:30:45Z"
    assert orchestrator_app._format_ui_datetime(zulu_value) == "20 Feb 2026 11:30:45 PM"


def test_ui_api_docs_sections_collapsed_by_default(monkeypatch, tmp_path):
    html = _render_ui_html(monkeypatch, tmp_path, True, True)

    assert '<details class="docs-details">' in html
    assert "<summary>API Quickstart</summary>" in html
    assert "<summary>API Examples</summary>" in html
    assert '<details class="docs-details" open>' not in html


def test_ui_review_resolve_requires_valid_csrf(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_ui_review", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_ui_review")
    screening_result = {
        "candidate_id": "cand_ui_review",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 70.0,
        "explanation": "Needs review",
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-ui-review",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None

    client = _ui_client(monkeypatch)
    response = client.post(
        "/ui/reviews/resolve",
        data={
            "csrf_token": "invalid-token",
            "review_id": review["id"],
            "reviewer_action": "ACCEPT",
            "reviewer_id": "reviewer_ui",
            "reviewer_notes": "Approved",
            "ui_page_mode": "reviews",
        },
    )
    assert response.status_code == 200
    assert 'action="/ui/reviews/approve-level-1"' in response.text
    assert 'action="/ui/reviews/approve-level-2"' in response.text
    assert "Invalid CSRF token" in response.text
    assert "Step 5: Human Review Queue" in response.text
    assert "Step 3: Start Screening" not in response.text


def test_ui_generate_job_prefills_step_one_form(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    async def _fake_generate_job(max_description_chars: int):  # noqa: ARG001
        return generation_mod.GeneratedJobDraft(
            title="Principal Backend Engineer",
            description="Design resilient APIs and mentor the backend team.",
            mandatory_skills=["Python", "FastAPI", "Distributed Systems"],
            preferred_skills=["Kubernetes", "Terraform"],
        )

    monkeypatch.setattr(orchestrator_app, "generate_job_draft", _fake_generate_job)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/jobs")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/jobs/generate",
        data={"csrf_token": csrf_token},
    )
    assert response.status_code == 200
    assert "Generated fictional job draft." in response.text
    assert "Principal Backend Engineer" in response.text
    assert "Design resilient APIs and mentor the backend team." in response.text
    assert "Python, FastAPI, Distributed Systems" in response.text
    assert "Kubernetes, Terraform" in response.text


def test_ui_generate_resume_prefills_step_two_form(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    async def _fake_generate_candidates(request, max_resume_chars):  # noqa: ANN001, ARG001
        return [
            generation_mod.GeneratedCandidate(
                candidate_name="Taylor Brooks",
                role_target=request.role_target,
                location=request.location,
                experience_years=4.0,
                skills=["SQL", "Python"],
                resume_text="Fictional resume body for UI draft testing.",
            )
        ]

    monkeypatch.setattr(orchestrator_app, "generate_candidates", _fake_generate_candidates)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates/generate-resume",
        data={"csrf_token": csrf_token, "candidate_id": "cand_ui_test"},
    )
    assert response.status_code == 200
    assert "Generated fictional candidate resume draft." in response.text
    assert 'value="cand_ui_test"' in response.text
    assert "Fictional resume body for UI draft testing." in response.text


def test_ui_generate_resume_rate_limited(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setenv("RATE_LIMIT_UI_FICTIONAL_RESUME_GENERATE", "1/minute")
    orchestrator_db.init_db()
    orchestrator_app.limiter.reset()

    async def _fake_generate_candidates(request, max_resume_chars):  # noqa: ANN001, ARG001
        return [
            generation_mod.GeneratedCandidate(
                candidate_name="Rate Limit Persona",
                role_target=request.role_target,
                location=request.location,
                experience_years=3.0,
                skills=["Python"],
                resume_text="Rate limit fictional resume body.",
            )
        ]

    monkeypatch.setattr(orchestrator_app, "generate_candidates", _fake_generate_candidates)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    first = client.post(
        "/ui/candidates/generate-resume",
        data={"csrf_token": csrf_token, "candidate_id": "cand_limit"},
    )
    assert first.status_code == 200
    assert "Generated fictional candidate resume draft." in first.text

    second = client.post(
        "/ui/candidates/generate-resume",
        data={"csrf_token": csrf_token, "candidate_id": "cand_limit_2"},
    )
    assert second.status_code == 429


def test_ui_bulk_generate_candidates_queues_background_job(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()
    orchestrator_app.limiter.reset()

    class _DummyQueue:
        def __init__(self) -> None:
            self.enqueued: list[tuple[object, tuple[object, ...]]] = []

        def enqueue(self, func, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            self.enqueued.append((func, args))

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_candidate_generation_queue", lambda: dummy_queue)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates/generate-bulk",
        data={
            "csrf_token": csrf_token,
            "role_target": "Data Analyst",
            "seniority": "mid",
            "experience_years": "4",
            "skills": "SQL,Python",
            "location": "Remote",
            "count": "25",
            "candidate_id_prefix": "cand_bulk",
            "generation_mode": "bulk_async",
        },
    )
    assert response.status_code == 200
    assert "Queued bulk fictional resume generation job #" in response.text
    assert len(dummy_queue.enqueued) == 1

    jobs = orchestrator_db.list_candidate_generation_jobs(limit=5)
    assert len(jobs) == 1
    assert jobs[0]["status"] == "QUEUED"
    assert jobs[0]["requested_count"] == 25
    queued_job_id = int(dummy_queue.enqueued[0][1][0])
    assert queued_job_id == int(jobs[0]["id"])


def test_ui_bulk_generate_fictional_resume_queues_background_job(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()
    orchestrator_app.limiter.reset()

    class _DummyQueue:
        def __init__(self) -> None:
            self.enqueued: list[tuple[object, tuple[object, ...]]] = []

        def enqueue(self, func, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            self.enqueued.append((func, args))

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_candidate_generation_queue", lambda: dummy_queue)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates/generate-resume-bulk",
        data={
            "csrf_token": csrf_token,
            "count": "25",
            "candidate_id_prefix": "cand_resume_bulk",
        },
    )
    assert response.status_code == 200
    assert "Queued bulk fictional resume generation job #" in response.text
    assert len(dummy_queue.enqueued) == 1

    jobs = orchestrator_db.list_candidate_generation_jobs(limit=5)
    assert len(jobs) == 1
    assert jobs[0]["status"] == "QUEUED"
    assert jobs[0]["requested_count"] == 25
    assert jobs[0]["role_target"] == "Product Data Analyst"
    assert jobs[0]["seniority"] == "mid"
    assert jobs[0]["location"] == "Remote"


def test_ui_bulk_generate_fictional_jobs_queues_background_job(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()
    orchestrator_app.limiter.reset()

    class _DummyQueue:
        def __init__(self) -> None:
            self.enqueued: list[tuple[object, tuple[object, ...]]] = []

        def enqueue(self, func, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            self.enqueued.append((func, args))

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_candidate_generation_queue", lambda: dummy_queue)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/jobs")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/jobs/generate-bulk",
        data={
            "csrf_token": csrf_token,
            "count": "25",
            "title_prefix": "Fictional",
        },
    )
    assert response.status_code == 200
    assert "Queued bulk fictional job generation job #" in response.text
    assert len(dummy_queue.enqueued) == 1

    jobs = orchestrator_db.list_job_generation_jobs(limit=5)
    assert len(jobs) == 1
    assert jobs[0]["status"] == "QUEUED"
    assert jobs[0]["requested_count"] == 25
    assert jobs[0]["title_prefix"] == "Fictional"
    queued_job_id = int(dummy_queue.enqueued[0][1][0])
    assert queued_job_id == int(jobs[0]["id"])


def test_ui_cancel_bulk_fictional_job_generation(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job_generation_job(
        requested_count=5,
        title_prefix="Cancel me",
    )
    assert orchestrator_db.set_job_generation_job_running(int(job["id"])) is True

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/jobs")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/jobs/generation-jobs/cancel",
        data={"csrf_token": csrf_token, "job_id": str(job["id"])},
    )
    assert response.status_code == 200
    assert f"Cancelled bulk fictional job generation job #{int(job['id'])}." in response.text

    updated = orchestrator_db.get_job_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "CANCELLED"


def test_ui_bulk_generate_candidates_rate_limited(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setenv("RATE_LIMIT_UI_BULK_GENERATE", "1/minute")
    orchestrator_db.init_db()
    orchestrator_app.limiter.reset()

    class _DummyQueue:
        def __init__(self) -> None:
            self.enqueued: list[tuple[object, tuple[object, ...]]] = []

        def enqueue(self, func, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            self.enqueued.append((func, args))

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_candidate_generation_queue", lambda: dummy_queue)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    payload = {
        "csrf_token": csrf_token,
        "role_target": "Data Analyst",
        "seniority": "mid",
        "experience_years": "4",
        "skills": "SQL,Python",
        "location": "Remote",
        "count": "25",
        "candidate_id_prefix": "cand_bulk",
        "generation_mode": "bulk_async",
    }
    first = client.post("/ui/candidates/generate-bulk", data=payload)
    assert first.status_code == 200

    second = client.post("/ui/candidates/generate-bulk", data=payload)
    assert second.status_code == 429
    assert len(dummy_queue.enqueued) == 1


def test_ui_cancel_bulk_generation_job(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_candidate_generation_job(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=3.0,
        skills=["SQL", "Python"],
        location="Remote",
        requested_count=10,
        candidate_id_prefix="cand_cancel",
    )
    assert orchestrator_db.set_candidate_generation_job_running(int(job["id"])) is True

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates/generation-jobs/cancel",
        data={
            "csrf_token": csrf_token,
            "job_id": str(job["id"]),
        },
    )
    assert response.status_code == 200
    assert f"Cancelled bulk fictional resume generation job #{int(job['id'])}." in response.text
    updated = orchestrator_db.get_candidate_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "CANCELLED"


def test_ui_sync_generate_candidates_rejects_count_over_ten(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates/generate",
        data={
            "csrf_token": csrf_token,
            "role_target": "Data Analyst",
            "seniority": "mid",
            "experience_years": "4",
            "skills": "SQL,Python",
            "location": "Remote",
            "count": "25",
            "candidate_id_prefix": "cand_sync",
            "generation_mode": "sync",
        },
    )
    assert response.status_code == 200
    assert (
        "Synchronous generation supports up to 10. Use Generate Bulk Async (Up to 100) for larger runs."
        in response.text
    )


def test_ui_admin_resume_upload_creates_candidate_with_ai_summary(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    monkeypatch.setattr(orchestrator_app, "extract_text_from_upload", lambda upload: "Raw resume upload text")

    async def _fake_summarize_resume_text_for_storage(
        extracted_resume_text: str,
        max_resume_chars: int,  # noqa: ARG001
    ) -> str:
        assert extracted_resume_text == "Raw resume upload text"
        return "Summarized upload resume text"

    monkeypatch.setattr(
        orchestrator_app,
        "summarize_resume_text_for_storage",
        _fake_summarize_resume_text_for_storage,
    )

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates/upload",
        data={"csrf_token": csrf_token},
        files={"resume_file": ("resume.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert response.status_code == 200
    assert "Uploaded resume and created candidate" in response.text
    assert "Summarized upload resume text" in response.text
    assert '<textarea name="resume_text" rows="6">Summarized upload resume text</textarea>' in response.text

    created_candidates = orchestrator_db.list_candidates_paginated(1, 10)
    assert len(created_candidates) == 1
    assert created_candidates[0]["source_type"] == "admin_upload_ai_summary"
    assert created_candidates[0]["extracted_text"] == "Summarized upload resume text"


def test_ui_candidate_resume_upload_updates_profile_with_ai_summary(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    monkeypatch.setattr(orchestrator_app, "extract_text_from_upload", lambda upload: "Raw candidate upload text")

    async def _fake_summarize_resume_text_for_storage(
        extracted_resume_text: str,
        max_resume_chars: int,  # noqa: ARG001
    ) -> str:
        assert extracted_resume_text == "Raw candidate upload text"
        return "Candidate summarized resume text"

    monkeypatch.setattr(
        orchestrator_app,
        "summarize_resume_text_for_storage",
        _fake_summarize_resume_text_for_storage,
    )

    client = _ui_client(monkeypatch)
    load = client.get("/ui/candidate")
    assert load.status_code == 200
    assert 'action="/ui/candidate/upload"' in load.text
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidate/upload",
        data={"csrf_token": csrf_token},
        files={"resume_file": ("resume.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert response.status_code == 200
    assert "Uploaded resume and updated profile" in response.text
    assert "Candidate summarized resume text" in response.text
    assert (
        '<textarea name="resume_text" rows="8" maxlength="50000" '
        'placeholder="Paste resume text for auto-review">Candidate summarized resume text</textarea>'
    ) in response.text

    candidates = orchestrator_db.list_candidates_paginated(1, 10)
    assert len(candidates) == 1
    assert candidates[0]["source_type"] == "candidate_upload_ai_summary"
    assert candidates[0]["extracted_text"] == "Candidate summarized resume text"


def test_ui_admin_resume_upload_falls_back_to_raw_text_when_openai_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    monkeypatch.setattr(orchestrator_app, "extract_text_from_upload", lambda upload: "Raw admin fallback upload text")

    async def _openai_unavailable(*args, **kwargs):  # noqa: ANN002, ANN003, ARG001
        raise generation_mod.GenerationError("OPENAI_NOT_CONFIGURED", "no key")

    monkeypatch.setattr(
        orchestrator_app,
        "summarize_resume_text_for_storage",
        _openai_unavailable,
    )

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates/upload",
        data={"csrf_token": csrf_token},
        files={"resume_file": ("resume.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert response.status_code == 200
    assert "Uploaded resume and created candidate" in response.text
    assert "Raw admin fallback upload text" in response.text

    candidates = orchestrator_db.list_candidates_paginated(1, 10)
    assert len(candidates) == 1
    assert candidates[0]["source_type"] == "admin_upload_ai_summary"
    assert candidates[0]["extracted_text"] == "Raw admin fallback upload text"


def test_ui_candidate_resume_upload_falls_back_to_raw_text_when_openai_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    monkeypatch.setattr(orchestrator_app, "extract_text_from_upload", lambda upload: "Raw candidate fallback upload text")

    async def _openai_unavailable(*args, **kwargs):  # noqa: ANN002, ANN003, ARG001
        raise generation_mod.GenerationError("OPENAI_NOT_CONFIGURED", "no key")

    monkeypatch.setattr(
        orchestrator_app,
        "summarize_resume_text_for_storage",
        _openai_unavailable,
    )

    client = _ui_client(monkeypatch)
    load = client.get("/ui/candidate")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidate/upload",
        data={"csrf_token": csrf_token},
        files={"resume_file": ("resume.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert response.status_code == 200
    assert "Uploaded resume and updated profile" in response.text
    assert "Raw candidate fallback upload text" in response.text

    candidates = orchestrator_db.list_candidates_paginated(1, 10)
    assert len(candidates) == 1
    assert candidates[0]["source_type"] == "candidate_upload_ai_summary"
    assert candidates[0]["extracted_text"] == "Raw candidate fallback upload text"


def test_ui_admin_candidate_preview_shows_full_text_without_truncation(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    long_text = "Section " + ("A" * 1600)
    orchestrator_db.create_candidate("cand_full_preview", "text", long_text)

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/candidates")
    assert response.status_code == 200
    assert long_text in response.text
    assert "[truncated for UI preview]" not in response.text


def test_ui_admin_edit_candidate_file_upload_prefills_textarea_with_summary(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()
    orchestrator_db.create_candidate("cand_edit_upload", "text", "Old resume text")

    monkeypatch.setattr(orchestrator_app, "extract_text_from_upload", lambda upload: "Raw updated upload text")

    async def _fake_summarize_resume_text_for_storage(
        extracted_resume_text: str,
        max_resume_chars: int,  # noqa: ARG001
    ) -> str:
        assert extracted_resume_text == "Raw updated upload text"
        return "Updated candidate summary text"

    monkeypatch.setattr(
        orchestrator_app,
        "summarize_resume_text_for_storage",
        _fake_summarize_resume_text_for_storage,
    )

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates/edit",
        data={"csrf_token": csrf_token, "candidate_id": "cand_edit_upload"},
        files={"resume_file": ("resume.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert response.status_code == 200
    assert "Updated candidate cand_edit_upload." in response.text
    assert '<textarea name="resume_text" rows="6">Updated candidate summary text</textarea>' in response.text

    candidate = orchestrator_db.get_candidate("cand_edit_upload")
    assert candidate is not None
    assert candidate["source_type"] == "file_ai_summary"
    assert candidate["extracted_text"] == "Updated candidate summary text"


def test_ui_generate_resume_invalid_response_warning_is_specific(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    async def _fake_generate_candidates(request, max_resume_chars):  # noqa: ANN001, ARG001
        raise generation_mod.GenerationError(
            "OPENAI_INVALID_RESPONSE",
            "invalid payload",
            detail="not_json",
        )

    monkeypatch.setattr(orchestrator_app, "generate_candidates", _fake_generate_candidates)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates/generate-resume",
        data={"csrf_token": csrf_token, "candidate_id": "cand_ui_invalid"},
    )
    assert response.status_code == 200
    assert "GPT generation returned non-JSON content; loaded a local fictional resume template." in response.text
    assert "GPT generation was unavailable; loaded a local fictional resume template." not in response.text


def test_ui_candidate_per_job_decision_controls_visible_when_enabled(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app, "CANDIDATE_PER_JOB_AI_DECISION_ENABLED", True)
    orchestrator_db.init_db()

    orchestrator_db.create_job(
        title="Python Engineer",
        description="Desc",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": []},
    )
    orchestrator_db.create_job(
        title="Data Analyst",
        description="Desc",
        mandatory_skills=["SQL"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["SQL"], "preferred_skills": []},
    )

    client = _ui_client(monkeypatch)
    candidate_health = client.get("/api/candidate/health")
    assert candidate_health.status_code == 200
    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Python backend engineer with API experience"},
    )
    assert auto_run.status_code == 200

    response = client.get("/ui/candidate")
    assert response.status_code == 200
    html = response.text
    assert 'action="/ui/candidate/auto-review/decision-per-job"' in html
    assert 'name="selection_job_id"' in html
    assert 'name="selection_decision"' in html
    assert 'id="per-job-selection-summary"' in html


def test_ui_candidate_per_job_decision_submit_succeeds(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app, "CANDIDATE_PER_JOB_AI_DECISION_ENABLED", True)
    orchestrator_db.init_db()

    first_job = orchestrator_db.create_job(
        title="Python Engineer",
        description="Desc",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": []},
    )
    second_job = orchestrator_db.create_job(
        title="Data Analyst",
        description="Desc",
        mandatory_skills=["SQL"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["SQL"], "preferred_skills": []},
    )

    client = _ui_client(monkeypatch)
    client.get("/api/candidate/health")
    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Python backend engineer with API experience"},
    )
    assert auto_run.status_code == 200
    run_id = int(auto_run.json()["run_id"])

    load = client.get("/ui/candidate")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    submit = client.post(
        "/ui/candidate/auto-review/decision-per-job",
        data={
            "csrf_token": csrf_token,
            "run_id": str(run_id),
            "selection_job_id": [str(first_job["id"]), str(second_job["id"])],
            "selection_decision": ["APPLY", "SKIP"],
            "require_complete_selection": "true",
        },
    )
    assert submit.status_code == 200
    assert "Per-job auto-review run #" in submit.text
    assert "Created 1 application(s)." in submit.text


def test_ui_candidate_per_job_decision_hidden_and_blocked_when_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app, "CANDIDATE_PER_JOB_AI_DECISION_ENABLED", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Python Engineer",
        description="Desc",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": []},
    )

    client = _ui_client(monkeypatch)
    client.get("/api/candidate/health")
    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Python backend engineer with API experience"},
    )
    assert auto_run.status_code == 200
    run_id = int(auto_run.json()["run_id"])

    load = client.get("/ui/candidate")
    assert load.status_code == 200
    assert 'action="/ui/candidate/auto-review/decision-per-job"' not in load.text
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    blocked = client.post(
        "/ui/candidate/auto-review/decision-per-job",
        data={
            "csrf_token": csrf_token,
            "run_id": str(run_id),
            "selection_job_id": [str(job["id"])],
            "selection_decision": ["APPLY"],
            "require_complete_selection": "true",
        },
    )
    assert blocked.status_code == 200
    assert "Per-job auto-review decisions are disabled." in blocked.text


def test_admin_workspace_templates_delegate_to_shared_index_file():
    templates_root = Path(__file__).resolve().parents[1] / "services" / "orchestrator" / "templates"
    screenings_template = (templates_root / "admin_screenings.html").read_text(encoding="utf-8").strip()
    reviews_template = (templates_root / "admin_reviews.html").read_text(encoding="utf-8").strip()

    assert screenings_template == '{% extends "index.html" %}'
    assert reviews_template == '{% extends "index.html" %}'


def test_ui_workspace_uses_static_modules_not_large_inline_scripts(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)

    for route in ("/ui", "/ui/admin/screenings", "/ui/admin/reviews"):
        response = client.get(route)
        assert response.status_code == 200
        html = response.text
        assert 'src="/static/admin_workspace.js"' in html
        assert 'src="/static/policy_pill.js"' in html
        assert 'id="admin-workspace-config"' in html
        assert "const statusRoot = document.getElementById(" not in html
        assert "pollSelectedScreening" not in html


def test_stylesheet_includes_design_tokens_and_reduced_motion_rule():
    css_path = Path(__file__).resolve().parents[1] / "services" / "orchestrator" / "static" / "style.css"
    css = css_path.read_text(encoding="utf-8")

    assert "--font-sans:" in css
    assert "--space-1:" in css
    assert "--radius-md:" in css
    assert "--motion-fast:" in css
    assert "@media (prefers-reduced-motion: reduce)" in css


def test_shell_navigation_clears_active_descendant_when_filter_has_no_matches():
    js_path = Path(__file__).resolve().parents[1] / "services" / "orchestrator" / "static" / "shell_navigation.js"
    script = js_path.read_text(encoding="utf-8")

    assert re.search(
        r"if \(!items\.length\)\s*\{\s*selectedIndex = -1;\s*searchInput\.removeAttribute\(\"aria-activedescendant\"\);\s*return;\s*\}",
        script,
        flags=re.MULTILINE,
    )


def test_ui_pages_expose_basic_accessibility_landmarks(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)
    routes = (
        "/ui",
        "/ui/admin/jobs",
        "/ui/admin/candidates",
        "/ui/admin/ux",
        "/ui/admin/constitution",
        "/ui/candidate/jobs",
        "/ui/login",
    )
    for route in routes:
        response = client.get(route)
        assert response.status_code == 200
        html = response.text
        assert '<a href="#main-content" class="skip-link">Skip to main content</a>' in html
        assert 'id="main-content"' in html
        assert "<h1>" in html


def test_ui_templates_use_shared_base_shell_and_macros():
    templates_root = Path(__file__).resolve().parents[1] / "services" / "orchestrator" / "templates"
    migrated_templates = (
        "index.html",
        "admin_jobs.html",
        "admin_candidates.html",
        "admin_constitution.html",
        "admin_ux_analytics.html",
        "candidate.html",
        "login.html",
    )
    for name in migrated_templates:
        template = (templates_root / name).read_text(encoding="utf-8")
        assert '{% extends "_base_shell.html" %}' in template
        assert "render_shell_header" in template


def test_navigation_links_mark_current_page_for_accessibility(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    jobs = client.get("/ui/admin/jobs")
    assert jobs.status_code == 200
    assert re.search(r'href="/ui/admin/jobs"[^>]*aria-current="page"', jobs.text)

    candidates = client.get("/ui/admin/candidates")
    assert candidates.status_code == 200
    assert re.search(r'href="/ui/admin/candidates"[^>]*aria-current="page"', candidates.text)

    constitution = client.get("/ui/admin/constitution")
    assert constitution.status_code == 200
    assert re.search(r'href="/ui/admin/constitution"[^>]*aria-current="page"', constitution.text)

    ux = client.get("/ui/admin/ux")
    assert ux.status_code == 200
    assert re.search(r'href="/ui/admin/ux"[^>]*aria-current="page"', ux.text)

    candidate = client.get("/ui/candidate/jobs")
    assert candidate.status_code == 200
    assert re.search(r'href="/ui/candidate/jobs"[^>]*aria-current="page"', candidate.text)


def test_ui_empty_states_expose_next_actions_and_state_ids(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)

    jobs = client.get("/ui/admin/jobs")
    assert jobs.status_code == 200
    assert 'data-empty-state-id="jobs_empty"' in jobs.text
    assert "Create First Job" in jobs.text

    jobs_filtered = client.get("/ui/admin/jobs?job_query=missing")
    assert jobs_filtered.status_code == 200
    assert 'data-empty-state-id="jobs_filter_empty"' in jobs_filtered.text
    assert "No jobs match current filters." in jobs_filtered.text

    candidates = client.get("/ui/admin/candidates")
    assert candidates.status_code == 200
    assert 'data-empty-state-id="candidates_empty"' in candidates.text
    assert "Create First Candidate" in candidates.text

    candidate_portal = client.get("/ui/candidate/jobs")
    assert candidate_portal.status_code == 200
    assert 'data-empty-state-id="candidate_jobs_empty"' in candidate_portal.text
    assert "No open jobs available" in candidate_portal.text

    dashboard = client.get("/ui/admin")
    assert dashboard.status_code == 200
    assert 'data-empty-state-id="screenings_empty"' in dashboard.text
    assert 'data-empty-state-id="reviews_empty"' in dashboard.text


def test_candidate_portal_page_uses_static_interaction_module(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)
    response = client.get("/ui/candidate/jobs")
    assert response.status_code == 200
    html = response.text

    assert 'src="/static/candidate_portal.js"' in html
    assert "querySelectorAll(\"select[data-per-job-selection]\")" not in html


def test_admin_workspace_page_uses_data_driven_detail_navigation(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title="Detail Nav Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_nav_data", "text", "Resume")
    orchestrator_db.create_screening_job(job["id"], "cand_nav_data")

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/screenings")
    assert response.status_code == 200
    html = response.text

    assert 'data-screening-detail-button' in html
    assert 'data-screening-detail-id="' in html
    assert 'onclick="navigateToScreeningDetail(' not in html
