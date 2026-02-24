"""UI coverage for constitution-governed review and appeal controls."""
from __future__ import annotations

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _configure(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    orchestrator_db.init_db()


def _seed_review_with_trusted_package() -> dict:
    job = orchestrator_db.create_job(
        title="UI Constitution Job",
        description="Role for UI constitution workflow checks.",
        mandatory_skills=["Python"],
        preferred_skills=["FastAPI"],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": ["FastAPI"]},
    )
    candidate_id = "cand_ui_constitution"
    orchestrator_db.create_candidate(
        candidate_id,
        "text",
        "Name: Taylor Brooks\nPython FastAPI delivery experience.",
    )
    screening = orchestrator_db.create_screening_job(int(job["id"]), candidate_id)
    review = orchestrator_db.create_review_case_if_needed(
        int(screening["id"]),
        {
            "action": "ESCALATE",
            "should_escalate": True,
            "score": 0.55,
            "candidate_id": candidate_id,
            "explanation": "Escalated for final human decision.",
            "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        },
    )
    assert review is not None
    orchestrator_db.create_recommendation_package(
        package_id="pkg-ui-constitution-1",
        review_id=int(review["id"]),
        screening_id=int(review["screening_id"]),
        job_id=int(review["job_id"]),
        candidate_id=str(review["candidate_id"]),
        constitution_version="1.0.0",
        constitution_hash="f" * 64,
        sse_version="1.0.0",
        key_id="k1",
        digest="d" * 64,
        signature="s",
        package={
            "package_id": "pkg-ui-constitution-1",
            "job_id": int(review["job_id"]),
            "candidate_id": str(review["candidate_id"]),
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "score_components": {"required_fit": 0.73, "confidence": 0.5},
            "evidence_ledger": [
                {
                    "claim_id": "clm-r1-001",
                    "claim_text": "Deterministic claim for UI rendering.",
                    "claim_type": "MATCHING",
                    "confidence": 0.6,
                    "citations": ["resume.text"],
                    "supporting_notes": "Support note.",
                    "counter_evidence": [],
                }
            ],
            "unknowns": [
                {
                    "unknown_id": "unk-1",
                    "description": "Need additional evidence.",
                    "resolution_action": "Request portfolio link.",
                    "decision_impact": "Could move confidence.",
                }
            ],
            "counterfactuals": {
                "requirement_removal": "Would increase viability.",
                "learnability_assumption": "Could ramp in 60 days.",
                "role_emphasis_shift": "Communication-heavy role improves fit.",
            },
            "fairness_flags": ["requires_manual_review"],
            "override_hints": [],
            "decision_summary": {
                "paragraph": (
                    "Decision ESCALATE is supported by clm-r1-001, but unk-1 remains unknown "
                    "and requires manual review."
                ),
                "claim_refs": ["clm-r1-001"],
                "unknown_refs": ["unk-1"],
                "fairness_refs": ["requires_manual_review"],
                "policy_ref": "Constitution v1.0.0",
                "summary_source": "signed_deterministic",
                "generated_at": "2026-02-22T00:00:00+00:00",
            },
            "debate_transcript": {
                "independent_claims": [],
                "challenges": [],
                "rebuttals": [],
                "unresolved_critical_challenges": 0,
                "challenge_minimum_satisfied": True,
                "consensus_summary": "Consensus reached after deterministic rounds.",
            },
            "created_at": "2026-02-22T00:00:00+00:00",
        },
        envelope={},
        verification_status="TRUSTED",
        verification_errors=[],
    )
    return review


def test_ui_review_queue_renders_dual_approval_and_why_panel(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")
    _seed_review_with_trusted_package()

    response = client.get("/ui")
    assert response.status_code == 200
    body = response.text
    assert "/ui/reviews/approve-level-1" in body
    assert "/ui/reviews/approve-level-2" in body
    assert "/ui/reviews/override" in body
    assert "/ui/reviews/report-bias" in body
    assert "Why Panel (Evidence, Unknowns, Debate)" in body
    assert "Decision Summary:" in body
    assert "Source: signed_deterministic" in body
    assert "Required Fit" in body
    assert "required_fit" not in body
    assert "Taylor Brooks" in body
    assert "1 fairness flag" in body
    assert 'href="/ui/admin/constitution?version=1.0.0"' in body
    assert "Borderline Queue" in body
    assert "BORDERLINE" in body
    assert "Level-2 unavailable until level-1 approval exists." in body


def test_ui_candidate_applications_shows_appeal_action(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    me = client.get("/api/candidate/me")
    assert me.status_code == 200
    candidate_user_id = int(me.json()["user"]["id"])
    candidate_id = orchestrator_app._candidate_id_for_user(candidate_user_id)

    job = orchestrator_db.create_job(
        title="Appeal UI Job",
        description="Role for appeal UI checks.",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": []},
    )
    application = orchestrator_db.create_application(
        candidate_id=candidate_id,
        job_id=int(job["id"]),
        mode="MANUAL",
        status="SUBMITTED",
    )
    orchestrator_db.update_application_status(
        int(application["id"]),
        status="REJECTED",
        decision_reason="Initial rejection for appeal flow test.",
    )

    response = client.get("/ui/candidate/applications")
    assert response.status_code == 200
    body = response.text
    assert "/ui/candidate/applications/appeal" in body
    assert "Submit Appeal" in body


def test_admin_constitution_versions_enriches_policy_metadata(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)

    async def _fake_get_json(url: str, **kwargs):  # noqa: ARG001
        if url.endswith("/constitution/versions"):
            return {
                "items": [
                    {
                        "version": "1.2.3",
                        "hash": "a" * 64,
                        "effective_at": "2026-02-22T00:00:00+00:00",
                        "created_at": "2026-02-22T00:00:00+00:00",
                        "approved_by": [{"name": "Admin A", "role": "ADMIN"}],
                    }
                ]
            }
        if url.endswith("/constitution/1.2.3/changelog"):
            return {"changelog": [{"id": "INIT", "summary": "Initial policy"}]}
        if url.endswith("/constitution/1.2.3/approval-record"):
            return {"approval_record": {"approvers": [{"name": "Admin A", "role": "ADMIN"}]}}
        if url.endswith("/constitution/1.2.3/compatibility"):
            return {"compatibility": {"supported_sse_versions": ["1.0.0"]}}
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(orchestrator_app, "get_json", _fake_get_json)
    monkeypatch.setattr(
        orchestrator_app,
        "CONSTITUTION_VERSIONS_URL",
        "http://constitution-api:8101/constitution/versions",
    )

    client = TestClient(orchestrator_app.app)
    response = client.get("/api/admin/constitution/versions")
    assert response.status_code == 200
    payload = response.json()
    assert payload["detail_fetch_errors"] == []
    assert len(payload["items"]) == 1
    item = payload["items"][0]
    assert item["version"] == "1.2.3"
    assert item["short_hash"] == "a" * 12
    assert item["changelog"] == [{"id": "INIT", "summary": "Initial policy"}]
    assert item["approval_record"]["approvers"][0]["name"] == "Admin A"
    assert item["compatibility"]["supported_sse_versions"] == ["1.0.0"]
