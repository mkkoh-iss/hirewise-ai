"""UI pipeline step rendering tests."""
from __future__ import annotations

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
    assert "const agentMeta =" in html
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

    assert 'action="/ui/jobs/archive"' in html
    assert 'action="/ui/jobs/delete"' in html
    assert 'action="/ui/candidates/archive"' in html
    assert 'action="/ui/candidates/purge"' in html
    assert 'action="/ui/screenings/archive"' in html
    assert 'action="/ui/screenings/delete"' in html
    assert 'name="candidate_ids"' in html
    assert 'id="candidate-ids-select"' in html
    assert "multiple" in html
    assert 'data-screening-stage' in html
    assert 'data-screening-final-action' in html
    assert 'data-screening-review-state' in html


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
        },
    )
    assert response.status_code == 200
    assert 'action="/ui/reviews/resolve"' in response.text
    assert "Invalid CSRF token" in response.text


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
    load = client.get("/ui")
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
    load = client.get("/ui")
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
