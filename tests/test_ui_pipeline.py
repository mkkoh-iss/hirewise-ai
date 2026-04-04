"""UI pipeline step rendering tests."""
from __future__ import annotations

import re
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from services.orchestrator import generation as generation_mod
from shared.restricted_reasoning import encrypt_restricted_payload


def _ui_client(monkeypatch) -> TestClient:
    api_key = "u" * 24
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", api_key)
    return TestClient(orchestrator_app.app, headers={"X-API-Key": api_key})


def _render_ui_html(monkeypatch, tmp_path) -> str:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)
    response = client.get("/ui")
    assert response.status_code == 200
    return response.text


def _render_screening_detail_html(monkeypatch, tmp_path) -> str:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title="Detail Surface Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_detail_surface", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_detail_surface")

    client = _ui_client(monkeypatch)
    response = client.get(f"/ui/admin/screenings/{int(screening['id'])}")
    assert response.status_code == 200
    return response.text


def _build_screening_result_for_ui(
    *,
    candidate_id: str,
    job_id: int,
    action: str = "ESCALATE",
    verifier_status: str | None = None,
) -> dict[str, object]:
    reasoning_trace: dict[str, object] = {
        "fairness_review": {"fairness_audit": {"flags": []}},
    }
    if verifier_status:
        reasoning_trace["verifier_audit"] = {"status": verifier_status}
    return {
        "candidate_id": candidate_id,
        "job_id": str(job_id),
        "action": action,
        "score": 72.0,
        "explanation": "Needs review",
        "reasoning_trace": reasoning_trace,
        "should_escalate": action == "ESCALATE",
    }


def _candidate_principal() -> dict[str, object]:
    return {
        "user_id": 101,
        "role": orchestrator_app.CANDIDATE_ROLE,
        "email": "candidate@example.com",
    }


def test_ui_pipeline_excludes_removed_steps(monkeypatch, tmp_path):
    html = _render_screening_detail_html(monkeypatch, tmp_path)

    assert 'data-step="localization"' not in html
    assert 'data-step="skill_normalization"' not in html
    assert 'data-step="deliberation"' not in html
    assert 'data-step="escalation"' in html


def test_ui_live_status_elements_present(monkeypatch, tmp_path):
    html = _render_screening_detail_html(monkeypatch, tmp_path)

    assert 'id="screening-status-text"' in html
    assert 'id="screening-stage-text"' in html
    assert 'id="screening-processing-text"' in html
    assert 'id="screening-target-text"' in html
    assert 'id="screening-elapsed-text"' in html
    assert 'id="screening-updated-text"' in html
    assert 'id="admin-workspace-config"' in html
    assert 'src="/static/admin_workspace.js?v=' in html
    assert "Screening Detail" in html


def test_trace_renderer_handles_content_payloads_and_escapes_html() -> None:
    script = (
        Path(__file__).resolve().parents[1]
        / "services"
        / "orchestrator"
        / "static"
        / "prefsandtrace.js"
    ).read_text(encoding="utf-8")

    assert "function getTracePayload" in script
    assert "message.content != null" in script
    assert "function escapeHTML" in script
    assert "serializeTraceValue(payload)" in script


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
    response = client.get("/ui/admin/screenings")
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
    assert 'name="job_query"' in jobs_html
    assert 'name="job_skill"' in jobs_html
    assert 'name="job_date_from"' in jobs_html
    assert 'name="job_date_to"' in jobs_html
    assert 'name="job_sort_order"' in jobs_html
    assert 'id="jobs-live-count"' in jobs_html
    assert 'id="jobs-live-total"' in jobs_html
    assert '<details class="entity-details">' in jobs_html
    assert "<summary>Edit</summary>" in jobs_html
    assert 'data-edit-toggle' not in jobs_html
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
    assert 'data-edit-toggle' not in candidates_html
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


def test_ui_admin_section_pages_render_without_redirect_and_isolate_content(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)

    screenings = client.get("/ui/admin/screenings")
    assert screenings.status_code == 200
    assert not screenings.history
    assert re.search(r'href="/ui/admin/screenings"[^>]*class="is-active"[^>]*>Screenings</a>', screenings.text)
    assert "Launch Screening Runs" in screenings.text
    assert "Human Review Queue" not in screenings.text
    assert 'src="/static/admin_workspace.js?v=' in screenings.text

    reviews = client.get("/ui/admin/reviews")
    assert reviews.status_code == 200
    assert not reviews.history
    assert re.search(r'href="/ui/admin/reviews"[^>]*class="is-active"[^>]*>Reviews</a>', reviews.text)
    assert "Handle approvals, overrides, bias incidents, appeals, requirement labels, and finalization" in reviews.text
    assert "Launch Screening Runs" not in reviews.text
    assert "pollSelectedScreening" not in reviews.text
    assert "False-Negative Feedback Loop" in reviews.text
    assert 'action="/ui/reviews/false-negative-feedback"' in reviews.text
    assert 'name="requirement_skill"' in reviews.text
    assert 'name="candidate_skill"' in reviews.text


def test_admin_workspace_poll_requests_screening_results(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)
    response = client.get("/static/admin_workspace.js")

    assert response.status_code == 200
    assert 'params.set("include_result", "1");' in response.text


def test_admin_workspace_uses_operator_friendly_timeline_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)
    response = client.get("/static/admin_workspace.js")

    assert response.status_code == 200
    script = response.text

    assert "Live screening updates will appear here when available." in script
    assert "Loading activity feed..." in script
    assert "Select a screening to view activity updates." in script
    assert "Final decision recorded" in script
    assert "Recommended next step recorded:" in script
    assert "Recommended action changed from" in script
    assert "Supporting evidence package is ready" in script
    assert "Verifier saved the supporting evidence package." in script
    assert "Role requirements check" in script
    assert "Fit assessment" in script
    assert "Match score" in script
    assert "Evidence references:" in script
    assert "Screening progress was updated." in script
    assert "A fairness check is required before final action." in script
    assert "Current review policy guided this decision." in script
    assert "expandTimelineReasonCodes" in script
    assert "Screening checkpoints" in script
    assert "Job requirements were extracted and checked against the role brief." in script
    assert "Candidate profile details were extracted from the resume." in script
    assert "Fit assessment produced a score of" in script
    assert "Fairness check did not raise concerns that block automation." in script
    assert "Fairness check raised concerns that need reviewer attention." in script
    assert "A recruiter-ready decision summary was prepared." in script
    assert "The screening was routed to" in script
    assert "A screening checkpoint completed successfully." in script
    assert "A screening checkpoint was recorded." in script
    assert '.replace(/[_-]+/g, " ")' in script
    assert 'if (normalized === "analysis_runtime_summary")' in script
    assert "Some job requirements are still ambiguous." in script
    assert "Candidate profile details still need review." in script
    assert "Hands-on data analysis is implied but not explicitly confirmed." in script
    assert "Final review flagged the case for human review." in script
    assert "Fairness routing moved the case into review." in script
    assert "Progress ${payload.phase_progress}" in script
    assert "The screening hit an issue and was sent to review." in script
    assert "Decision confidence" in script
    assert "timelineEventLabel(eventType)" in script
    assert 'const terminalScreeningStatuses = new Set(["SUCCEEDED", "FAILED", "CANCELLED", "CANCELED"]);' in script
    assert 'const isTerminalScreeningStatus = (value) => terminalScreeningStatuses.has(String(value || "").trim().toUpperCase());' in script
    assert "const currentDetailScreeningStatus = () => {" in script
    assert 'statusRoot.dataset.screeningStatus = String(status).trim().toUpperCase();' in script
    assert "if (isTerminalScreeningStatus(currentDetailScreeningStatus())) {" in script

    assert "Live deliberation events will appear here when available." not in script
    assert "Loading deliberation timeline..." not in script
    assert "Select a screening to view deliberation events." not in script
    assert "Consensus published" not in script
    assert "Verifier persisted recommendation package" not in script
    assert "Deliberation degraded and escalated" not in script
    assert "Assessment submitted · recommendation" not in script
    assert "Supporting package ready · recommendation" not in script
    assert "Review round " not in script
    assert "Conflict recorded" not in script
    assert "Conflict resolved" not in script
    assert "Recommendation:" not in script
    assert "Evidence refs:" not in script
    assert "Requirements Analyst" not in script
    assert "Escalation Arbiter" not in script
    assert "Processing notes" not in script
    assert "${agent}: ${summary}" not in script
    assert 'eventType.replaceAll("_", " ")' not in script
    assert '"analysis_runtime · Update"' not in script


def test_ui_screenings_page_shows_terminal_actions_for_completed_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Screening Terminal Actions Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_ui_accept", "text", "Resume A")
    orchestrator_db.create_candidate("cand_ui_reject", "text", "Resume B")
    accept_screening = orchestrator_db.create_screening_job(job["id"], "cand_ui_accept")
    reject_screening = orchestrator_db.create_screening_job(job["id"], "cand_ui_reject")
    orchestrator_db.set_screening_job_result(
        accept_screening["id"],
        {
            "screening_result": {
                "candidate_id": "cand_ui_accept",
                "job_id": str(job["id"]),
                "action": "ACCEPT",
                "score": 93.0,
                "explanation": "Strong candidate auto-approved.",
                "should_escalate": False,
            }
        },
        trace_id="trace-ui-screening-accept",
    )
    orchestrator_db.set_screening_job_result(
        reject_screening["id"],
        {
            "screening_result": {
                "candidate_id": "cand_ui_reject",
                "job_id": str(job["id"]),
                "action": "REJECT",
                "score": 42.0,
                "explanation": "Below the acceptance bar.",
                "should_escalate": False,
            }
        },
        trace_id="trace-ui-screening-reject",
    )

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/screenings")
    assert response.status_code == 200
    html = response.text

    assert "Final:" in html
    assert ">Accept<" in html
    assert ">Reject<" in html
    assert html.count("No Review") >= 2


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

    dashboard = client.get("/ui/admin?ui_variant=redesign")
    assert dashboard.status_code == 200
    assert 'href="/ui/admin/ux?ui_variant=redesign"' in dashboard.text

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
    assert 'src="/static/admin_workspace.js?v=' in body
    assert "data-screening-detail-button" in body
    alias = client.get(f"/ui/screenings/{int(screening_a['id'])}")
    assert alias.status_code == 200
    assert f'data-selected-screening-id="{int(screening_a["id"])}"' in alias.text


def test_ui_screening_detail_uses_presenter_for_completed_summary_cards(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Completed Detail Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_detail_presenter", "text", "Resume A")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_detail_presenter")
    screening_result = _build_screening_result_for_ui(
        candidate_id="cand_detail_presenter",
        job_id=job["id"],
        action="ESCALATE",
        verifier_status="UNTRUSTED_OUTPUT",
    )
    screening_result["reasoning_trace"]["escalation_review"] = {
        "action": "ESCALATE",
        "score": 72.0,
        "reason_code": "MANUAL_REVIEW_REQUIRED",
        "reason": "Canonical decision requires a reviewer despite the package confidence.",
        "policy_version": "v2-strong-candidate",
        "confidence_pct": 61.0,
        "fairness_risk_score": 18.0,
        "auto_approve_eligible": False,
        "auto_approve_blockers": ["LOW_CONFIDENCE"],
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-detail-presenter",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    orchestrator_db.create_recommendation_package(
        package_id="pkg-detail-presenter",
        review_id=int(review["id"]),
        screening_id=int(screening["id"]),
        job_id=int(job["id"]),
        candidate_id="cand_detail_presenter",
        sse_version="2.0.0",
        package={
            "package_id": "pkg-detail-presenter",
            "job_id": int(job["id"]),
            "candidate_id": "cand_detail_presenter",
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "final_action": "ESCALATE",
            "council_recommendation": "ESCALATE",
            "score_components": {"confidence_score": 0.93},
        },
        verification_status=orchestrator_app.RECOMMENDATION_STATUS_TRUSTED,
        verification_errors=[],
    )

    client = _ui_client(monkeypatch)
    response = client.get(f"/ui/admin/screenings/{int(screening['id'])}")
    assert response.status_code == 200
    html = response.text

    assert '<p class="summary-card__value">Escalate</p>' in html
    assert '<p class="summary-card__value">Verified</p>' in html
    assert '<p class="summary-card__meta">Package trusted</p>' in html
    assert '<p class="summary-card__meta">Final recommendation Escalate</p>' in html
    assert "Needs review" in html
    assert "Score 72.0/100" in html
    assert "Decision confidence 61.0%" in html
    assert "Fairness risk 18.0/100" in html
    assert "Why this was not auto-approved" in html
    assert "Next step: Open review" in html
    assert "Supporting package signals:" in html
    assert "These recommendation-package components do not override the canonical final decision." in html
    assert "<strong>Confidence Score</strong>" in html
    assert "<span>93.0%</span>" in html


def test_ui_screening_detail_shows_auto_approve_facts_for_strong_candidate(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Strong Candidate Detail Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_detail_strong", "text", "Resume A")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_detail_strong")
    screening_result = {
        "candidate_id": "cand_detail_strong",
        "job_id": str(job["id"]),
        "action": "ACCEPT",
        "score": 92.0,
        "explanation": "Auto-approved by strong-candidate policy.",
        "reasoning_trace": {
            "escalation_review": {
                "action": "ACCEPT",
                "score": 92.0,
                "reason_code": "STRONG_CANDIDATE_AUTO_APPROVED",
                "reason": "Strong candidate met all fast-path thresholds for automatic approval.",
                "decision_path": ["spec_auto_accept", "strong_candidate_auto_approve"],
                "policy_version": "v2-strong-candidate",
                "confidence_pct": 88.0,
                "fairness_risk_score": 12.0,
                "auto_approve_eligible": True,
                "auto_approve_blockers": [],
                "blocking_mandatory_gaps": [],
                "insufficient_evidence_reasons": [],
            }
        },
        "should_escalate": False,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-ui-detail-strong",
    )

    client = _ui_client(monkeypatch)
    response = client.get(f"/ui/admin/screenings/{int(screening['id'])}")
    assert response.status_code == 200
    html = response.text

    assert "Decision ACCEPT with score 92.0/100" in html
    assert "Score 92.0/100" in html
    assert "Decision confidence 88.0%" in html
    assert "Fairness risk 12.0/100" in html
    assert "Auto-approved" in html
    assert "Strong match. Cleared fairness and confidence thresholds." in html
    assert "Auto-Approve:" in html
    assert "Eligible" in html
    assert "v2-strong-candidate" in html


def test_ui_screening_detail_shows_pending_instead_of_unknown_for_in_progress_runs(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Pending Detail Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_detail_pending", "text", "Resume B")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_detail_pending")
    orchestrator_db.set_screening_job_running(int(screening["id"]), trace_id="trace-pending-detail")

    client = _ui_client(monkeypatch)
    response = client.get(f"/ui/admin/screenings/{int(screening['id'])}")
    assert response.status_code == 200
    html = response.text

    assert html.count('<p class="summary-card__value">Pending</p>') >= 2
    assert '<p class="summary-card__meta">Package pending</p>' in html
    assert '<p class="summary-card__meta">Final recommendation Pending</p>' in html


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
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/ui/admin/screenings?")

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert "Launch Screening Runs" in redirected.text
    assert "Human Review Queue" not in redirected.text
    assert re.search(r'href="/ui/admin/screenings"[^>]*aria-current="page"', redirected.text)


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


def test_ui_create_job_redirects_to_stable_admin_jobs_page(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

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

    response = client.post(
        "/ui/jobs",
        data={
            "csrf_token": csrf_token,
            "title": "QA Automation Engineer",
            "description": "Own Playwright and API regression coverage.",
            "mandatory_skills": "Playwright, Python",
            "preferred_skills": "FastAPI, SQLite",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/ui/admin/jobs?")

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert "Created job #" in redirected.text
    assert "QA Automation Engineer" in redirected.text


def test_ui_create_candidate_redirects_to_stable_admin_candidates_page(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/candidates")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidates",
        data={
            "csrf_token": csrf_token,
            "candidate_id": "cand_prg_ui",
            "resume_text": "Avery Chen\nQA automation engineer",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/ui/admin/candidates?")

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert "Created candidate cand_prg_ui" in redirected.text
    assert "ID:</strong> cand_prg_ui" in redirected.text


def test_ui_launch_screening_redirects_to_stable_screenings_page(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Screening Redirect Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_screening_redirect", "text", "Resume")

    async def _fake_create_screenings_batch(job_id, candidate_ids, idempotency_key_prefix, log_id):  # noqa: ANN001
        assert job_id == int(job["id"])
        assert candidate_ids == ["cand_screening_redirect"]
        assert idempotency_key_prefix is None
        return [orchestrator_db.create_screening_job(job_id, candidate_ids[0])]

    monkeypatch.setattr(orchestrator_app, "_create_screenings_batch", _fake_create_screenings_batch)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/screenings")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/matches",
        data={
            "csrf_token": csrf_token,
            "job_id": str(job["id"]),
            "candidate_id": "cand_screening_redirect",
            "ui_page_mode": "screenings",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    parsed = urlparse(response.headers["location"])
    assert parsed.path == "/ui/admin/screenings"
    params = parse_qs(parsed.query)
    assert params["message"][0].startswith("Queued screening job #")
    assert params["screening_id"][0].isdigit()

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert params["message"][0] in redirected.text
    assert f'data-selected-screening-id="{params["screening_id"][0]}"' in redirected.text


def test_ui_candidate_batch_screening_redirects_to_stable_screenings_page(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Batch Screening Redirect Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_batch_redirect", "text", "Resume")

    async def _fake_create_screenings_for_candidate_jobs(candidate_id, job_ids, idempotency_key_prefix):  # noqa: ANN001
        assert candidate_id == "cand_batch_redirect"
        assert job_ids == [int(job["id"])]
        assert idempotency_key_prefix is None
        return [orchestrator_db.create_screening_job(job_ids[0], candidate_id)]

    monkeypatch.setattr(
        orchestrator_app,
        "_create_screenings_for_candidate_jobs",
        _fake_create_screenings_for_candidate_jobs,
    )

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/screenings")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/screenings/candidate-batch",
        data={
            "csrf_token": csrf_token,
            "candidate_id": "cand_batch_redirect",
            "job_id": str(job["id"]),
            "ui_page_mode": "screenings",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    parsed = urlparse(response.headers["location"])
    assert parsed.path == "/ui/admin/screenings"
    params = parse_qs(parsed.query)
    assert params["message"][0].startswith("Queued screening job #")
    assert params["screening_id"][0].isdigit()

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert params["message"][0] in redirected.text
    assert f'data-selected-screening-id="{params["screening_id"][0]}"' in redirected.text


def test_ui_candidate_batch_screening_passes_idempotency_prefix(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Batch Screening Prefix Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_batch_prefix", "text", "Resume")

    async def _fake_create_screenings_for_candidate_jobs(candidate_id, job_ids, idempotency_key_prefix):  # noqa: ANN001
        assert candidate_id == "cand_batch_prefix"
        assert job_ids == [int(job["id"])]
        assert idempotency_key_prefix == "pref-gate"
        return [orchestrator_db.create_screening_job(job_ids[0], candidate_id, "pref-gate-0")]

    monkeypatch.setattr(
        orchestrator_app,
        "_create_screenings_for_candidate_jobs",
        _fake_create_screenings_for_candidate_jobs,
    )

    client = _ui_client(monkeypatch)
    load = client.get("/ui/admin/screenings")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/screenings/candidate-batch",
        data={
            "csrf_token": csrf_token,
            "candidate_id": "cand_batch_prefix",
            "job_id": str(job["id"]),
            "idempotency_key_prefix": " pref-gate ",
            "ui_page_mode": "screenings",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_ui_candidate_apply_redirects_to_stable_applications_page(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Candidate Apply Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    candidate = orchestrator_db.create_candidate("cand_apply_redirect", "text", "Resume")
    principal = _candidate_principal()
    monkeypatch.setattr(orchestrator_app, "_principal_from_request", lambda request: principal)
    monkeypatch.setattr(
        orchestrator_app,
        "_candidate_context",
        lambda request: {
            "candidate_id": candidate["candidate_id"],
            "candidate": candidate,
            "principal": principal,
        },
    )

    client = _ui_client(monkeypatch)
    load = client.get("/ui/candidate/jobs")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidate/apply",
        data={"csrf_token": csrf_token, "job_id": str(job["id"])},
        follow_redirects=False,
    )
    assert response.status_code == 303
    parsed = urlparse(response.headers["location"])
    assert parsed.path == "/ui/candidate/applications"
    params = parse_qs(parsed.query)
    assert params["job_id"] == [str(job["id"])]
    assert params["message"] == [f"Application submitted for {job['title']}"]

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert f"Application submitted for {job['title']}" in redirected.text


def test_ui_candidate_appeal_redirects_to_stable_applications_page(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    candidate = orchestrator_db.create_candidate("cand_appeal_redirect", "text", "Resume")
    principal = _candidate_principal()
    monkeypatch.setattr(orchestrator_app, "_principal_from_request", lambda request: principal)
    monkeypatch.setattr(
        orchestrator_app,
        "_candidate_context",
        lambda request: {
            "candidate_id": candidate["candidate_id"],
            "candidate": candidate,
            "principal": principal,
        },
    )

    async def _fake_candidate_appeal_application(request, application_id, payload):  # noqa: ANN001
        assert application_id == 77
        assert payload.addendum_type == "GENERAL"
        assert payload.addendum == "Please reconsider this application."
        return {
            "appeal": {
                "id": 1,
                "application_id": application_id,
                "status": "SUBMITTED",
            }
        }

    monkeypatch.setattr(orchestrator_app, "api_candidate_appeal_application", _fake_candidate_appeal_application)

    client = _ui_client(monkeypatch)
    load = client.get("/ui/candidate/applications")
    assert load.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token

    response = client.post(
        "/ui/candidate/applications/appeal",
        data={
            "csrf_token": csrf_token,
            "application_id": "77",
            "addendum_type": "GENERAL",
            "addendum": "Please reconsider this application.",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    parsed = urlparse(response.headers["location"])
    assert parsed.path == "/ui/candidate/applications"
    params = parse_qs(parsed.query)
    assert params["message"] == ["Appeal submitted successfully"]

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert "Appeal submitted successfully" in redirected.text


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


def test_fictional_candidate_generation_api_populates_admin_ui(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _fake_generate_candidates(request, max_resume_chars, **kwargs):  # noqa: ANN001, ARG001
        return [
            generation_mod.GeneratedCandidate(
                candidate_name="Taylor Brooks",
                role_target=request.role_target,
                location=request.location,
                experience_years=4.0,
                skills=["SQL", "Python", "A/B Testing"],
                resume_text=(
                    "Taylor Brooks\n"
                    "Senior Product Data Analyst\n"
                    "Skills: SQL, Python, A/B Testing\n"
                    "Location: Remote"
                ),
            )
        ]

    monkeypatch.setattr(orchestrator_app, "generate_candidates", _fake_generate_candidates)
    monkeypatch.setattr(orchestrator_app, "build_candidate_id", lambda prefix=None: "cand_generated_api_ui")

    client = _ui_client(monkeypatch)

    generate_response = client.post(
        "/api/candidates/generate",
        json={
            "role_target": "Product Data Analyst",
            "seniority": "mid",
            "experience_years": 4,
            "skills": ["SQL", "Python", "A/B Testing"],
            "location": "Remote",
            "count": 1,
            "candidate_id_prefix": "fictional",
        },
    )

    assert generate_response.status_code == 200
    payload = generate_response.json()
    assert payload["count"] == 1
    assert len(payload["items"]) == 1
    assert payload["items"][0]["candidate_id"] == "cand_generated_api_ui"
    assert payload["items"][0]["persona_name"] == "Taylor Brooks"
    assert payload["items"][0]["role_target"] == "Product Data Analyst"
    assert payload["items"][0]["location"] == "Remote"
    assert payload["items"][0]["experience_years"] == 4.0
    assert payload["items"][0]["skills"] == ["SQL", "Python", "A/B Testing"]
    assert payload["items"][0]["resume_text"] == (
        "Taylor Brooks\n"
        "Senior Product Data Analyst\n"
        "Skills: SQL, Python, A/B Testing\n"
        "Location: Remote"
    )
    assert payload["items"][0]["created_at"]

    candidate_response = client.get("/api/candidates/cand_generated_api_ui?include_resume=true")
    assert candidate_response.status_code == 200
    assert candidate_response.json()["source_type"] == "generated"
    assert "Taylor Brooks" in candidate_response.json()["extracted_text"]

    candidates_page = client.get(
        "/ui/admin/candidates?candidate_source=generated&candidate_query=Taylor"
    )
    assert candidates_page.status_code == 200
    assert "Taylor Brooks" in candidates_page.text
    assert "cand_generated_api_ui" in candidates_page.text
    assert "Senior Product Data Analyst" in candidates_page.text


def test_ui_datetime_format_is_singapore_time_and_uppercase_meridiem():
    utc_value = "2026-02-20T00:05:06+00:00"
    assert orchestrator_app._format_ui_datetime(utc_value) == "20 Feb 2026 08:05:06 AM"

    zulu_value = "2026-02-20T15:30:45Z"
    assert orchestrator_app._format_ui_datetime(zulu_value) == "20 Feb 2026 11:30:45 PM"


def test_ui_dashboard_replaces_api_docs_with_shortcuts_and_alerts(monkeypatch, tmp_path):
    html = _render_ui_html(monkeypatch, tmp_path)

    assert "Hiring Decisions Dashboard" in html
    assert "Shortcuts" in html
    assert "System Diagnostics" in html
    assert "Needs Review" in html
    assert "Auto-Approved" in html
    assert 'href="/ui/admin/settings"' in html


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
    assert "Handle approvals, overrides, bias incidents, appeals, requirement labels, and finalization" in response.text
    assert "Launch Screening Runs" not in response.text


def test_ui_reviews_page_shows_auto_approve_blockers_from_screening_result(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Why Panel Merge Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_ui_merge", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_ui_merge")
    screening_result = {
        "candidate_id": "cand_ui_merge",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 86.0,
        "explanation": "Escalated because strong-candidate blockers remain.",
        "reasoning_trace": {
            "escalation_decision": {
                "escalation_decision": {
                    "action": "ESCALATE",
                    "reason": "Strong score but automation is blocked by low confidence and missing evidence.",
                    "reason_code": "MANUAL_REVIEW_BAND",
                    "decision_path": ["manual_review_band"],
                    "policy_version": "v2-strong-candidate",
                    "confidence_pct": 68.0,
                    "auto_approve_eligible": False,
                    "auto_approve_blockers": ["LOW_CONFIDENCE", "INSUFFICIENT_EVIDENCE"],
                    "insufficient_evidence_reasons": ["MISSING_VERIFIED_WORK_EXAMPLES"],
                }
            }
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-ui-review-merge",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None

    with orchestrator_db._connect() as conn:
        conn.execute(
            "UPDATE screening_reviews SET original_decision_json = ? WHERE id = ?",
            (
                json.dumps(
                    {
                        "action": "ESCALATE",
                        "reason": "Legacy decision facts missing.",
                        "reason_code": "MANUAL_REVIEW_BAND",
                        "score": 86.0,
                        "should_escalate": True,
                    },
                    ensure_ascii=True,
                ),
                int(review["id"]),
            ),
        )
        conn.commit()

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/reviews")
    assert response.status_code == 200
    html = response.text

    assert "Why escalated:" in html
    assert "What needs review:" in html
    assert "Reviewer action:" in html
    assert "Auto-Approve:" in html
    assert "Blocked" in html
    assert "v2-strong-candidate" in html
    assert "Confidence 68.0% is below the strong-candidate floor" in html
    assert "Evidence is incomplete for auto-approval" in html
    assert "Fairness routing: Fairness Clear" in html
    assert "Evidence gaps: Missing Verified Work Examples" in html


def test_ui_reviews_page_prefers_canonical_score_and_confidence_in_summary_cards(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Canonical Review Summary Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_ui_summary", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_ui_summary")
    screening_result = {
        "candidate_id": "cand_ui_summary",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 86.0,
        "confidence": 0.68,
        "explanation": "Escalated because strong-candidate blockers remain.",
        "reasoning_trace": {
            "escalation_decision": {
                "escalation_decision": {
                    "action": "ESCALATE",
                    "reason": "Strong score but automation is blocked by low confidence.",
                    "reason_code": "MANUAL_REVIEW_BAND",
                    "decision_path": ["manual_review_band"],
                    "policy_version": "v2-strong-candidate",
                    "confidence_pct": 68.0,
                    "auto_approve_eligible": False,
                    "auto_approve_blockers": ["LOW_CONFIDENCE"],
                }
            }
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-ui-review-summary",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    orchestrator_db.create_recommendation_package(
        package_id="pkg-ui-review-summary",
        review_id=int(review["id"]),
        screening_id=int(screening["id"]),
        job_id=int(job["id"]),
        candidate_id="cand_ui_summary",
        sse_version="2.0.0",
        package={
            "package_id": "pkg-ui-review-summary",
            "job_id": int(job["id"]),
            "candidate_id": "cand_ui_summary",
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "score_components": {"merit_score": 91.0, "confidence_score": 0.93},
        },
        verification_status=orchestrator_app.RECOMMENDATION_STATUS_TRUSTED,
        verification_errors=[],
    )

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/reviews")
    assert response.status_code == 200
    html = response.text

    assert "AI Action: ESCALATE" in html
    assert "Score: 86.0" in html
    assert "Decision confidence: 68.0%" in html
    assert "Needs review" in html
    assert "Score 86.0/100" in html
    assert "Decision confidence 68.0%" in html
    assert "Supporting package signals:" in html
    assert "These recommendation-package components do not override the canonical final decision." in html


def test_ui_reviews_page_uses_canonical_fairness_badge_when_legacy_flags_are_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Fairness Merge UI Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_ui_fairness", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_ui_fairness")
    screening_result = {
        "candidate_id": "cand_ui_fairness",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 83.0,
        "explanation": "Escalated because fairness review requires a human decision.",
        "reasoning_trace": {
            "escalation_decision": {
                "escalation_decision": {
                    "action": "ESCALATE",
                    "reason": "Fairness review requires a human decision.",
                    "reason_code": "FAIRNESS_REVIEW_REQUIRED",
                    "decision_path": ["fairness_auto_escalate"],
                    "policy_version": "v2-strong-candidate",
                    "fairness_risk_score": 57.0,
                    "fairness_findings": ["Potential reference to protected criterion: age"],
                    "fairness_routing_reason": "FAIRNESS_REVIEW_REQUIRED",
                    "evidence_status": "SUFFICIENT",
                    "auto_approve_eligible": False,
                    "auto_approve_blockers": ["FAIRNESS_SCORE_TOO_HIGH"],
                }
            }
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-ui-fairness-merge",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None

    with orchestrator_db._connect() as conn:
        conn.execute(
            "UPDATE screening_reviews SET fairness_flags_json = ?, original_decision_json = ? WHERE id = ?",
            (
                json.dumps([], ensure_ascii=True),
                json.dumps(
                    {
                        "action": "ESCALATE",
                        "reason": "Legacy row omits fairness metadata.",
                        "reason_code": "MANUAL_REVIEW_BAND",
                        "score": 83.0,
                        "should_escalate": True,
                    },
                    ensure_ascii=True,
                ),
                int(review["id"]),
            ),
        )
        conn.commit()

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/reviews")
    assert response.status_code == 200
    html = response.text

    assert "1 fairness flag" in html
    assert "Potential reference to protected criterion: age" in html
    assert "Fairness routing: Fairness Review Required" in html


def test_ui_top_candidates_shows_canonical_fairness_routing(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "local-dev-internal-token-0123456789")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)
    client.get("/api/admin/health")
    client.get("/ui")

    job = orchestrator_db.create_job(
        title="UI Top Candidates Canonical Fairness Job",
        description="Desc",
        mandatory_skills=["Python"],
        preferred_skills=["SQL"],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": ["SQL"]},
    )
    job_id = int(job["id"])

    from tests.test_contract_decision_intelligence import _seed_scored_screening

    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_ui_top_clear",
        score=87.0,
        confidence=0.92,
        fairness_flags=["legacy_possible_bias_flag"],
        fairness_findings=[],
        fairness_risk_score=11.0,
        fairness_routing_reason="FAIRNESS_CLEAR",
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_ui_top_flagged",
        score=80.0,
        confidence=0.81,
        fairness_findings=["Potential reference to protected criterion: age"],
        fairness_risk_score=61.0,
        fairness_routing_reason="FAIRNESS_REVIEW_REQUIRED",
        action="ESCALATE",
        should_escalate=True,
    )

    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token
    response = client.post(
        "/ui/top-candidates",
        data={"csrf_token": csrf_token, "job_id": str(job_id), "limit": "3"},
    )

    assert response.status_code == 200
    html = response.text
    assert "Ready to advance" in html
    assert "Needs human review" in html
    assert "Auto-approved" in html
    assert "Needs review" in html
    assert "Fairness clear" in html
    assert "Fairness risk: 11.0/100" in html
    assert "Decision confidence: 92.0%" in html
    assert "Routing: Fairness Clear" in html
    assert "1 fairness flag" in html
    assert "Fairness risk: 61.0/100" in html
    assert "Decision confidence: 81.0%" in html
    assert "Routing: Fairness Review Required" in html
    assert "Potential reference to protected criterion: age" in html


def test_ui_top_candidates_shows_canonical_score_display_for_strong_and_weak_candidates(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "local-dev-internal-token-0123456789")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)
    client.get("/api/admin/health")
    client.get("/ui")

    job = orchestrator_db.create_job(
        title="UI Top Candidates Canonical Score Job",
        description="Desc",
        mandatory_skills=["Python"],
        preferred_skills=["SQL"],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": ["SQL"]},
    )
    job_id = int(job["id"])

    from tests.test_contract_decision_intelligence import _seed_scored_screening

    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_ui_top_strong",
        score=92.0,
        confidence=0.88,
        fairness_findings=[],
        fairness_risk_score=12.0,
        fairness_routing_reason="FAIRNESS_CLEAR",
        action="ACCEPT",
        should_escalate=False,
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_ui_top_weak",
        score=20.0,
        confidence=0.90,
        fairness_findings=[],
        fairness_risk_score=5.0,
        fairness_routing_reason="FAIRNESS_CLEAR",
        action="REJECT",
        should_escalate=False,
    )

    csrf_token = client.cookies.get("csrf_token")
    assert csrf_token
    response = client.post(
        "/ui/top-candidates",
        data={"csrf_token": csrf_token, "job_id": str(job_id), "limit": "3"},
    )

    assert response.status_code == 200
    html = response.text
    assert "Ready to advance" in html
    assert "Do not advance" in html
    assert "Auto-approved" in html
    assert "Rejected" in html
    assert "AI Action: ACCEPT" in html
    assert "AI Action: REJECT" in html
    assert "Match: 92.0" in html
    assert "Fairness risk: 12.0/100" in html
    assert "Decision confidence: 88.0%" in html
    assert "Match: 20.0" in html
    assert "Fairness risk: 5.0/100" in html
    assert "Decision confidence: 90.0%" in html


def test_ui_screening_detail_prefers_canonical_confidence_in_final_council_position(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Canonical Detail Consensus Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_detail_consensus", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_detail_consensus")
    screening_result = {
        "candidate_id": "cand_detail_consensus",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 92.0,
        "confidence": 0.88,
        "explanation": "Canonical decision keeps the case in review despite strong signals.",
        "reasoning_trace": {
            "escalation_review": {
                "action": "ESCALATE",
                "score": 92.0,
                "reason_code": "MANUAL_REVIEW_REQUIRED",
                "reason": "Canonical policy keeps this case in review.",
                "policy_version": "v2-strong-candidate",
                "confidence_pct": 88.0,
                "auto_approve_eligible": False,
                "auto_approve_blockers": ["manual_review_required"],
            }
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-ui-detail-consensus",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    orchestrator_db.create_recommendation_package(
        package_id="pkg-ui-detail-consensus",
        review_id=int(review["id"]),
        screening_id=int(screening["id"]),
        job_id=int(job["id"]),
        candidate_id="cand_detail_consensus",
        sse_version="2.0.0",
        package={
            "package_id": "pkg-ui-detail-consensus",
            "job_id": int(job["id"]),
            "candidate_id": "cand_detail_consensus",
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "final_action": "ESCALATE",
            "council_recommendation": "ESCALATE",
            "deliberation_v3": {
                "consensus": {
                    "decision": "ESCALATE",
                    "confidence": 0.95,
                    "consensus_summary": "Legacy council summary should not override canonical confidence.",
                }
            },
        },
        verification_status=orchestrator_app.RECOMMENDATION_STATUS_TRUSTED,
        verification_errors=[],
    )

    client = _ui_client(monkeypatch)
    response = client.get(f"/ui/admin/screenings/{int(screening['id'])}")
    assert response.status_code == 200
    html = response.text

    assert "<strong>Decision:</strong> Escalate" in html
    assert "88.0%" in html
    assert "Legacy council summary should not override canonical confidence." in html


def test_ui_screening_detail_shows_verifier_summary_by_default(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "VERIFIER_SUMMARY_AI_ENABLED", True)
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "ui-verifier-summary-key")

    async def _fake_create_model_response(**kwargs):  # noqa: ANN003
        assert "screening_ref" in str(kwargs.get("user_text") or "")
        assert "raw_ciphertext" not in str(kwargs.get("user_text") or "")
        assert kwargs.get("reasoning_effort") == "none"
        assert kwargs.get("allow_reasoning_override") is True
        return object()

    monkeypatch.setattr(orchestrator_app, "get_openai_client", lambda: object())
    monkeypatch.setattr(orchestrator_app, "create_model_response", _fake_create_model_response)
    monkeypatch.setattr(
        orchestrator_app,
        "extract_response_text",
        lambda _response: json.dumps(
            {
                "summary": "GPT verifier summary for the screening detail page.",
                "key_findings": [
                    "Fairness review remains clear for this candidate.",
                    "Decision confidence is below the automation floor.",
                ],
                "escalation_reason": "The verifier requires manual review because confidence is below threshold.",
                "recommended_operator_focus": "Inspect the missing evidence before overriding the review requirement.",
                "claim_refs": ["seq-2", "claim-1"],
            },
            ensure_ascii=True,
        ),
    )

    job = orchestrator_db.create_job(
        title="Verifier Summary Detail Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_detail_verifier", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_detail_verifier")
    orchestrator_db.append_screening_timeline_event(
        screening_id=screening["id"],
        phase="initial_analysis",
        event_type="agent_assessment",
        payload={
            "agent": "matching",
            "summary": "Strong match but reviewer confirmation still required.",
            "reason_codes": ["LOW_CONFIDENCE"],
        },
        visibility="RESTRICTED",
        raw_ciphertext=encrypt_restricted_payload("Sensitive verifier rationale"),
    )
    screening_result = {
        "candidate_id": "cand_detail_verifier",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 84.0,
        "confidence": 0.68,
        "explanation": "Needs review because confidence is below the automation floor.",
        "reasoning_trace": {
            "escalation_review": {
                "action": "ESCALATE",
                "score": 84.0,
                "reason_code": "MANUAL_REVIEW_REQUIRED",
                "reason": "Confidence is below the strong-candidate threshold.",
                "policy_version": "v2-strong-candidate",
                "confidence_pct": 68.0,
                "fairness_risk_score": 18.0,
                "auto_approve_eligible": False,
                "auto_approve_blockers": ["LOW_CONFIDENCE"],
            }
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-ui-detail-verifier-summary",
    )

    client = _ui_client(monkeypatch)
    response = client.get(f"/ui/admin/screenings/{int(screening['id'])}")
    assert response.status_code == 200
    html = response.text

    assert "Verifier analysis summary" in html
    assert "GPT verifier summary for the screening detail page." in html
    assert "Fairness review remains clear for this candidate." in html
    assert "Decision confidence is below the automation floor." in html
    assert "Primary reason:</strong> The verifier requires manual review because confidence is below threshold." in html
    assert "Operator focus:</strong> Inspect the missing evidence before overriding the review requirement." in html
    assert "Evidence refs:</strong> seq-2, claim-1" in html
    assert "Summary source: gpt-5.4" in html
    assert "Advanced raw audit export (audit logged)" in html
    assert "<h1>Screening Detail</h1>" in html
    assert "<h2>Verifier Notes</h2>" in html
    assert "<h2>Activity Feed</h2>" in html
    assert "Decision changes only" in html
    assert "Challenge review" in html
    assert "Screening activity" in html
    assert "Challenge Round 1" not in html
    assert "Pipeline" not in html


def test_ui_screening_detail_uses_fallback_verifier_summary_when_ai_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "VERIFIER_SUMMARY_AI_ENABLED", False)

    job = orchestrator_db.create_job(
        title="Verifier Summary Fallback Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_detail_verifier_fallback", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_detail_verifier_fallback")
    screening_result = {
        "candidate_id": "cand_detail_verifier_fallback",
        "job_id": str(job["id"]),
        "action": "ACCEPT",
        "score": 92.0,
        "confidence": 0.88,
        "explanation": "Auto-approved by the strong-candidate policy.",
        "reasoning_trace": {
            "escalation_review": {
                "action": "ACCEPT",
                "score": 92.0,
                "reason_code": "STRONG_CANDIDATE_AUTO_APPROVED",
                "reason": "Candidate met the strong-candidate auto-approval policy.",
                "policy_version": "v2-strong-candidate",
                "confidence_pct": 88.0,
                "fairness_risk_score": 12.0,
                "auto_approve_eligible": True,
                "auto_approve_blockers": [],
            }
        },
        "should_escalate": False,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-ui-detail-verifier-fallback",
    )

    client = _ui_client(monkeypatch)
    response = client.get(f"/ui/admin/screenings/{int(screening['id'])}")
    assert response.status_code == 200
    html = response.text

    assert "Verifier analysis summary" in html
    assert "Candidate met the strong-candidate auto-approval policy." in html
    assert "Canonical metrics: Score 92.0/100" in html
    assert "Summary source: disabled" in html
    assert "Advanced raw audit export (audit logged)" in html


def test_ui_generate_job_prefills_step_one_form(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    async def _fake_generate_job(max_description_chars: int, **kwargs):  # noqa: ARG001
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

    async def _fake_generate_candidates(request, max_resume_chars, **kwargs):  # noqa: ANN001, ARG001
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

    async def _fake_generate_candidates(request, max_resume_chars, **kwargs):  # noqa: ANN001, ARG001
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
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/ui/admin/candidates?")

    created_candidates = orchestrator_db.list_candidates_paginated(1, 10)
    uploaded_candidates = [item for item in created_candidates if item["source_type"] == "admin_upload_ai_summary"]
    assert len(uploaded_candidates) == 1
    assert uploaded_candidates[0]["extracted_text"] == "Summarized upload resume text"

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert "Uploaded resume and created candidate" in redirected.text
    assert uploaded_candidates[0]["candidate_id"] in redirected.text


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
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/ui/candidate/jobs?")

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert "Uploaded resume and updated profile" in redirected.text
    assert "Candidate summarized resume text" in redirected.text
    assert (
        '<textarea name="resume_text" rows="8" maxlength="50000" '
        'placeholder="Paste resume text for auto-review">Candidate summarized resume text</textarea>'
    ) in redirected.text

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
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/ui/admin/candidates?")

    candidates = orchestrator_db.list_candidates_paginated(1, 10)
    uploaded_candidates = [item for item in candidates if item["source_type"] == "admin_upload_ai_summary"]
    assert len(uploaded_candidates) == 1
    assert uploaded_candidates[0]["extracted_text"] == "Raw admin fallback upload text"

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert "Uploaded resume and created candidate" in redirected.text
    assert uploaded_candidates[0]["candidate_id"] in redirected.text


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
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/ui/candidate/jobs?")

    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert "Uploaded resume and updated profile" in redirected.text
    assert "Raw candidate fallback upload text" in redirected.text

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

    async def _fake_generate_candidates(request, max_resume_chars, **kwargs):  # noqa: ANN001, ARG001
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


def test_admin_workspace_templates_use_dedicated_shell_pages():
    templates_root = Path(__file__).resolve().parents[1] / "services" / "orchestrator" / "templates"
    screenings_template = (templates_root / "admin_screenings.html").read_text(encoding="utf-8").strip()
    reviews_template = (templates_root / "admin_reviews.html").read_text(encoding="utf-8").strip()

    assert '{% extends "_base_shell.html" %}' in screenings_template
    assert '{% extends "_base_shell.html" %}' in reviews_template
    assert '{% include "_workspace_screenings.html" %}' in screenings_template
    assert '{% include "_workspace_reviews.html" %}' in reviews_template


def test_ui_workspace_uses_static_modules_not_large_inline_scripts(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title="Static Module Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_static_module", "text", "Resume")
    orchestrator_db.create_screening_job(job["id"], "cand_static_module")

    client = _ui_client(monkeypatch)

    for route in ("/ui/admin/screenings", "/ui/admin/screenings/1"):
        response = client.get(route)
        assert response.status_code == 200
        html = response.text
        assert 'src="/static/admin_workspace.js?v=' in html
        assert 'id="admin-workspace-config"' in html
        assert "const statusRoot = document.getElementById(" not in html

    for route in ("/ui", "/ui/admin/reviews"):
        response = client.get(route)
        assert response.status_code == 200
        html = response.text
        assert 'src="/static/admin_workspace.js"' not in html
        assert 'id="admin-workspace-config"' not in html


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
        "/ui/admin/settings",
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
        "admin_ux_analytics.html",
        "candidate.html",
        "login.html",
    )
    for name in migrated_templates:
        template = (templates_root / name).read_text(encoding="utf-8")
        assert '{% extends "_base_shell.html" %}' in template
        assert "render_shell_header" in template


def test_ui_shell_declares_web_app_icons_and_routes_serve_assets(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    response = client.get("/ui")
    assert response.status_code == 200
    assert '<meta name="application-name" content="HireWise-AI" />' in response.text
    assert '<meta name="theme-color" content="#0f766e" />' in response.text
    assert '<link rel="icon" href="/favicon.ico" sizes="any" />' in response.text
    assert '<link rel="icon" href="/static/favicon.svg" type="image/svg+xml" />' in response.text
    assert '<link rel="shortcut icon" href="/favicon.ico" />' in response.text
    assert '<link rel="apple-touch-icon" href="/apple-touch-icon.png" sizes="180x180" />' in response.text
    assert '<link rel="manifest" href="/manifest.webmanifest" />' in response.text
    assert '<link rel="mask-icon" href="/safari-pinned-tab.svg" color="#0f766e" />' in response.text

    favicon = client.get("/favicon.ico")
    assert favicon.status_code == 200
    assert favicon.headers["content-type"].startswith("image/x-icon")
    assert favicon.content.startswith(b"\x00\x00\x01\x00")

    apple_touch_icon = client.get("/apple-touch-icon.png")
    assert apple_touch_icon.status_code == 200
    assert apple_touch_icon.headers["content-type"].startswith("image/png")
    assert apple_touch_icon.content.startswith(b"\x89PNG\r\n\x1a\n")

    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    manifest_payload = manifest.json()
    assert manifest_payload["name"] == "HireWise-AI"
    assert manifest_payload["short_name"] == "HireWise-AI"
    assert manifest_payload["start_url"] == "/ui"
    assert manifest_payload["theme_color"] == "#0f766e"
    assert manifest_payload["background_color"] == "#fff8ea"
    assert manifest_payload["display"] == "standalone"
    assert manifest_payload["icons"] == [
        {
            "src": "/static/icon-192.png",
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": "/static/icon-512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": "/apple-touch-icon.png",
            "sizes": "180x180",
            "type": "image/png",
            "purpose": "any",
        },
    ]

    safari_mask_icon = client.get("/safari-pinned-tab.svg")
    assert safari_mask_icon.status_code == 200
    assert safari_mask_icon.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in safari_mask_icon.text

    icon_192 = client.get("/static/icon-192.png")
    assert icon_192.status_code == 200
    assert icon_192.headers["content-type"].startswith("image/png")
    assert icon_192.content.startswith(b"\x89PNG\r\n\x1a\n")

    icon_512 = client.get("/static/icon-512.png")
    assert icon_512.status_code == 200
    assert icon_512.headers["content-type"].startswith("image/png")
    assert icon_512.content.startswith(b"\x89PNG\r\n\x1a\n")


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

    ux = client.get("/ui/admin/ux")
    assert ux.status_code == 200
    assert re.search(r'href="/ui/admin/ux"[^>]*aria-current="page"', ux.text)

    settings = client.get("/ui/admin/settings")
    assert settings.status_code == 200
    assert re.search(r'href="/ui/admin/settings"[^>]*aria-current="page"', settings.text)

    dashboard = client.get("/ui/admin")
    assert dashboard.status_code == 200
    assert re.search(r'href="/ui/admin"[^>]*aria-current="page"', dashboard.text)
    assert not re.search(r'href="/ui/admin/jobs"[^>]*aria-current="page"', dashboard.text)

    screenings = client.get("/ui/admin/screenings")
    assert screenings.status_code == 200
    assert re.search(r'href="/ui/admin/screenings"[^>]*aria-current="page"', screenings.text)
    assert not re.search(r'href="/ui/admin/jobs"[^>]*aria-current="page"', screenings.text)

    reviews = client.get("/ui/admin/reviews")
    assert reviews.status_code == 200
    assert re.search(r'href="/ui/admin/reviews"[^>]*aria-current="page"', reviews.text)
    assert not re.search(r'href="/ui/admin/candidates"[^>]*aria-current="page"', reviews.text)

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
    assert 'data-empty-state-id="dashboard_screenings_empty"' in dashboard.text
    assert 'data-empty-state-id="dashboard_reviews_empty"' in dashboard.text


def test_candidate_portal_page_uses_static_interaction_module(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = _ui_client(monkeypatch)
    response = client.get("/ui/candidate/jobs")
    assert response.status_code == 200
    html = response.text

    assert 'src="/static/candidate_portal.js"' in html
    assert "querySelectorAll(\"select[data-per-job-selection]\")" not in html


def test_candidate_portal_normalizes_primary_and_additional_skill_display(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    principal = _candidate_principal()
    monkeypatch.setattr(orchestrator_app, "_principal_from_request", lambda request: principal)
    monkeypatch.setattr(
        orchestrator_app,
        "_candidate_context",
        lambda request: {
            "candidate_id": "cand_portal_view",
            "candidate": {"candidate_id": "cand_portal_view", "extracted_text": "Resume"},
            "principal": principal,
        },
    )
    monkeypatch.setattr(orchestrator_app, "count_open_jobs", lambda: 1)
    monkeypatch.setattr(orchestrator_app, "count_job_applications", lambda job_id: 2)
    monkeypatch.setattr(
        orchestrator_app,
        "list_open_jobs_for_candidate_paginated",
        lambda candidate_id, page, page_size: [  # noqa: ARG005
            {
                "id": 5,
                "title": "Playwright QA Engineer",
                "description": "Portal rendering test",
                "primary_skills": "playwright, python, qa",
                "additional_skills": "fastapi, sqlite, testing",
                "has_applied": False,
            }
        ],
    )

    client = _ui_client(monkeypatch)
    response = client.get("/ui/candidate/jobs")
    assert response.status_code == 200
    assert "Primary skills: playwright, python, qa" in response.text
    assert "Additional skills: fastapi, sqlite, testing" in response.text
    assert "qafastapi" not in response.text
    assert "Primary skills: None listed" not in response.text


def test_candidate_display_name_falls_back_to_candidate_id_for_resume_blob():
    candidate = {
        "candidate_id": "cand_blob_label",
        "source_type": "text",
        "extracted_text": "Senior QA automation engineer focused on Playwright and Python.\nSkills\nPlaywright, Python, SQL",
    }

    assert orchestrator_app._candidate_display_name(candidate) == "cand_blob_label"


def test_candidate_display_name_uses_name_header_when_resume_provides_one():
    candidate = {
        "candidate_id": "cand_named_label",
        "source_type": "text",
        "extracted_text": "Name: Avery Chen\nSenior QA automation engineer\nSkills\nPlaywright, Python",
    }

    assert orchestrator_app._candidate_display_name(candidate) == "Avery Chen"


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
