from __future__ import annotations

import socket

import pytest
from fastapi.testclient import TestClient

import services.sse.app as sse_module
import services.sse.deliberation_v2 as deliberation_v2
from services.sse.app import app as sse_app


@pytest.fixture(autouse=True)
def _sse_runtime_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4-2026-03-05")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "false")
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")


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
    deliberation_v3 = {
        "model_version": "gpt-5.4-2026-03-05",
        "reasoning_effort": "xhigh",
        "rounds": [
            {"round_index": 1, "phase": "initial_analysis", "started_at": "2026-03-01T00:00:00+00:00", "ended_at": "2026-03-01T00:00:01+00:00", "status": "COMPLETED"},
            {"round_index": 2, "phase": "challenge_round_1", "started_at": "2026-03-01T00:00:01+00:00", "ended_at": "2026-03-01T00:00:02+00:00", "status": "COMPLETED"},
            {"round_index": 3, "phase": "rebuttal_and_revision", "started_at": "2026-03-01T00:00:02+00:00", "ended_at": "2026-03-01T00:00:03+00:00", "status": "COMPLETED"},
            {"round_index": 4, "phase": "conflict_resolution", "started_at": "2026-03-01T00:00:03+00:00", "ended_at": "2026-03-01T00:00:04+00:00", "status": "COMPLETED"},
            {"round_index": 5, "phase": "consensus", "started_at": "2026-03-01T00:00:04+00:00", "ended_at": "2026-03-01T00:00:05+00:00", "status": "COMPLETED"},
        ],
        "council_assessments": [
            {"assessment_id": "a1", "agent": "job_requirement", "role": "Job Requirement", "phase": "initial_analysis", "domain_lens": "requirements", "strengths": ["clear mandatory skills"], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-1"], "recommendation": "ACCEPT", "score_snapshot": 84.0, "confidence_snapshot": 0.83, "remarks_summary": "Role requirements are well specified.", "rationale": "Mandatory skills are explicit and candidate evidence maps well.", "unresolved_concerns": []},
            {"assessment_id": "a2", "agent": "resume_analysis", "role": "Resume Analysis", "phase": "initial_analysis", "domain_lens": "resume credibility", "strengths": ["direct backend evidence"], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-2"], "recommendation": "ACCEPT", "score_snapshot": 82.0, "confidence_snapshot": 0.82, "remarks_summary": "Resume supports the role.", "rationale": "Resume shows relevant experience and usable evidence.", "unresolved_concerns": []},
            {"assessment_id": "a3", "agent": "matching", "role": "Matching", "phase": "initial_analysis", "domain_lens": "merit scoring", "strengths": ["strong skill overlap"], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-3"], "recommendation": "ACCEPT", "score_snapshot": 78.0, "confidence_snapshot": 0.83, "remarks_summary": "Matching is favorable.", "rationale": "Candidate clears the match threshold with evidence.", "unresolved_concerns": []},
            {"assessment_id": "a4", "agent": "fairness", "role": "Fairness", "phase": "initial_analysis", "domain_lens": "fairness audit", "strengths": ["no protected-criteria risk"], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-4"], "recommendation": "ACCEPT", "score_snapshot": 78.0, "confidence_snapshot": 0.84, "remarks_summary": "Fairness risk is low.", "rationale": "No discriminatory signal appears in the evidence.", "unresolved_concerns": []},
            {"assessment_id": "a5", "agent": "explanation", "role": "Explanation", "phase": "initial_analysis", "domain_lens": "decision narrative", "strengths": ["clear explanation"], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-5"], "recommendation": "ACCEPT", "score_snapshot": 78.0, "confidence_snapshot": 0.83, "remarks_summary": "Explanation is coherent.", "rationale": "The explanation stays close to the evidence.", "unresolved_concerns": []},
            {"assessment_id": "a6", "agent": "escalation", "role": "Escalation", "phase": "initial_analysis", "domain_lens": "routing policy", "strengths": ["automation thresholds satisfied"], "weaknesses": [], "risks": [], "tradeoffs": [], "ambiguities": [], "evidence_refs": ["claim-6"], "recommendation": "ACCEPT", "score_snapshot": 78.0, "confidence_snapshot": 0.83, "remarks_summary": "Automated accept is permissible.", "rationale": "Policy, fairness, and confidence thresholds are satisfied.", "unresolved_concerns": []},
        ],
        "challenges": [
            {"challenge_id": "c1", "round_index": 2, "phase": "challenge_round_1", "challenger_agent": "fairness", "target_agent": "matching", "target_assessment_id": "a3", "challenge_type": "EVIDENCE_GAP", "severity": "NORMAL", "challenge_text": "Confirm that evidence quality justifies the score.", "objection_summary": "Need tighter evidence mapping.", "evidence_refs": ["claim-3"], "recommendation_snapshot": "ACCEPT"},
        ],
        "rebuttals": [
            {"rebuttal_id": "r1", "round_index": 3, "phase": "rebuttal_and_revision", "challenge_id": "c1", "rebutting_agent": "matching", "rebuttal_text": "Evidence mapping is explicit in the resume and job requirement stages.", "resolution": "RESOLVED", "evidence_refs": ["claim-2", "claim-3"], "recommendation_snapshot": "ACCEPT"},
        ],
        "recommendation_revisions": [
            {"revision_id": "rev1", "round_index": 3, "phase": "rebuttal_and_revision", "agent": "matching", "previous_recommendation": "ACCEPT", "new_recommendation": "ACCEPT", "revision_reason": "Challenge was resolved without changing the overall recommendation.", "evidence_refs": ["claim-3"], "key_factors": ["challenge resolved"], "accepted_challenge_ids": ["c1"], "rejected_challenge_ids": [], "previous_score_snapshot": 78.0, "new_score_snapshot": 78.0, "previous_confidence_snapshot": 0.83, "new_confidence_snapshot": 0.83},
        ],
        "conflicts": [
            {"conflict_id": "f1", "round_index": 4, "phase": "conflict_resolution", "summary": "No material disagreement remained after rebuttal.", "agents": ["fairness", "matching"], "severity": "LOW", "unresolved": False, "disputed_points": ["evidence sufficiency"], "human_review_implication": "", "source_challenge_ids": ["c1"]},
        ],
        "consensus": {"decision": "ACCEPT", "confidence": 0.83, "consensus_summary": "Consensus reached after challenge and rebuttal.", "agreement_points": ["Skill overlap is sufficient", "Fairness risk is low"], "supporting_assessment_ids": ["a1", "a2", "a3", "a4", "a5", "a6"], "unresolved_conflict_ids": [], "justification_refs": ["claim-1", "claim-3"], "accept_justification": "Evidence, fairness, and policy checks all support acceptance.", "reject_justification": None, "escalate_justification": None, "persistent_tensions": [], "next_step": "Proceed to the next stage."},
        "timeline_cursor": None,
        "shadow_comparison": {},
    }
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
        "deliberation_v3": deliberation_v3,
        "verifier_refs": ["evt-audit-1"],
        "timeline_events": [],
        "created_at": "2026-03-01T00:00:03+00:00",
    }


def test_assessment_review_text_falls_back_to_stage_review_rationale() -> None:
    remarks_summary, rationale = deliberation_v2._resolve_assessment_review_text(
        parsed={"remarks_summary": "", "rationale": ""},
        stage_payload={
            "summary": "Structured stage summary.",
            "rationale": "Structured stage rationale.",
        },
        role="Matching Specialist",
        recommendation="ACCEPT",
    )

    assert remarks_summary == "Structured stage summary."
    assert rationale == "Structured stage rationale."


def test_evaluate_requires_internal_auth(monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "token-123")
    with TestClient(sse_app) as client:
        response = client.post("/sse/evaluate", json=_build_request())
        assert response.status_code == 401


def test_evaluate_returns_unsigned_package(monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "token-123")
    headers = {"X-Internal-Service-Token": "token-123"}

    async def _fake_build(_request, *, event_callback=None):
        del event_callback
        return _package()

    monkeypatch.setattr(sse_module, "_build_deliberation_package_v2", _fake_build)

    with TestClient(sse_app) as client:
        response = client.post("/sse/evaluate", json=_build_request(), headers=headers)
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
                ("challenge", "challenge_round_1"),
                ("rebuttal", "rebuttal_and_revision"),
                ("recommendation_revision", "rebuttal_and_revision"),
                ("conflict_recorded", "conflict_resolution"),
                ("conflict_resolved", "conflict_resolution"),
                ("consensus", "consensus"),
                ("verifier_persisted", "consensus"),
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
        assert len(package["deliberation_v3"]["rounds"]) == 5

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
        assert "conflict_recorded" in observed_events
        assert "conflict_resolved" in observed_events
        assert "consensus" in observed_events
        assert "verifier_persisted" in observed_events
        assert "package_ready" in observed_events
        assert "final_result" in observed_events


def test_replay_verify_and_validate_links_require_internal_auth(monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "token-123")
    with TestClient(sse_app) as client:
        replay_response = client.post(
            "/sse/replay",
            json={
                "job_package": _build_request()["job_package"],
                "candidate_package": _build_request()["candidate_package"],
                "evaluation_context": {
                    "sse_version": "1.0.0",
                    "config_hash": "c" * 32,
                    "jurisdiction": "sg",
                },
                "deliberation_inputs": _build_request()["deliberation_inputs"],
            },
        )
        verify_response = client.post(
            "/sse/verify-claims",
            json={
                "claims": [
                    {
                        "claim_id": "claim-1",
                        "claim_text": "95% match rate",
                        "claim_type": "MATCHING",
                        "citations": [],
                        "counter_evidence": [],
                        "confidence": 0.96,
                    }
                ]
            },
        )
        validate_response = client.post(
            "/sse/validate-links",
            json={"links": ["http://localhost:8102/health"]},
        )
        assert replay_response.status_code == 401
        assert verify_response.status_code == 401
        assert validate_response.status_code == 401


def test_validate_links_rejects_unsafe_targets(monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "token-123")
    headers = {"X-Internal-Service-Token": "token-123"}
    with TestClient(sse_app) as client:
        response = client.post(
            "/sse/validate-links",
            json={"links": ["http://127.0.0.1:8000/private", "http://10.10.10.10/private"]},
            headers=headers,
        )
        assert response.status_code == 200
        items = response.json()["items"]
        assert len(items) == 2
        assert all(item["healthy"] is False for item in items)
        assert all(item["unknown_marker"] == "UNSAFE_TARGET" for item in items)


def test_validate_links_allows_localhost_urls(monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "token-123")
    headers = {"X-Internal-Service-Token": "token-123"}
    monkeypatch.setattr(sse_module, "_safe_fetch_status", lambda _url: (200, ""))
    with TestClient(sse_app) as client:
        response = client.post(
            "/sse/validate-links",
            json={"links": ["http://localhost:8102/health"]},
            headers=headers,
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
