from __future__ import annotations

from typing import Any, Dict

import pytest

import services.orchestrator.recommendation_trust as rt


@pytest.fixture(autouse=True)
def _mock_verification_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _verify(*, envelope, package_payload, get_json):  # noqa: ANN001
        return True, [], b"{}"

    async def _version_for_hash(_hash: str, *, get_json):  # noqa: ANN001
        return "1.0.0", "hash-123"

    async def _compatibility_for_version(_version: str, *, get_json):  # noqa: ANN001
        return {"supported_sse_versions": ["1.0.0"]}, None

    monkeypatch.setattr(rt, "verify_signed_recommendation_envelope", _verify)
    monkeypatch.setattr(rt, "constitution_version_for_hash", _version_for_hash)
    monkeypatch.setattr(rt, "constitution_compatibility_for_version", _compatibility_for_version)
    monkeypatch.setattr(rt, "validate_recommendation_package_payload", lambda *_args, **_kwargs: [])


async def _fake_get_json(url: str, **_kwargs) -> Dict[str, Any]:
    if url == rt.CONSTITUTION_CURRENT_URL:
        return {"version": "1.0.0", "hash": "hash-123"}
    return {"items": []}


def _base_package(*, decision: str, merit: float, confidence: float) -> Dict[str, Any]:
    return {
        "package_id": "pkg-1",
        "job_id": 10,
        "candidate_id": "cand-1",
        "stage": "APPLICATION",
        "decision": decision,
        "score_components": {
            "merit_score": merit,
            "confidence_score": confidence,
            "required_fit": 0.7,
            "transferable_fit": 0.5,
            "fairness_uncertainty": 0.1,
        },
        "evidence_ledger": [
            {
                "claim_id": "claim-1",
                "claim_text": "evidence",
                "claim_type": "SYSTEM",
                "confidence": 0.9,
                "citations": ["test"],
                "supporting_notes": "",
                "counter_evidence": [],
            }
        ],
        "unknowns": [
            {
                "unknown_id": "u1",
                "description": "unknown",
                "resolution_action": "review",
                "decision_impact": "medium",
            }
        ],
        "counterfactuals": {
            "requirement_removal": "text",
            "learnability_assumption": "text",
            "role_emphasis_shift": "text",
        },
        "fairness_flags": [],
        "override_hints": [],
        "decision_summary": {
            "paragraph": "Decision cites claim-1 and keeps unknown u1 for follow-up review.",
            "claim_refs": ["claim-1"],
            "unknown_refs": ["u1"],
            "fairness_refs": [],
            "policy_ref": "Constitution v1.0.0",
            "summary_source": "signed_deterministic",
            "generated_at": "2026-03-01T00:00:00+00:00",
        },
        "created_at": "2026-03-01T00:00:00+00:00",
    }


@pytest.mark.asyncio
async def test_shadow_mode_records_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DELIBERATION_V2_ENABLED", "true")
    monkeypatch.setenv("DELIBERATION_V2_SHADOW_MODE", "true")
    monkeypatch.setenv("DELIBERATION_V2_ENFORCE_DECISION", "false")

    async def _fake_post_json(url: str, payload: Dict[str, Any], **_kwargs) -> Dict[str, Any]:
        if url == rt.SSE_EVALUATE_URL:
            return {
                "envelope": {"sse_version": "1.0.0", "constitution_hash": "hash-123", "package_bytes": "", "digest": "d", "key_id": "k", "signature": "s"},
                "package": _base_package(decision="ACCEPT", merit=0.82, confidence=0.91),
            }
        if url == rt.SSE_EVALUATE_V2_URL:
            return {
                "envelope": {"sse_version": "1.0.0", "constitution_hash": "hash-123", "package_bytes": "", "digest": "d", "key_id": "k", "signature": "s"},
                "package": _base_package(decision="REJECT", merit=0.24, confidence=0.58),
            }
        raise AssertionError(f"unexpected url {url}")

    verification = await rt.evaluate_and_verify_screening_recommendation(
        screening_id=101,
        job={"id": 10, "title": "Backend"},
        candidate={"candidate_id": "cand-1"},
        screening_result={"action": "ACCEPT", "score": 82.0},
        get_json=_fake_get_json,
        post_json=_fake_post_json,
    )

    assert verification.shadow_comparison is not None
    assert verification.shadow_comparison["enabled"] is True
    assert verification.shadow_comparison["critical_mismatch"] is True
    assert verification.shadow_comparison["primary_action"] == "ACCEPT"
    assert verification.shadow_comparison["shadow_action"] == "REJECT"
    assert verification.package["shadow_comparison"]["critical_mismatch"] is True


@pytest.mark.asyncio
async def test_enforced_v2_uses_stream_and_forwards_events(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DELIBERATION_V2_ENABLED", "true")
    monkeypatch.setenv("DELIBERATION_V2_SHADOW_MODE", "false")
    monkeypatch.setenv("DELIBERATION_V2_ENFORCE_DECISION", "true")

    streamed_events: list[dict[str, Any]] = []

    async def _fake_post_json(_url: str, _payload: Dict[str, Any], **_kwargs) -> Dict[str, Any]:
        raise AssertionError("post_json should not be called for primary enforced v2 stream path")

    async def _on_event(event: Dict[str, Any]) -> None:
        streamed_events.append(dict(event))

    async def _fake_post_sse_stream(url: str, payload: Dict[str, Any], *, on_event, **_kwargs) -> Dict[str, Any]:
        assert url == rt.SSE_EVALUATE_V2_STREAM_URL
        await on_event({"event_type": "round_started", "phase": "initial_analysis", "payload": {"round_index": 1}})
        return {
            "envelope": {
                "sse_version": "1.0.0",
                "constitution_hash": "hash-123",
                "package_bytes": "",
                "digest": "d",
                "key_id": "k",
                "signature": "s",
            },
            "package": _base_package(decision="ESCALATE", merit=0.49, confidence=0.62),
        }

    verification = await rt.evaluate_and_verify_screening_recommendation(
        screening_id=102,
        job={"id": 10, "title": "Backend"},
        candidate={"candidate_id": "cand-1"},
        screening_result={"action": "ESCALATE", "score": 49.0},
        get_json=_fake_get_json,
        post_json=_fake_post_json,
        post_sse_stream=_fake_post_sse_stream,
        stream_event_callback=_on_event,
    )

    assert verification.trusted is True
    assert streamed_events
    assert streamed_events[0]["event_type"] == "round_started"
    assert verification.package["decision"] == "ESCALATE"
