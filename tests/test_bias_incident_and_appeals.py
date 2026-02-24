"""Bias incident reporting and candidate appeals tests."""
from __future__ import annotations

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _configure(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    orchestrator_db.init_db()


def _seed_review_and_package(*, candidate_id: str, job_id: int) -> dict:
    screening = orchestrator_db.create_screening_job(job_id, candidate_id)
    review = orchestrator_db.create_review_case_if_needed(
        int(screening["id"]),
        {
            "action": "ESCALATE",
            "should_escalate": True,
            "score": 0.33,
            "candidate_id": candidate_id,
            "explanation": "Needs human decision.",
            "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": ["requires_manual_review"]}}},
        },
    )
    assert review is not None
    orchestrator_db.create_recommendation_package(
        package_id="pkg-bias-appeal-1",
        review_id=int(review["id"]),
        screening_id=int(review["screening_id"]),
        job_id=int(review["job_id"]),
        candidate_id=str(review["candidate_id"]),
        constitution_version="1.0.0",
        constitution_hash="c" * 64,
        sse_version="1.0.0",
        key_id="k1",
        digest="d" * 64,
        signature="s",
        package={
            "package_id": "pkg-bias-appeal-1",
            "job_id": int(review["job_id"]),
            "candidate_id": str(review["candidate_id"]),
            "stage": "APPLICATION",
            "decision": "REJECT",
            "score_components": {},
            "evidence_ledger": [
                {
                    "claim_id": "claim-bias-1",
                    "claim_text": "Candidate evidence did not satisfy required quality checks.",
                    "claim_type": "MATCHING",
                    "confidence": 0.6,
                    "citations": ["resume.text"],
                    "supporting_notes": "Deterministic fixture for workflow tests.",
                    "counter_evidence": [],
                }
            ],
            "unknowns": [],
            "counterfactuals": {},
            "fairness_flags": ["requires_manual_review"],
            "override_hints": [],
            "decision_summary": {
                "paragraph": "Decision REJECT is supported by claim-bias-1.",
                "claim_refs": ["claim-bias-1"],
                "unknown_refs": [],
                "fairness_refs": ["requires_manual_review"],
                "policy_ref": "Constitution v1.0.0",
                "summary_source": "signed_template",
                "generated_at": "2026-02-22T00:00:00+00:00",
            },
            "created_at": "2026-02-22T00:00:00+00:00",
        },
        envelope={},
        verification_status="TRUSTED",
        verification_errors=[],
    )
    return review


def test_bias_incident_creation_and_candidate_appeal_submission(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    me = client.get("/api/candidate/me")
    assert me.status_code == 200
    candidate_user_id = int(me.json()["user"]["id"])
    candidate_id = orchestrator_app._candidate_id_for_user(candidate_user_id)

    job = orchestrator_db.create_job(
        title="Bias + Appeal Job",
        description="Job for bias and appeal workflow tests.",
        mandatory_skills=["Python"],
        preferred_skills=["FastAPI"],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": ["FastAPI"]},
    )
    review = _seed_review_and_package(candidate_id=candidate_id, job_id=int(job["id"]))

    application = orchestrator_db.create_application(
        candidate_id=candidate_id,
        job_id=int(job["id"]),
        mode="MANUAL",
        status="REJECTED",
    )
    orchestrator_db.update_application_status(
        int(application["id"]),
        status="REJECTED",
        decision_reason="Initial rejection",
        decision_package_id="pkg-bias-appeal-1",
    )

    bias = client.post(
        f"/api/admin/reviews/{int(review['id'])}/report-bias",
        json={"alleged_category": "grammar-proxy", "notes": "Potential proxy bias language."},
    )
    assert bias.status_code == 200
    incident = bias.json()["incident"]
    assert incident["status"] == "REPORTED"
    assert incident["decision_package_id"] == "pkg-bias-appeal-1"

    appeal = client.post(
        f"/api/candidate/applications/{int(application['id'])}/appeal",
        json={
            "addendum_type": "WORKING_LINKS",
            "addendum": "Updated portfolio link: https://example.com/portfolio",
        },
    )
    assert appeal.status_code == 200
    assert appeal.json()["appeal"]["status"] == "SUBMITTED"

    updated_app = orchestrator_db.get_application_by_id(int(application["id"]))
    assert updated_app is not None
    assert updated_app["status"] == "APPEAL_SUBMITTED"
