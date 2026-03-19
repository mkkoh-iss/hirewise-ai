"""Machine-readable UI contract preservation tests."""
from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "docs" / "UI_CONTRACT_MANIFEST.json"
MANIFEST_MD_PATH = REPO_ROOT / "docs" / "UI_CONTRACT_MANIFEST.md"


def _ui_client(monkeypatch) -> TestClient:
    api_key = "u" * 24
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", api_key)
    return TestClient(orchestrator_app.app, headers={"X-API-Key": api_key})


def _load_manifest() -> dict[str, object]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _route_method_pairs() -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for route in orchestrator_app.app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        for method in methods:
            pairs.add((path, str(method).upper()))
    return pairs


def test_manifest_file_is_valid_and_backed_by_markdown_doc():
    manifest = _load_manifest()
    markdown_text = MANIFEST_MD_PATH.read_text(encoding="utf-8")

    assert manifest.get("version")
    assert isinstance(manifest.get("entry_routes"), list)
    assert isinstance(manifest.get("mutating_form_actions"), list)
    assert isinstance(manifest.get("destructive_form_actions"), list)
    assert isinstance(manifest.get("query_and_hidden_fields"), dict)
    assert isinstance(manifest.get("selector_snippets"), dict)

    for route in manifest["entry_routes"]:
        assert route in markdown_text
    for action in manifest["mutating_form_actions"]:
        assert action in markdown_text
    for action in manifest["destructive_form_actions"]:
        assert action in markdown_text


def test_manifest_routes_are_registered():
    manifest = _load_manifest()
    route_pairs = _route_method_pairs()

    for route in manifest["entry_routes"]:
        assert (route, "GET") in route_pairs
    for action in manifest["mutating_form_actions"]:
        assert (action, "POST") in route_pairs


def test_manifest_hidden_fields_and_filters_are_present(monkeypatch, tmp_path):
    manifest = _load_manifest()
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    client = _ui_client(monkeypatch)

    screenings = client.get("/ui/admin/screenings")
    assert screenings.status_code == 200
    screenings_html = screenings.text
    for field_name in manifest["query_and_hidden_fields"]["admin_workspace"]:
        assert f'name="{field_name}"' in screenings_html

    jobs = client.get("/ui/admin/jobs")
    assert jobs.status_code == 200
    jobs_html = jobs.text
    for field_name in manifest["query_and_hidden_fields"]["jobs_filters"]:
        assert f'name="{field_name}"' in jobs_html

    candidates = client.get("/ui/admin/candidates")
    assert candidates.status_code == 200
    candidates_html = candidates.text
    for field_name in manifest["query_and_hidden_fields"]["candidates_filters"]:
        assert f'name="{field_name}"' in candidates_html

    candidate_apps = client.get("/ui/candidate/applications")
    assert candidate_apps.status_code == 200
    candidate_apps_html = candidate_apps.text
    for field_name in manifest["query_and_hidden_fields"]["candidate_filters"]:
        assert f'name="{field_name}"' in candidate_apps_html


def test_manifest_selector_snippets_render_on_ui_surfaces(monkeypatch, tmp_path):
    manifest = _load_manifest()
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    for index in range(2):
        job = orchestrator_db.create_job(
            title=f"Contract Job {index}",
            description="Contract coverage",
            mandatory_skills=[],
            preferred_skills=[],
            structured_requirements={"mandatory_skills": [], "preferred_skills": []},
        )
        candidate_id = f"cand_contract_{index}"
        orchestrator_db.create_candidate(candidate_id, "text", "Resume")
        screening = orchestrator_db.create_screening_job(job["id"], candidate_id)
        screening_result = {
            "candidate_id": candidate_id,
            "job_id": str(job["id"]),
            "action": "ESCALATE",
            "score": 0.5,
            "explanation": "Contract manifest selector coverage",
            "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
            "should_escalate": True,
        }
        orchestrator_db.set_screening_job_result(
            screening["id"],
            {"screening_result": screening_result},
            trace_id=f"trace-contract-{index}",
        )
        orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    client = _ui_client(monkeypatch)

    dashboard = client.get("/ui")
    assert dashboard.status_code == 200
    dashboard_html = dashboard.text

    screenings = client.get("/ui/admin/screenings?screening_page_size=1&review_page_size=1")
    assert screenings.status_code == 200
    screenings_html = screenings.text

    detail = client.get("/ui/admin/screenings/1")
    assert detail.status_code == 200
    detail_html = detail.text

    jobs = client.get("/ui/admin/jobs")
    assert jobs.status_code == 200
    jobs_html = jobs.text

    candidates = client.get("/ui/admin/candidates")
    assert candidates.status_code == 200
    candidates_html = candidates.text

    jobs_empty = client.get("/ui/admin/jobs?job_query=__contract_missing__")
    assert jobs_empty.status_code == 200
    jobs_empty_html = jobs_empty.text

    for snippet in manifest["selector_snippets"]["navigation_and_shell"]:
        assert snippet in jobs_html
    for snippet in manifest["selector_snippets"]["admin_workspace"]:
        assert snippet in (screenings_html + detail_html)
    for snippet in manifest["selector_snippets"]["command_palette_and_loading"]:
        assert snippet in jobs_html
    for snippet in manifest["selector_snippets"]["empty_and_feedback"]:
        assert snippet in jobs_empty_html
    combined_html = dashboard_html + jobs_html + candidates_html
    for snippet in manifest["selector_snippets"]["destructive_confirmation"]:
        assert snippet in combined_html
    for snippet in manifest["selector_snippets"]["policy_and_telemetry"]:
        assert snippet in jobs_html

    html_by_action = {
        "/ui/jobs/delete": jobs_html,
        "/ui/candidates/purge": candidates_html,
        "/ui/screenings/delete": screenings_html,
    }
    for action in manifest["destructive_form_actions"]:
        rendered_html = html_by_action[action]
        forms = re.findall(rf'<form[^>]*action="{re.escape(action)}"[^>]*>', rendered_html)
        assert forms, f"Expected at least one rendered destructive form for {action}"
        for opening_tag in forms:
            assert 'data-destructive-confirm="true"' in opening_tag, (
                f"Destructive form {action} is missing data-destructive-confirm=true"
            )
    assert re.search(r'aria-current="page"', jobs_html)
