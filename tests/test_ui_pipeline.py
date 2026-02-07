"""UI pipeline step rendering tests."""
from __future__ import annotations

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _render_ui_html(monkeypatch, tmp_path, enable_localization: bool, enable_skill_normalization: bool) -> str:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setenv("ENABLE_LOCALIZATION", "true" if enable_localization else "false")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "true" if enable_skill_normalization else "false")

    client = TestClient(orchestrator_app.app)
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

    client = TestClient(orchestrator_app.app)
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
