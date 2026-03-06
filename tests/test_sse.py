from __future__ import annotations

import socket

from fastapi.testclient import TestClient

import services.sse.app as sse_module
from services.sse.app import app as sse_app


def _build_request() -> dict:
    return {
        "job_package": {
            "job_id": 1,
            "job_family": "engineering",
            "stage": "application",
            "requirements": {"mandatory_skills": ["python", "fastapi"], "preferred_skills": ["sql"]},
            "role_success_profile": {"impact": "high"},
            "created_at": "2026-02-22T00:00:00+00:00",
        },
        "candidate_package": {
            "candidate_id": "cand-1",
            "resume_artifacts": [{"text": "Python FastAPI coaching experience mentoring teams"}],
            "portfolio_links": ["https://example.com"],
            "application_metadata": {},
            "stage_inputs": {},
        },
        "deliberation_inputs": {
            "stage_reviews": {},
            "matching_score": {"score": 78.0},
            "fairness_audit": {"fairness_risk": "LOW", "fairness_penalty_points": 0},
            "explanation": {"summary": "Strong fit"},
        },
    }


def _package() -> dict:
    return {
        "package_id": "pkg-sse-1",
        "job_id": 1,
        "candidate_id": "cand-1",
        "stage": "APPLICATION",
        "decision": "ACCEPT",
        "council_recommendation": "ACCEPT",
        "council_confidence": 0.83,
        "score_components": {
            "merit_score": 78.0,
            "fairness_penalty_points": 0.0,
            "adjusted_score": 78.0,
            "confidence_score": 0.83,
        },
        "evidence_ledger": [],
        "unknowns": [],
        "counterfactuals": {
            "requirement_removal": "Would still be viable with one fewer preferred skill.",
            "learnability_assumption": "Can learn the remaining stack quickly.",
            "role_emphasis_shift": "If reliability is emphasized, still above threshold.",
        },
        "fairness_flags": [],
        "override_hints": [],
        "decision_summary": {
            "paragraph": "Decision ACCEPT is supported by the stage reviews and deliberation consensus.",
            "claim_refs": [],
            "unknown_refs": [],
            "fairness_refs": [],
            "policy_ref": "verifier-audit",
            "summary_source": "derived_model",
            "generated_at": "2026-03-01T00:00:00+00:00",
        },
        "deliberation_v2": {
            "model_version": "gpt-5.4-2026-03-05",
            "reasoning_effort": "xhigh",
            "rounds": [
                {"round_index": 1, "phase": "initial_analysis", "started_at": "2026-03-01T00:00:00+00:00", "ended_at": "2026-03-01T00:00:01+00:00", "status": "COMPLETED"},
                {"round_index": 2, "phase": "challenge_rebuttal", "started_at": "2026-03-01T00:00:01+00:00", "ended_at": "2026-03-01T00:00:02+00:00", "status": "COMPLETED"},
                {"round_index": 3, "phase": "recommendation_revision", "started_at": "2026-03-01T00:00:02+00:00", "ended_at": "2026-03-01T00:00:03+00:00", "status": "COMPLETED"},
            ],
            "agent_assessments": [],
            "challenges": [],
            "rebuttals": [],
            "recommendation_revisions": [],
            "disagreements": [],
            "consensus": {
                "decision": "ACCEPT",
                "confidence": 0.83,
                "consensus_summary": "Consensus reached.",
                "supporting_assessment_ids": [],
                "unresolved_disagreement_ids": [],
                "justification_refs": [],
            },
            "timeline_cursor": None,
            "shadow_comparison": {},
        },
        "verifier_refs": ["evt-audit-1"],
        "timeline_events": [],
        "created_at": "2026-03-01T00:00:03+00:00",
    }


def test_evaluate_returns_unsigned_package(monkeypatch) -> None:
    async def _fake_build(_request, *, event_callback=None):
        del event_callback
        return _package()

    monkeypatch.setattr(sse_module, "_build_deliberation_package_v2", _fake_build)

    with TestClient(sse_app) as client:
        response = client.post("/sse/evaluate", json=_build_request())
        assert response.status_code == 200
        payload = response.json()
        assert "envelope" not in payload
        assert payload["package"]["decision"] == "ACCEPT"
        assert payload["package"]["council_recommendation"] == "ACCEPT"
        assert payload["audit_event"]["actor_id"] == "sse"


def test_evaluate_v2_requires_internal_auth(monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "token-123")
    with TestClient(sse_app) as client:
        response = client.post("/sse/evaluate-v2", json=_build_request())
        assert response.status_code == 401


def test_evaluate_v2_and_stream_emit_deliberation_events(monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "token-123")
    headers = {"X-Internal-Service-Token": "token-123"}

    async def _fake_build(_request, *, event_callback=None):
        if event_callback is not None:
            for event_type, phase in (
                ("round_started", "initial_analysis"),
                ("agent_assessment", "initial_analysis"),
                ("challenge", "challenge_rebuttal"),
                ("rebuttal", "challenge_rebuttal"),
                ("recommendation_revision", "recommendation_revision"),
                ("consensus", "consensus"),
                ("package_ready", "consensus"),
            ):
                await event_callback({"event_id": f"evt-{event_type}", "event_type": event_type, "phase": phase, "payload": {"decision": "ACCEPT"}, "created_at": "2026-03-01T00:00:00+00:00"})
        return _package()

    monkeypatch.setattr(sse_module, "_build_deliberation_package_v2", _fake_build)

    with TestClient(sse_app) as client:
        payload = _build_request()
        evaluate_response = client.post("/sse/evaluate-v2", json=payload, headers=headers)
        assert evaluate_response.status_code == 200
        package = evaluate_response.json()["package"]
        assert package["decision"] == "ACCEPT"
        assert len(package["deliberation_v2"]["rounds"]) == 3

        observed_events: list[str] = []
        with client.stream("POST", "/sse/evaluate-v2-stream", json=payload, headers=headers) as stream_response:
            assert stream_response.status_code == 200
            for raw_line in stream_response.iter_lines():
                line = raw_line.decode("utf-8") if isinstance(raw_line, bytes) else str(raw_line)
                if line.startswith("event:"):
                    event_name = line.split(":", 1)[1].strip()
                    observed_events.append(event_name)
                    if event_name == "final_result":
                        break

        assert "round_started" in observed_events
        assert "agent_assessment" in observed_events
        assert "challenge" in observed_events
        assert "rebuttal" in observed_events
        assert "recommendation_revision" in observed_events
        assert "consensus" in observed_events
        assert "package_ready" in observed_events
        assert "final_result" in observed_events


def test_validate_links_rejects_unsafe_targets() -> None:
    with TestClient(sse_app) as client:
        response = client.post(
            "/sse/validate-links",
            json={"links": ["http://127.0.0.1:8000/private", "http://10.10.10.10/private"]},
        )
        assert response.status_code == 200
        items = response.json()["items"]
        assert len(items) == 2
        assert all(item["healthy"] is False for item in items)
        assert all(item["unknown_marker"] == "UNSAFE_TARGET" for item in items)


def test_validate_links_allows_localhost_urls(monkeypatch) -> None:
    monkeypatch.setattr(sse_module, "_safe_fetch_status", lambda _url: (200, ""))
    with TestClient(sse_app) as client:
        response = client.post("/sse/validate-links", json={"links": ["http://localhost:8102/health"]})
        assert response.status_code == 200
        items = response.json()["items"]
        assert len(items) == 1
        assert items[0]["healthy"] is True
        assert items[0]["status_code"] == 200
        assert items[0]["unknown_marker"] == ""


def test_is_safe_public_http_url_rejects_private_dns_resolution(monkeypatch) -> None:
    monkeypatch.setattr(
        sse_module.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, 1, 6, "", ("10.10.10.10", 0))],
    )
    assert sse_module._is_safe_public_http_url("https://example.com") is False


def test_is_safe_public_http_url_allows_localhost_literal() -> None:
    assert sse_module._is_safe_public_http_url("http://localhost:8102/health") is True


def test_is_safe_public_http_url_accepts_public_dns_resolution(monkeypatch) -> None:
    monkeypatch.setattr(
        sse_module.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, 1, 6, "", ("93.184.216.34", 0))],
    )
    assert sse_module._is_safe_public_http_url("https://example.com") is True
