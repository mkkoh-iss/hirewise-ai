"""UI pagination behavior tests for hybrid offset/keyset navigation."""
from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _ui_client(monkeypatch) -> TestClient:
    api_key = "u" * 24
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", api_key)
    return TestClient(orchestrator_app.app, headers={"X-API-Key": api_key})


def _seed_screenings_and_reviews(count: int) -> None:
    job = orchestrator_db.create_job(
        title="UI Pagination Job",
        description="UI Pagination Description",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    for index in range(count):
        candidate_id = f"cand_ui_pagination_{index}"
        orchestrator_db.create_candidate(candidate_id, "text", f"Resume {index}")
        screening = orchestrator_db.create_screening_job(job["id"], candidate_id)
        screening_result = {
            "candidate_id": candidate_id,
            "job_id": str(job["id"]),
            "action": "ESCALATE",
            "score": 70.0 + index,
            "explanation": "Needs review",
            "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
            "should_escalate": True,
        }
        orchestrator_db.set_screening_job_result(
            screening["id"],
            {"screening_result": screening_result},
            trace_id=f"trace-ui-pagination-{index}",
        )
        orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)


def _extract_href(html_body: str, link_id: str) -> str:
    match = re.search(rf'id="{re.escape(link_id)}"[^>]*href="([^"]+)"', html_body)
    if not match:
        raise AssertionError(f"missing link with id={link_id}")
    return html.unescape(match.group(1))


def _extract_hidden_value(html_body: str, field_name: str) -> str:
    match = re.search(
        rf'name="{re.escape(field_name)}" value="([^"]*)"',
        html_body,
    )
    if not match:
        raise AssertionError(f"missing hidden field {field_name}")
    return html.unescape(match.group(1))


def _extract_screening_ids(html_body: str) -> list[int]:
    return [int(raw) for raw in re.findall(r'data-screening-id="(\d+)"', html_body)]


def test_ui_screening_review_pagination_uses_offset_under_threshold(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "KEYSET_OFFSET_THRESHOLD_ROWS", 5000)
    _seed_screenings_and_reviews(3)

    client = _ui_client(monkeypatch)
    screenings = client.get("/ui/admin/screenings?screening_page=1&screening_page_size=1")
    assert screenings.status_code == 200
    screenings_html = screenings.text

    assert 'data-screening-mode="offset"' in screenings_html
    screening_next_href = _extract_href(screenings_html, "screening-next-link")
    screening_params = parse_qs(urlparse(screening_next_href).query)
    assert screening_params["screening_page"] == ["2"]
    assert "screening_cursor" not in screening_params

    reviews = client.get("/ui/admin/reviews?review_page=1&review_page_size=1")
    assert reviews.status_code == 200
    reviews_html = reviews.text

    assert 'data-review-mode="offset"' in reviews_html
    review_next_href = _extract_href(reviews_html, "review-next-link")
    review_params = parse_qs(urlparse(review_next_href).query)
    assert review_params["review_page"] == ["2"]
    assert "review_cursor" not in review_params


def test_ui_screening_threshold_crossing_switches_to_keyset(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "KEYSET_OFFSET_THRESHOLD_ROWS", 0)
    _seed_screenings_and_reviews(3)

    client = _ui_client(monkeypatch)
    response = client.get("/ui/admin/screenings?screening_page=2&screening_page_size=1")
    assert response.status_code == 200
    html_body = response.text

    assert 'data-screening-mode="keyset"' in html_body
    assert "Screenings page request exceeded offset threshold (0); switched to cursor pagination." in html_body

    screening_next_href = _extract_href(html_body, "screening-next-link")
    screening_params = parse_qs(urlparse(screening_next_href).query)
    assert screening_params["screening_page"] == ["1"]
    assert screening_params["screening_cursor"][0]
    assert screening_params["screening_cursor_stack"][0]


def test_ui_screening_keyset_prev_next_navigation_is_stable(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "KEYSET_OFFSET_THRESHOLD_ROWS", 0)
    _seed_screenings_and_reviews(4)

    client = _ui_client(monkeypatch)
    first_page = client.get("/ui/admin/screenings?screening_page=2&screening_page_size=1")
    assert first_page.status_code == 200
    first_ids = _extract_screening_ids(first_page.text)
    assert len(first_ids) == 1

    next_href = _extract_href(first_page.text, "screening-next-link")
    second_page = client.get(next_href)
    assert second_page.status_code == 200
    second_ids = _extract_screening_ids(second_page.text)
    assert len(second_ids) == 1
    assert first_ids[0] != second_ids[0]
    assert 'data-screening-mode="keyset"' in second_page.text

    prev_href = _extract_href(second_page.text, "screening-prev-link")
    third_page = client.get(prev_href)
    assert third_page.status_code == 200
    third_ids = _extract_screening_ids(third_page.text)
    assert third_ids == first_ids


def test_ui_invalid_cursor_inputs_are_recovered_safely(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    _seed_screenings_and_reviews(1)

    client = _ui_client(monkeypatch)
    screenings = client.get(
        "/ui/admin/screenings?screening_cursor=not-base64&screening_cursor_stack=not-base64"
    )
    assert screenings.status_code == 200
    screenings_html = screenings.text

    assert "Screenings pagination cursor is invalid; showing first page." in screenings_html
    assert "Screenings pagination history is invalid; reset cursor navigation." in screenings_html

    reviews = client.get(
        "/ui/admin/reviews?review_cursor=not-base64&review_cursor_stack=not-base64"
    )
    assert reviews.status_code == 200
    reviews_html = reviews.text
    assert "Reviews pagination cursor is invalid; showing first page." in reviews_html
    assert "Reviews pagination history is invalid; reset cursor navigation." in reviews_html


def test_ui_review_resolve_preserves_cursor_state(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "KEYSET_OFFSET_THRESHOLD_ROWS", 0)
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    _seed_screenings_and_reviews(3)

    client = _ui_client(monkeypatch)
    screenings_first = client.get("/ui/admin/screenings?screening_page=2&screening_page_size=1")
    assert screenings_first.status_code == 200
    screenings_second = client.get(_extract_href(screenings_first.text, "screening-next-link"))
    assert screenings_second.status_code == 200
    screenings_second_html = screenings_second.text

    reviews_first = client.get("/ui/admin/reviews?review_page=2&review_page_size=1")
    assert reviews_first.status_code == 200
    reviews_second = client.get(_extract_href(reviews_first.text, "review-next-link"))
    assert reviews_second.status_code == 200
    reviews_second_html = reviews_second.text

    screening_cursor = _extract_hidden_value(screenings_second_html, "screening_cursor")
    screening_cursor_stack = _extract_hidden_value(screenings_second_html, "screening_cursor_stack")
    assert screening_cursor
    assert screening_cursor_stack
    review_cursor = _extract_hidden_value(reviews_second_html, "review_cursor")
    review_cursor_stack = _extract_hidden_value(reviews_second_html, "review_cursor_stack")
    assert review_cursor
    assert review_cursor_stack

    response = client.post(
        "/ui/reviews/resolve",
        data={
            "csrf_token": _extract_hidden_value(reviews_second_html, "csrf_token"),
            "review_id": _extract_hidden_value(reviews_second_html, "review_id"),
            "reviewer_action": "ACCEPT",
            "reviewer_id": "reviewer_ui",
            "reviewer_notes": "Approved",
            "job_page": _extract_hidden_value(reviews_second_html, "job_page"),
            "job_page_size": _extract_hidden_value(reviews_second_html, "job_page_size"),
            "candidate_page": _extract_hidden_value(reviews_second_html, "candidate_page"),
            "candidate_page_size": _extract_hidden_value(reviews_second_html, "candidate_page_size"),
            "screening_page": _extract_hidden_value(screenings_second_html, "screening_page"),
            "screening_page_size": _extract_hidden_value(screenings_second_html, "screening_page_size"),
            "review_page": _extract_hidden_value(reviews_second_html, "review_page"),
            "review_page_size": _extract_hidden_value(reviews_second_html, "review_page_size"),
            "screening_cursor": screening_cursor,
            "screening_cursor_stack": screening_cursor_stack,
            "review_cursor": review_cursor,
            "review_cursor_stack": review_cursor_stack,
            "ui_page_mode": "reviews",
        },
    )
    assert response.status_code == 200
    assert "Human Review Queue" in response.text
    assert 'data-review-mode="keyset"' in response.text
    assert f'name="screening_cursor" value="{screening_cursor}"' in response.text
    assert f'name="screening_cursor_stack" value="{screening_cursor_stack}"' in response.text
    assert f'name="review_cursor" value="{review_cursor}"' in response.text
    assert f'name="review_cursor_stack" value="{review_cursor_stack}"' in response.text


def test_ui_screening_archive_preserves_cursor_state(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "KEYSET_OFFSET_THRESHOLD_ROWS", 0)
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    _seed_screenings_and_reviews(3)

    client = _ui_client(monkeypatch)
    first_page = client.get("/ui/admin/screenings?screening_page=2&screening_page_size=1")
    assert first_page.status_code == 200

    second_page = client.get(_extract_href(first_page.text, "screening-next-link"))
    assert second_page.status_code == 200
    second_html = second_page.text
    screening_ids = _extract_screening_ids(second_html)
    assert len(screening_ids) == 1

    response = client.post(
        "/ui/screenings/archive",
        data={
            "csrf_token": _extract_hidden_value(second_html, "csrf_token"),
            "screening_id": str(screening_ids[0]),
            "job_page": _extract_hidden_value(second_html, "job_page"),
            "job_page_size": _extract_hidden_value(second_html, "job_page_size"),
            "candidate_page": _extract_hidden_value(second_html, "candidate_page"),
            "candidate_page_size": _extract_hidden_value(second_html, "candidate_page_size"),
            "screening_page": _extract_hidden_value(second_html, "screening_page"),
            "screening_page_size": _extract_hidden_value(second_html, "screening_page_size"),
            "screening_cursor": _extract_hidden_value(second_html, "screening_cursor"),
            "screening_cursor_stack": _extract_hidden_value(second_html, "screening_cursor_stack"),
            "review_page": _extract_hidden_value(second_html, "review_page"),
            "review_page_size": _extract_hidden_value(second_html, "review_page_size"),
            "review_cursor": _extract_hidden_value(second_html, "review_cursor"),
            "review_cursor_stack": _extract_hidden_value(second_html, "review_cursor_stack"),
            "ui_page_mode": "screenings",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    redirected = client.get(response.headers["location"])
    assert redirected.status_code == 200
    assert 'data-screening-mode="keyset"' in redirected.text
    assert "Launch Screening Runs" in redirected.text
    assert (
        f'name="screening_cursor" value="{_extract_hidden_value(second_html, "screening_cursor")}"'
        in redirected.text
    )
    assert (
        f'name="screening_cursor_stack" value="{_extract_hidden_value(second_html, "screening_cursor_stack")}"'
        in redirected.text
    )
