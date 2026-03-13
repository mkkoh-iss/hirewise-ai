from __future__ import annotations

import json

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
import services.orchestrator.tasks as orchestrator_tasks
from services.orchestrator.recommendation_trust import (
    RECOMMENDATION_STATUS_TRUSTED,
    RecommendationVerification,
)
from shared.restricted_reasoning import encrypt_restricted_payload


def _configure_timeline_db(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "timeline.db")
    orchestrator_db.init_db()


def _seed_screening_with_timeline(monkeypatch, tmp_path, candidate_id: str = "cand-timeline"):
    _configure_timeline_db(monkeypatch, tmp_path)

    job = orchestrator_db.create_job(
        title="Backend Engineer",
        description="Build APIs",
        mandatory_skills=["python"],
        preferred_skills=["fastapi"],
        structured_requirements={"mandatory_skills": ["python"], "preferred_skills": ["fastapi"]},
    )
    if not orchestrator_db.get_candidate(candidate_id, include_archived=True):
        orchestrator_db.create_candidate(candidate_id, "text", "Python FastAPI")
    screening = orchestrator_db.create_screening_job(job["id"], candidate_id)

    orchestrator_db.append_screening_timeline_event(
        screening_id=screening["id"],
        phase="pipeline",
        event_type="stage_marker",
        payload={"stage": "matching"},
        visibility="STRUCTURED",
    )
    orchestrator_db.append_screening_timeline_event(
        screening_id=screening["id"],
        phase="initial_analysis",
        event_type="agent_assessment",
        payload={
            "agent": "matching",
            "score": 0.72,
            "confidence": 0.81,
            "rationale": "summary",
            "reason_codes": ["SKILL_SIGNAL_PRESENT"],
            "model_version": "gpt-5.4-2026-03-05",
            "persona_version": "matching_v1",
            "started_at": "2026-03-01T00:00:00+00:00",
            "completed_at": "2026-03-01T00:00:01+00:00",
        },
        visibility="RESTRICTED",
        raw_ciphertext=encrypt_restricted_payload("Sensitive rationale details"),
    )
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {
            "screening_result": {
                "candidate_id": candidate_id,
                "job_id": str(job["id"]),
                "action": "ESCALATE",
                "score": 0.0,
                "explanation": "timeline seeded",
                "reasoning_trace": {},
                "should_escalate": True,
            }
        },
        trace_id="trace-timeline-seed",
    )
    return screening


def _seed_screening(monkeypatch, tmp_path):
    _configure_timeline_db(monkeypatch, tmp_path)

    job = orchestrator_db.create_job(
        title="Backend Engineer",
        description="Build APIs",
        mandatory_skills=["python"],
        preferred_skills=["fastapi"],
        structured_requirements={"mandatory_skills": ["python"], "preferred_skills": ["fastapi"]},
    )
    orchestrator_db.create_candidate("cand-timeline", "text", "Python FastAPI")
    return orchestrator_db.create_screening_job(job["id"], "cand-timeline")


def _seed_screening_with_visibility_mix(monkeypatch, tmp_path, candidate_id: str):
    screening = _seed_screening_with_timeline(monkeypatch, tmp_path, candidate_id=candidate_id)
    orchestrator_db.append_screening_timeline_event(
        screening_id=screening["id"],
        phase="conflict_resolution",
        event_type="conflict_recorded",
        payload={
            "summary": "Temporary disagreement about evidence quality.",
            "severity": "NORMAL",
            "unresolved": True,
        },
        visibility="STRUCTURED",
    )
    return screening


def _candidate_auth_headers(client: TestClient, email: str) -> tuple[dict[str, str], str]:
    register = client.post(
        "/api/auth/register",
        json={"email": email, "password": "StrongPass!123", "role": orchestrator_app.CANDIDATE_ROLE},
    )
    assert register.status_code == 200
    login = client.post("/api/auth/login", json={"email": email, "password": "StrongPass!123"})
    assert login.status_code == 200
    access_token = login.json()["session"]["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}
    health = client.get("/api/candidate/health", headers=headers)
    assert health.status_code == 200
    return headers, str(health.json()["candidate_id"])


def test_timeline_fetch_redacts_raw_ciphertext(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-key")
    screening = _seed_screening_with_timeline(monkeypatch, tmp_path)

    client = TestClient(orchestrator_app.app)
    response = client.get(f"/api/screenings/{screening['id']}/timeline?after_seq=0&limit=10")

    assert response.status_code == 200
    payload = response.json()
    assert payload["screening_id"] == screening["id"]
    assert payload["count"] == 2
    assert payload["next_after_seq"] == 2
    assert "raw_ciphertext" not in payload["items"][1]
    assert payload["items"][1]["event_type"] == "agent_assessment"
    assert payload["items"][0]["event_model_version"] == orchestrator_db.TIMELINE_EVENT_MODEL_VERSION
    assert payload["items"][0]["standard_event_type"] == "workflow.stage.started"
    assert payload["items"][0]["visibility_class"] == orchestrator_db.TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE
    assert payload["items"][0]["progress"]["stage_index"] == 3
    assert payload["items"][0]["progress"]["stage_total"] == 7
    assert payload["items"][0]["payload"]["phase_progress"] == "stage 3/7"
    assert payload["items"][0]["workflow_id"] == screening["workflow_id"]
    assert payload["items"][0]["public_workflow_id"] == screening["public_workflow_id"]
    assert payload["items"][0]["payload"]["workflow_state"] == "pending"
    assert payload["items"][1]["reason_codes"] == ["SKILL_SIGNAL_PRESENT"]
    assert payload["items"][1]["visibility_class"] == orchestrator_db.TIMELINE_VISIBILITY_SCOPE_INTERNAL_FULL
    assert payload["items"][1]["standard_event_type"] == "deliberation.assessment.recorded"
    assert payload["items"][1]["provenance"]["model_version"] == "gpt-5.4-2026-03-05"
    assert payload["items"][1]["provenance"]["persona_version"] == "matching_v1"


def test_timeline_stream_respects_last_event_id(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-key")
    screening = _seed_screening_with_timeline(monkeypatch, tmp_path)

    client = TestClient(orchestrator_app.app)
    with client.stream(
        "GET",
        f"/api/screenings/{screening['id']}/timeline/stream?after_seq=0",
        headers={"Last-Event-ID": "1"},
    ) as response:
        assert response.status_code == 200
        data_line = ""
        event_name = ""
        for raw_line in response.iter_lines():
            line = raw_line.decode("utf-8") if isinstance(raw_line, bytes) else str(raw_line)
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            if line.startswith("data:") and event_name != "heartbeat":
                data_line = line.split(":", 1)[1].strip()
                break

    assert event_name == "agent_assessment"
    event_payload = json.loads(data_line)
    assert event_payload["seq"] == 2
    assert event_payload["workflow_id"] == screening["workflow_id"]
    assert event_payload["public_workflow_id"] == screening["public_workflow_id"]
    assert event_payload["payload"]["workflow_state"] == "pending"


def test_timeline_stream_uses_ui_events_rate_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-key")
    monkeypatch.setenv("RATE_LIMIT_UI_EVENTS", "2/minute")
    orchestrator_app.limiter.reset()
    screening = _seed_screening_with_timeline(monkeypatch, tmp_path)

    client = TestClient(orchestrator_app.app)
    try:
        with client.stream("GET", f"/api/screenings/{screening['id']}/timeline/stream?after_seq=0") as response:
            assert response.status_code == 200
            assert next(response.iter_lines())

        with client.stream("GET", f"/api/screenings/{screening['id']}/timeline/stream?after_seq=0") as response:
            assert response.status_code == 200
            assert next(response.iter_lines())

        limited = client.get(
            f"/api/screenings/{screening['id']}/timeline/stream?after_seq=0",
            headers={"Accept": "text/event-stream"},
        )
        assert limited.status_code == 429
    finally:
        orchestrator_app.limiter.reset()


def test_get_screening_uses_ui_events_rate_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("RATE_LIMIT_UI_EVENTS", "2/minute")
    screening = _seed_screening(monkeypatch, tmp_path)
    api_key = "u" * 24
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", api_key)
    orchestrator_app.limiter.reset()

    client = TestClient(orchestrator_app.app, headers={"X-API-Key": api_key})
    try:
        first = client.get(f"/api/screenings/{screening['id']}?include_result=1")
        assert first.status_code == 200

        second = client.get(f"/api/screenings/{screening['id']}?include_result=1")
        assert second.status_code == 200

        limited = client.get(f"/api/screenings/{screening['id']}?include_result=1")
        assert limited.status_code == 429
    finally:
        orchestrator_app.limiter.reset()


def test_timeline_raw_requires_admin_and_returns_decrypted_text(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-key")
    screening = _seed_screening_with_timeline(monkeypatch, tmp_path)

    client = TestClient(orchestrator_app.app)
    allowed = client.get(f"/api/admin/screenings/{screening['id']}/timeline/raw?reason=debug")
    assert allowed.status_code == 200
    payload = allowed.json()
    assert payload["count"] == 2
    assert payload["items"][1]["raw_text"]
    assert "Sensitive rationale details" in payload["items"][1]["raw_text"]
    audit_events = orchestrator_db.list_audit_chain_events(
        event_types=["SCREENING_TIMELINE_RAW_ACCESSED"],
        limit=5,
    )
    assert len(audit_events) == 1
    assert int(audit_events[0]["payload"]["screening_id"]) == int(screening["id"])


def test_screening_detail_page_does_not_emit_raw_timeline_audit_event(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-key")
    screening = _seed_screening_with_timeline(monkeypatch, tmp_path)
    api_key = "u" * 24
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", api_key)

    client = TestClient(orchestrator_app.app, headers={"X-API-Key": api_key})
    response = client.get(f"/ui/admin/screenings/{int(screening['id'])}")

    assert response.status_code == 200
    audit_events = orchestrator_db.list_audit_chain_events(
        event_types=["SCREENING_TIMELINE_RAW_ACCESSED"],
        limit=5,
    )
    assert audit_events == []


def test_timeline_candidate_view_filters_to_candidate_safe_events(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-key")
    _configure_timeline_db(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    headers, candidate_id = _candidate_auth_headers(client, "candidate.timeline.view@example.com")
    screening = _seed_screening_with_visibility_mix(monkeypatch, tmp_path, candidate_id)

    response = client.get(f"/api/screenings/{screening['public_id']}/timeline?after_seq=0&limit=10", headers=headers)

    assert response.status_code == 200
    payload = response.json()
    assert payload["visibility_scope"] == orchestrator_db.TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE
    assert payload["count"] == 1
    event = payload["items"][0]
    assert event["event_type"] == "stage_marker"
    assert event["visibility_class"] == orchestrator_db.TIMELINE_VISIBILITY_SCOPE_CANDIDATE_SAFE
    assert event["public_workflow_id"] == screening["public_workflow_id"]
    assert event["workflow_state"] == "pending"
    assert "workflow_id" not in event
    assert "reason_codes" not in event
    assert "provenance" not in event
    assert event["payload"]["stage"] == "matching"
    assert event["payload"]["phase_progress"] == "stage 3/7"
    assert event["payload"]["progress"]["stage_index"] == 3


def test_timeline_candidate_stream_skips_hidden_events_after_cursor(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-key")
    _configure_timeline_db(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    headers, candidate_id = _candidate_auth_headers(client, "candidate.timeline.stream@example.com")
    screening = _seed_screening_with_visibility_mix(monkeypatch, tmp_path, candidate_id)

    with client.stream(
        "GET",
        f"/api/screenings/{screening['public_id']}/timeline/stream?after_seq=0",
        headers={**headers, "Last-Event-ID": "1"},
    ) as response:
        assert response.status_code == 200
        event_name = ""
        data_line = ""
        for raw_line in response.iter_lines():
            line = raw_line.decode("utf-8") if isinstance(raw_line, bytes) else str(raw_line)
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            if line.startswith("data:"):
                data_line = line.split(":", 1)[1].strip()
                break

    assert event_name == "heartbeat"
    heartbeat = json.loads(data_line)
    assert heartbeat["event_type"] == "heartbeat"
    assert heartbeat["seq"] == 1
    assert heartbeat["screening_public_id"] == screening["public_id"]


def test_timeline_raw_rejects_candidate_access(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-key")
    _configure_timeline_db(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    headers, candidate_id = _candidate_auth_headers(client, "candidate.timeline.raw@example.com")
    screening = _seed_screening_with_timeline(monkeypatch, tmp_path, candidate_id)

    response = client.get(
        f"/api/admin/screenings/{screening['public_id']}/timeline/raw?reason=debug",
        headers=headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"]["error_code"] == "ROLE_FORBIDDEN"


def test_timeline_raw_falls_back_to_remarks_summary_when_rationale_blank(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "timeline-key")
    screening = _seed_screening(monkeypatch, tmp_path)
    verification = RecommendationVerification(
        trusted=True,
        verification_status=RECOMMENDATION_STATUS_TRUSTED,
        errors=[],
        package={
            "package_id": "pkg-raw-fallback",
            "decision": "ACCEPT",
            "deliberation_v3": {
                "model_version": "gpt-5.4-2026-03-05",
                "reasoning_effort": "xhigh",
                "rounds": [],
                "council_assessments": [
                    {
                        "assessment_id": "a1",
                        "agent": "matching",
                        "role": "Matching",
                        "phase": "initial_analysis",
                        "domain_lens": "matching",
                        "strengths": [],
                        "weaknesses": [],
                        "risks": [],
                        "tradeoffs": [],
                        "ambiguities": [],
                        "evidence_refs": ["claim-1"],
                        "recommendation": "ACCEPT",
                        "score_snapshot": 0.8,
                        "confidence_snapshot": 0.8,
                        "remarks_summary": "Fallback remarks summary",
                        "rationale": "",
                        "unresolved_concerns": [],
                    }
                ],
                "challenges": [],
                "rebuttals": [],
                "recommendation_revisions": [],
                "conflicts": [],
                "consensus": None,
                "timeline_cursor": None,
                "shadow_comparison": {},
            },
        },
        package_id="pkg-raw-fallback",
        sse_version="2.0.0",
    )
    result = {"screening_result": {"reasoning_trace": {}}, "trace": {}}

    orchestrator_tasks._persist_deliberation_v2_timeline(
        screening_id=screening["id"],
        verification=verification,
        result=result,
    )

    client = TestClient(orchestrator_app.app)
    response = client.get(f"/api/admin/screenings/{screening['id']}/timeline/raw?reason=debug")

    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    assert payload["items"][0]["event_type"] == "agent_assessment"
    assert payload["items"][0]["raw_text"] == "Fallback remarks summary"
