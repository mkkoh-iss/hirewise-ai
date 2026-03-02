from __future__ import annotations

import json

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from shared.restricted_reasoning import encrypt_restricted_payload


def _seed_screening_with_timeline(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "timeline.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Backend Engineer",
        description="Build APIs",
        mandatory_skills=["python"],
        preferred_skills=["fastapi"],
        structured_requirements={"mandatory_skills": ["python"], "preferred_skills": ["fastapi"]},
    )
    orchestrator_db.create_candidate("cand-timeline", "text", "Python FastAPI")
    screening = orchestrator_db.create_screening_job(job["id"], "cand-timeline")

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
        payload={"agent": "matching", "score": 0.72, "confidence": 0.81, "rationale": "summary"},
        visibility="RESTRICTED",
        raw_ciphertext=encrypt_restricted_payload("Sensitive rationale details"),
    )
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {
            "screening_result": {
                "candidate_id": "cand-timeline",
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
