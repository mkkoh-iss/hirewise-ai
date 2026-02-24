"""Constitution verification integration tests."""
from __future__ import annotations

import base64

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _configure(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    orchestrator_db.init_db()


def _seed_review() -> dict:
    job = orchestrator_db.create_job(
        title="Constitution Verify Job",
        description="Role for constitution verification tests.",
        mandatory_skills=["Python"],
        preferred_skills=["FastAPI"],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": ["FastAPI"]},
    )
    candidate_id = "cand_constitution_verify"
    orchestrator_db.create_candidate(candidate_id, "text", "Resume text")
    screening = orchestrator_db.create_screening_job(int(job["id"]), candidate_id)
    review = orchestrator_db.create_review_case_if_needed(
        int(screening["id"]),
        {
            "action": "ESCALATE",
            "should_escalate": True,
            "score": 0.55,
            "candidate_id": candidate_id,
            "explanation": "Needs human review",
            "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        },
    )
    assert review is not None
    return review


def _verify_payload_for_review(review: dict, *, package_id: str) -> dict:
    package = {
        "package_id": package_id,
        "job_id": int(review["job_id"]),
        "candidate_id": str(review["candidate_id"]),
        "stage": "APPLICATION",
        "decision": "ACCEPT",
        "score_components": {"merit": 0.8, "confidence": 0.6},
        "evidence_ledger": [
            {
                "claim_id": "claim-1",
                "claim_text": "Candidate has relevant Python delivery experience.",
                "claim_type": "MATCHING",
                "confidence": 0.8,
                "citations": ["resume.text"],
                "supporting_notes": "Evidence extracted from candidate resume.",
                "counter_evidence": [],
            }
        ],
        "unknowns": [
            {
                "unknown_id": "unknown-1",
                "description": "Portfolio depth not fully validated.",
                "resolution_action": "Request additional project links.",
                "decision_impact": "Could adjust confidence score.",
            }
        ],
        "counterfactuals": {
            "requirement_removal": "Candidate would remain viable.",
            "learnability_assumption": "Can onboard quickly.",
            "role_emphasis_shift": "Communication weighted higher.",
        },
        "fairness_flags": [],
        "override_hints": [],
        "decision_summary": {
            "paragraph": (
                "Decision ACCEPT is supported by claim-1, but unknown-1 keeps uncertainty "
                "and requires manual confirmation."
            ),
            "claim_refs": ["claim-1"],
            "unknown_refs": ["unknown-1"],
            "fairness_refs": [],
            "policy_ref": "Constitution v1.0.0",
            "summary_source": "signed_deterministic",
            "generated_at": "2026-02-22T00:00:00+00:00",
        },
        "created_at": "2026-02-22T00:00:00+00:00",
    }
    envelope = {
        "package_bytes": base64.b64encode(b"{}").decode("ascii"),
        "sse_version": "1.0.0",
        "constitution_hash": "abc" * 21 + "d",
        "signature": base64.b64encode(b"invalid-signature").decode("ascii"),
        "key_id": "missing-key",
        "digest": "0" * 64,
    }
    return {
        "review_id": int(review["id"]),
        "screening_id": int(review["screening_id"]),
        "envelope": envelope,
        "package": package,
    }


def test_recommendation_verify_marks_untrusted_when_signature_checks_fail(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    review = _seed_review()
    response = client.post(
        "/api/admin/recommendations/verify",
        json=_verify_payload_for_review(review, package_id="pkg-untrusted-1"),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["trusted"] is False
    assert payload["trust_status"] == "UNTRUSTED_OUTPUT"
    assert payload["errors"]

    stored = orchestrator_db.get_recommendation_package_by_review_id(int(review["id"]))
    assert stored is not None
    assert stored["verification_status"] == "UNTRUSTED_OUTPUT"


def test_recommendation_verify_persists_trusted_package_when_crypto_hook_passes(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)

    async def _mock_verify(*, envelope, package_payload):
        return True, [], b"{}"

    async def _mock_constitution_version(hash_value: str):
        return "1.0.0", hash_value

    async def _mock_constitution_compatibility(version: str):
        return {"supported_sse_versions": ["1.0.0"]}, None

    monkeypatch.setattr(orchestrator_app, "_verify_signed_recommendation_envelope", _mock_verify)
    monkeypatch.setattr(orchestrator_app, "_constitution_version_for_hash", _mock_constitution_version)
    monkeypatch.setattr(
        orchestrator_app,
        "_constitution_compatibility_for_version",
        _mock_constitution_compatibility,
    )

    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    review = _seed_review()
    verify_payload = _verify_payload_for_review(review, package_id="pkg-trusted-1")
    response = client.post(
        "/api/admin/recommendations/verify",
        json=verify_payload,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["trusted"] is True
    assert payload["trust_status"] == "TRUSTED"

    stored = orchestrator_db.get_recommendation_package_by_review_id(int(review["id"]))
    assert stored is not None
    assert stored["verification_status"] == "TRUSTED"
    assert stored["package_id"] == "pkg-trusted-1"

    stored_review = orchestrator_db.get_review(int(review["id"]))
    assert stored_review is not None
    assert stored_review["constitution_version"] == "1.0.0"
    assert stored_review["constitution_hash"] == verify_payload["envelope"]["constitution_hash"]


def test_recommendation_verify_marks_untrusted_when_sse_version_not_compatible(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)

    async def _mock_verify(*, envelope, package_payload):
        return True, [], b"{}"

    async def _mock_constitution_version(hash_value: str):
        return "1.0.0", hash_value

    async def _mock_constitution_compatibility(version: str):
        return {"supported_sse_versions": ["2.0.0"]}, None

    monkeypatch.setattr(orchestrator_app, "_verify_signed_recommendation_envelope", _mock_verify)
    monkeypatch.setattr(orchestrator_app, "_constitution_version_for_hash", _mock_constitution_version)
    monkeypatch.setattr(
        orchestrator_app,
        "_constitution_compatibility_for_version",
        _mock_constitution_compatibility,
    )

    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    review = _seed_review()
    response = client.post(
        "/api/admin/recommendations/verify",
        json=_verify_payload_for_review(review, package_id="pkg-sse-compat-fail"),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["trusted"] is False
    assert payload["trust_status"] == "UNTRUSTED_OUTPUT"
    assert any("not allowed" in message for message in payload["errors"])

    stored = orchestrator_db.get_recommendation_package_by_review_id(int(review["id"]))
    assert stored is not None
    assert stored["verification_status"] == "UNTRUSTED_OUTPUT"


def test_recommendation_verify_marks_untrusted_when_decision_summary_missing_under_required_policy(
    monkeypatch,
    tmp_path,
):
    _configure(monkeypatch, tmp_path)

    async def _mock_verify(*, envelope, package_payload):
        return True, [], b"{}"

    async def _mock_constitution_version(hash_value: str):
        return "2.0.0", hash_value

    async def _mock_constitution_compatibility(version: str):
        return {
            "supported_sse_versions": ["1.0.0"],
            "decision_summary_required": True,
            "required_recommendation_fields": ["decision_summary"],
        }, None

    monkeypatch.setattr(orchestrator_app, "_verify_signed_recommendation_envelope", _mock_verify)
    monkeypatch.setattr(orchestrator_app, "_constitution_version_for_hash", _mock_constitution_version)
    monkeypatch.setattr(
        orchestrator_app,
        "_constitution_compatibility_for_version",
        _mock_constitution_compatibility,
    )

    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    review = _seed_review()
    payload = _verify_payload_for_review(review, package_id="pkg-missing-summary")
    payload["package"].pop("decision_summary", None)

    response = client.post(
        "/api/admin/recommendations/verify",
        json=payload,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["trusted"] is False
    assert body["trust_status"] == "UNTRUSTED_OUTPUT"
    assert any("decision_summary is required" in message for message in body["errors"])


def test_recommendation_verify_marks_untrusted_when_summary_omits_uncertainty_with_unknowns(
    monkeypatch,
    tmp_path,
):
    _configure(monkeypatch, tmp_path)

    async def _mock_verify(*, envelope, package_payload):
        return True, [], b"{}"

    async def _mock_constitution_version(hash_value: str):
        return "2.0.0", hash_value

    async def _mock_constitution_compatibility(version: str):
        return {
            "supported_sse_versions": ["1.0.0"],
            "decision_summary_required": True,
        }, None

    monkeypatch.setattr(orchestrator_app, "_verify_signed_recommendation_envelope", _mock_verify)
    monkeypatch.setattr(orchestrator_app, "_constitution_version_for_hash", _mock_constitution_version)
    monkeypatch.setattr(
        orchestrator_app,
        "_constitution_compatibility_for_version",
        _mock_constitution_compatibility,
    )

    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    review = _seed_review()
    payload = _verify_payload_for_review(review, package_id="pkg-summary-no-uncertainty")
    payload["package"]["decision_summary"]["paragraph"] = "Decision ACCEPT is supported by claim-1."

    response = client.post(
        "/api/admin/recommendations/verify",
        json=payload,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["trusted"] is False
    assert body["trust_status"] == "UNTRUSTED_OUTPUT"
    assert any(
        "must mention uncertainty when unknowns exist" in message
        for message in body["errors"]
    )


def test_recommendation_verify_marks_untrusted_when_summary_uses_prohibited_language(
    monkeypatch,
    tmp_path,
):
    _configure(monkeypatch, tmp_path)

    async def _mock_verify(*, envelope, package_payload):
        return True, [], b"{}"

    async def _mock_constitution_version(hash_value: str):
        return "2.0.0", hash_value

    async def _mock_constitution_compatibility(version: str):
        return {
            "supported_sse_versions": ["1.0.0"],
            "decision_summary_required": True,
        }, None

    monkeypatch.setattr(orchestrator_app, "_verify_signed_recommendation_envelope", _mock_verify)
    monkeypatch.setattr(orchestrator_app, "_constitution_version_for_hash", _mock_constitution_version)
    monkeypatch.setattr(
        orchestrator_app,
        "_constitution_compatibility_for_version",
        _mock_constitution_compatibility,
    )

    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    review = _seed_review()
    payload = _verify_payload_for_review(review, package_id="pkg-summary-prohibited")
    payload["package"]["decision_summary"]["paragraph"] = (
        "Decision ACCEPT is supported by claim-1 and gender should be considered."
    )

    response = client.post(
        "/api/admin/recommendations/verify",
        json=payload,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["trusted"] is False
    assert body["trust_status"] == "UNTRUSTED_OUTPUT"
    assert any("contains prohibited language" in message for message in body["errors"])
