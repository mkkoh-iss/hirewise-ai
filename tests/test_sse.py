import base64
import json
import socket

from fastapi.testclient import TestClient

import services.sse.app as sse_module
from services.sse.app import app as sse_app
from services.sse.deliberation import build_recommendation as build_recommendation_impl
from services.sse.storage import load_artifact
from shared.canonical import canonical_dumps, digest_sha256_hex


def _get_constitution_hash(version: str = "1.0.0") -> str:
    artifact = load_artifact(version)
    if artifact is None:
        return "c" * 64
    return digest_sha256_hex(canonical_dumps(artifact).encode("utf-8"))


def _build_request() -> dict:
    constitution_hash = _get_constitution_hash()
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
        "evaluation_context": {
            "constitution_version": "1.0.0",
            "constitution_hash": constitution_hash,
            "sse_version": "1.0.0",
            "config_hash": constitution_hash,
            "feature_flags": {"group_blind": True},
            "jurisdiction": "US",
        },
    }


def test_evaluate_and_replay_deterministic() -> None:
    with TestClient(sse_app) as client:
        payload = _build_request()

        first = client.post("/sse/evaluate", json=payload)
        assert first.status_code == 200
        envelope = first.json()["envelope"]

        package_bytes = base64.b64decode(envelope["package_bytes"])
        package = json.loads(package_bytes.decode("utf-8"))
        assert package["decision"] in {"ACCEPT", "REJECT", "ESCALATE"}
        assert "decision_summary" in package
        assert package["decision_summary"]["paragraph"]
        assert package["decision_summary"]["summary_source"] == "signed_deterministic"
        assert "debate_transcript" in package
        transcript = package["debate_transcript"]
        assert transcript["challenge_minimum_satisfied"] is True
        assert len(transcript["independent_claims"]) == 8
        # Two deterministic challenges per agent in round 2.
        assert len(transcript["challenges"]) == 16
        assert len(transcript["rebuttals"]) == 16

        replay = client.post("/sse/replay", json={**payload, "expected_envelope": envelope})
        assert replay.status_code == 200
        assert replay.json()["diff"]["matches_expected"] is True


def test_buzzword_penalty_only_affects_confidence_not_merit_reject_path() -> None:
    payload = {
        "job_package": {
            "job_id": 2,
            "job_family": "engineering",
            "stage": "application",
            "requirements": {"mandatory_skills": ["python"], "preferred_skills": ["fastapi"]},
            "role_success_profile": {"impact": "high"},
            "created_at": "2026-02-22T00:00:00+00:00",
        },
        "candidate_package": {
            "candidate_id": "cand-buzzword-1",
            "resume_artifacts": [
                {
                    "text": (
                        "Python FastAPI engineer with delivery experience. "
                        "Results-driven innovative ninja guru disruptive synergy world-class leader."
                    )
                }
            ],
            "portfolio_links": ["https://example.com/portfolio"],
            "application_metadata": {},
            "stage_inputs": {},
        },
        "evaluation_context": {
            "constitution_version": "1.0.0",
            "constitution_hash": _get_constitution_hash(),
            "sse_version": "1.0.0",
            "config_hash": _get_constitution_hash(),
            "feature_flags": {"group_blind": True},
            "jurisdiction": "US",
        },
    }

    with TestClient(sse_app) as client:
        response = client.post("/sse/evaluate", json=payload)
        assert response.status_code == 200
        envelope = response.json()["envelope"]
        package = json.loads(base64.b64decode(envelope["package_bytes"]).decode("utf-8"))
        scores = package["score_components"]
        assert float(scores["buzzword_penalty"]) > 0.0
        assert float(scores["merit_score"]) > 0.0
        # Buzzwords alone cannot trigger outright reject when merit is positive.
        assert package["decision"] in {"ACCEPT", "ESCALATE"}


def test_evaluate_rejects_invalid_decision_summary(monkeypatch) -> None:
    payload = _build_request()

    def _invalid_summary_builder(*, job_package, candidate_package, constitution_hash, policy):
        recommendation = build_recommendation_impl(
            job_package=job_package,
            candidate_package=candidate_package,
            constitution_hash=constitution_hash,
            policy=policy,
        )
        summary = recommendation.decision_summary.model_copy(
            update={
                "paragraph": "Decision ESCALATE is final.",
                "claim_refs": [],
                "unknown_refs": [],
            }
        )
        return recommendation.model_copy(update={"decision_summary": summary})

    monkeypatch.setattr("services.sse.app.build_recommendation", _invalid_summary_builder)

    with TestClient(sse_app) as client:
        response = client.post("/sse/evaluate", json=payload)
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["error_code"] == "CONSTITUTION_VALIDATION_FAILED"
        violations = detail["violations"]
        assert "decision_summary_claim_refs_missing" in violations
        assert "decision_summary_unknown_refs_missing" in violations


def test_validate_links_rejects_unsafe_targets() -> None:
    with TestClient(sse_app) as client:
        response = client.post(
            "/sse/validate-links",
            json={
                "links": [
                    "http://127.0.0.1:8000/private",
                    "http://10.10.10.10/private",
                ]
            },
        )
        assert response.status_code == 200
        items = response.json()["items"]
        assert len(items) == 2
        assert all(item["healthy"] is False for item in items)
        assert all(item["unknown_marker"] == "UNSAFE_TARGET" for item in items)


def test_validate_links_allows_localhost_urls(monkeypatch) -> None:
    monkeypatch.setattr(sse_module, "_safe_fetch_status", lambda _url: (200, ""))
    with TestClient(sse_app) as client:
        response = client.post(
            "/sse/validate-links",
            json={"links": ["http://localhost:8102/health"]},
        )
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


def test_evaluate_v2_requires_internal_auth(monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "token-123")
    with TestClient(sse_app) as client:
        response = client.post("/sse/evaluate-v2", json=_build_request())
        assert response.status_code == 401


def test_evaluate_v2_and_stream_emit_deliberation_events(monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "token-123")
    monkeypatch.setattr("services.sse.deliberation_v2.get_openai_client", lambda: None)
    monkeypatch.setattr("services.sse.deliberation_v2.get_openai_client_with_timeout", lambda _timeout=None: None)
    headers = {"X-Internal-Service-Token": "token-123"}

    with TestClient(sse_app) as client:
        payload = _build_request()
        evaluate_response = client.post("/sse/evaluate-v2", json=payload, headers=headers)
        assert evaluate_response.status_code == 200
        package = evaluate_response.json()["package"]
        assert package["decision"] in {"ACCEPT", "REJECT", "ESCALATE"}
        assert "deliberation_v2" in package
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
        assert "signed_package_ready" in observed_events
        assert "final_result" in observed_events
