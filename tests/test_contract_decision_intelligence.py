"""Decision-intelligence contract tests in loginless mode."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db


def _configure_decision_intelligence(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "local-dev-internal-token-0123456789")
    orchestrator_db.init_db()


def _seed_scored_screening(
    *,
    job_id: int,
    candidate_id: str,
    score: float,
    confidence: float,
    fairness_flags: list[str] | None = None,
    fairness_findings: list[str] | None = None,
    fairness_risk_score: float | None = None,
    fairness_routing_reason: str | None = None,
    bias_detected: bool = False,
    action: str = "ACCEPT",
    should_escalate: bool = False,
) -> int:
    fairness_flags = fairness_flags or []
    fairness_findings = fairness_findings or []
    orchestrator_db.create_candidate(candidate_id, "text", f"Resume for {candidate_id}")
    screening = orchestrator_db.create_screening_job(job_id, candidate_id)
    escalation_decision = {
        "action": action,
        "confidence": confidence,
        "reason": "ranking regression test",
    }
    if fairness_findings:
        escalation_decision["fairness_findings"] = fairness_findings
    if isinstance(fairness_risk_score, (int, float)):
        escalation_decision["fairness_risk_score"] = fairness_risk_score
    if fairness_routing_reason:
        escalation_decision["fairness_routing_reason"] = fairness_routing_reason
    screening_result = {
        "candidate_id": candidate_id,
        "job_id": str(job_id),
        "action": action,
        "score": score,
        "explanation": f"Scoring for {candidate_id}",
        "reasoning_trace": {
            "fairness_review": {
                "fairness_audit": {
                    "flags": fairness_flags,
                    "bias_detected": bias_detected,
                }
            },
            "escalation_decision": {
                "escalation_decision": escalation_decision
            },
        },
        "should_escalate": should_escalate,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id=f"trace-{candidate_id}-{screening['id']}",
    )
    return int(screening["id"])


def _seed_open_review(*, suffix: str) -> dict:
    job = orchestrator_db.create_job(
        title=f"Decision Intelligence Review Job {suffix}",
        description="Role requiring escalation for finalization.",
        mandatory_skills=["Python"],
        preferred_skills=["FastAPI"],
        structured_requirements={
            "mandatory_skills": ["Python"],
            "preferred_skills": ["FastAPI"],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )
    candidate_id = f"cand_m4_review_{suffix}"
    orchestrator_db.create_candidate(candidate_id, "text", f"Resume {suffix}")
    screening = orchestrator_db.create_screening_job(job["id"], candidate_id)
    review = orchestrator_db.create_review_case_if_needed(
        screening["id"],
        {
            "action": "ESCALATE",
            "should_escalate": True,
            "score": 0.68,
            "candidate_id": candidate_id,
            "explanation": "Escalation required for decision-intelligence finalization checks.",
            "reasoning_trace": {
                "fairness_review": {
                    "fairness_audit": {
                        "flags": ["requires_manual_review"],
                        "bias_detected": False,
                    }
                },
                "escalation_decision": {
                    "escalation_decision": {
                        "action": "ESCALATE",
                        "confidence": 0.68,
                        "reason": "Fairness review requires a human decision.",
                        "reason_code": "FAIRNESS_REVIEW_REQUIRED",
                        "decision_path": ["fairness_auto_escalate"],
                    }
                },
            },
        },
    )
    assert review is not None
    return review


def _seeded_admin_user() -> dict:
    admins = orchestrator_db.list_users_by_role(orchestrator_app.ADMIN_ROLE, active_only=True)
    assert admins
    by_email = {str(item["email"]): item for item in admins}
    return by_email[orchestrator_app.LOGINLESS_ADMIN_EMAIL]


def test_top_candidates_config_fingerprint_changes_when_weights_change(monkeypatch):
    baseline = orchestrator_app._top_candidates_config_fingerprint()
    assert baseline == orchestrator_app._top_candidates_config_fingerprint()

    monkeypatch.setattr(orchestrator_app, "TOP_CANDIDATES_SCORE_WEIGHT_NORM", 0.50)
    monkeypatch.setattr(orchestrator_app, "TOP_CANDIDATES_FAIRNESS_WEIGHT_NORM", 0.30)
    monkeypatch.setattr(orchestrator_app, "TOP_CANDIDATES_CONFIDENCE_WEIGHT_NORM", 0.20)

    changed = orchestrator_app._top_candidates_config_fingerprint()
    assert changed != baseline


def test_final_summary_prompt_payload_field_level_truncation_produces_valid_json(monkeypatch, tmp_path):
    _configure_decision_intelligence(monkeypatch, tmp_path)
    review = _seed_open_review(suffix="prompt_truncation")

    payload = orchestrator_app._build_final_summary_ai_prompt_payload(
        review=review,
        screening_result={
            "screening_result": {
                "explanation": ("very long explanation segment " * 600).strip(),
            }
        },
        final_action="ACCEPT",
        final_reason=("very long reason segment " * 600).strip(),
    )

    serialized = orchestrator_app._serialize_final_summary_prompt_payload(payload, max_chars=260)
    assert len(serialized) <= 260
    parsed = json.loads(serialized)
    assert parsed["review_id"] == int(review["id"])
    assert "model_explanation_excerpt" in parsed
    assert "final_reason" in parsed


def test_top_candidates_ranking_available_without_login(monkeypatch, tmp_path):
    _configure_decision_intelligence(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    job = orchestrator_db.create_job(
        title="Top Candidate Loginless Job",
        description="Role for deterministic ranking checks",
        mandatory_skills=["Python"],
        preferred_skills=["SQL"],
        structured_requirements={
            "mandatory_skills": ["Python"],
            "preferred_skills": ["SQL"],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )
    job_id = int(job["id"])

    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_rank_1",
        score=88.0,
        confidence=0.91,
        fairness_flags=[],
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_rank_2",
        score=81.0,
        confidence=0.79,
        fairness_flags=["possible_bias"],
        should_escalate=True,
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_rank_3",
        score=86.0,
        confidence=0.88,
        fairness_flags=[],
    )

    ranking = client.get(f"/api/admin/jobs/{job_id}/top-candidates?limit=3")
    assert ranking.status_code == 200
    payload = ranking.json()
    assert payload["limit"] == 3
    assert payload["job_id"] == job_id
    assert len(payload["items"]) == 3
    assert [group["key"] for group in payload["groups"] if group["count"] > 0] == [
        "ready_to_advance",
    ]
    ranked_scores = [float(item["composite_score"]) for item in payload["items"]]
    assert ranked_scores == sorted(ranked_scores, reverse=True)

    invalid_limit = client.get(f"/api/admin/jobs/{job_id}/top-candidates?limit=7")
    assert invalid_limit.status_code == 400
    assert invalid_limit.json()["detail"]["error_code"] == "TOP_CANDIDATES_LIMIT_INVALID"


def test_top_candidates_prefers_canonical_fairness_decision_over_raw_audit_flags(monkeypatch, tmp_path):
    _configure_decision_intelligence(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    job = orchestrator_db.create_job(
        title="Canonical Fairness Ranking Job",
        description="Role for canonical fairness ranking checks",
        mandatory_skills=["Python"],
        preferred_skills=["SQL"],
        structured_requirements={
            "mandatory_skills": ["Python"],
            "preferred_skills": ["SQL"],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )
    job_id = int(job["id"])

    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_rank_canonical_clear",
        score=85.0,
        confidence=0.90,
        fairness_flags=["legacy_possible_bias_flag"],
        fairness_findings=[],
        fairness_risk_score=12.0,
        fairness_routing_reason="FAIRNESS_CLEAR",
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_rank_canonical_flagged",
        score=84.0,
        confidence=0.89,
        fairness_findings=["Potential reference to protected criterion: age"],
        fairness_risk_score=58.0,
        fairness_routing_reason="FAIRNESS_REVIEW_REQUIRED",
        action="ESCALATE",
        should_escalate=True,
    )

    ranking = client.get(f"/api/admin/jobs/{job_id}/top-candidates?limit=3")
    assert ranking.status_code == 200
    payload = ranking.json()
    assert len(payload["items"]) == 2

    clear_item = next(item for item in payload["items"] if item["candidate_id"] == "cand_rank_canonical_clear")
    flagged_item = next(item for item in payload["items"] if item["candidate_id"] == "cand_rank_canonical_flagged")

    assert payload["items"][0]["candidate_id"] == "cand_rank_canonical_clear"
    assert clear_item["factors"]["fairness_badge"]["status"] == "clear"
    assert clear_item["factors"]["fairness_flags"] == []
    assert clear_item["factors"]["fairness_routing_reason"] == "FAIRNESS_CLEAR"
    assert clear_item["factors"]["fairness_risk"] == 0.12
    assert clear_item["factors"]["fairness_risk_pct"] == 12.0
    assert clear_item["factors"]["confidence"] == 0.9
    assert clear_item["factors"]["confidence_pct"] == 90.0
    assert clear_item["presentation"]["status_label"] == "Auto-approved"
    assert clear_item["presentation"]["fairness_status_label"] == "Fairness clear"

    assert flagged_item["factors"]["fairness_badge"]["status"] == "flagged"
    assert flagged_item["factors"]["fairness_flags"] == ["Potential reference to protected criterion: age"]
    assert flagged_item["factors"]["fairness_routing_reason"] == "FAIRNESS_REVIEW_REQUIRED"
    assert flagged_item["factors"]["fairness_risk"] == 0.58
    assert flagged_item["factors"]["fairness_risk_pct"] == 58.0
    assert flagged_item["factors"]["confidence"] == 0.89
    assert flagged_item["factors"]["confidence_pct"] == 89.0
    assert flagged_item["presentation"]["status_label"] == "Needs review"
    assert flagged_item["presentation"]["fairness_status_label"] == "Fairness review required"


def test_top_candidates_exposes_canonical_pct_factors_for_strong_and_weak_candidates(monkeypatch, tmp_path):
    _configure_decision_intelligence(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    job = orchestrator_db.create_job(
        title="Canonical Factor Ranking Job",
        description="Role for strong and weak ranking checks",
        mandatory_skills=["Python"],
        preferred_skills=["SQL"],
        structured_requirements={
            "mandatory_skills": ["Python"],
            "preferred_skills": ["SQL"],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )
    job_id = int(job["id"])

    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_rank_strong",
        score=92.0,
        confidence=0.88,
        fairness_findings=[],
        fairness_risk_score=12.0,
        fairness_routing_reason="FAIRNESS_CLEAR",
        action="ACCEPT",
        should_escalate=False,
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_rank_blocked",
        score=86.0,
        confidence=0.68,
        fairness_findings=["Potential reference to protected criterion: age"],
        fairness_risk_score=19.0,
        fairness_routing_reason="FAIRNESS_REVIEW_REQUIRED",
        action="ESCALATE",
        should_escalate=True,
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_rank_weak",
        score=20.0,
        confidence=0.90,
        fairness_findings=[],
        fairness_risk_score=5.0,
        fairness_routing_reason="FAIRNESS_CLEAR",
        action="REJECT",
        should_escalate=False,
    )

    ranking = client.get(f"/api/admin/jobs/{job_id}/top-candidates?limit=3")
    assert ranking.status_code == 200
    payload = ranking.json()

    ranked_ids = [item["candidate_id"] for item in payload["items"]]
    assert ranked_ids == ["cand_rank_strong", "cand_rank_blocked", "cand_rank_weak"]
    assert [group["key"] for group in payload["groups"] if group["count"] > 0] == [
        "ready_to_advance",
        "needs_review",
        "do_not_advance",
    ]
    assert [item["candidate_id"] for item in payload["groups"][0]["items"]] == ["cand_rank_strong"]
    assert [item["candidate_id"] for item in payload["groups"][1]["items"]] == ["cand_rank_blocked"]
    assert [item["candidate_id"] for item in payload["groups"][2]["items"]] == ["cand_rank_weak"]

    strong_item = payload["items"][0]
    blocked_item = payload["items"][1]
    weak_item = payload["items"][2]

    assert strong_item["factors"]["ai_action"] == "ACCEPT"
    assert strong_item["factors"]["confidence"] == 0.88
    assert strong_item["factors"]["confidence_pct"] == 88.0
    assert strong_item["factors"]["fairness_risk"] == 0.12
    assert strong_item["factors"]["fairness_risk_pct"] == 12.0
    assert strong_item["presentation"]["status_label"] == "Auto-approved"
    assert strong_item["presentation"]["outcome_group_key"] == "ready_to_advance"

    assert blocked_item["factors"]["ai_action"] == "ESCALATE"
    assert blocked_item["factors"]["confidence"] == 0.68
    assert blocked_item["factors"]["confidence_pct"] == 68.0
    assert blocked_item["factors"]["fairness_risk"] == 0.19
    assert blocked_item["factors"]["fairness_risk_pct"] == 19.0
    assert blocked_item["presentation"]["status_label"] == "Needs review"
    assert blocked_item["presentation"]["outcome_group_key"] == "needs_review"

    assert weak_item["factors"]["ai_action"] == "REJECT"
    assert weak_item["factors"]["confidence"] == 0.9
    assert weak_item["factors"]["confidence_pct"] == 90.0
    assert weak_item["factors"]["fairness_risk"] == 0.05
    assert weak_item["factors"]["fairness_risk_pct"] == 5.0
    assert weak_item["presentation"]["status_label"] == "Rejected"
    assert weak_item["presentation"]["outcome_group_key"] == "do_not_advance"


def test_admin_finalize_review_uses_seeded_actor(monkeypatch, tmp_path):
    _configure_decision_intelligence(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")
    seeded_admin = _seeded_admin_user()

    review = _seed_open_review(suffix="finalize")
    review_id = int(review["id"])
    assign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": int(seeded_admin["id"]), "note": "Assign to seeded admin"},
    )
    assert assign.status_code == 200

    finalize_response = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={
            "action": "ACCEPT",
            "reason": "Candidate meets role expectations after review.",
            "summary": "Clear outcome with acceptable risk profile.",
        },
    )
    assert finalize_response.status_code == 200
    payload = finalize_response.json()
    assert payload["status"] == "RESOLVED"
    final_decision = payload["final_decision"]
    assert final_decision["final_action"] == "ACCEPT"
    assert int(final_decision["decided_by_user_id"]) == int(seeded_admin["id"])
    assert final_decision["final_summary"]
    assert payload["escalation"]["category"] == "FAIRNESS"
    assert payload["escalation"]["original_decision"]["reason_code"] == "FAIRNESS_REVIEW_REQUIRED"
    assert payload["decision_delta"] == {
        "original_action": "ESCALATE",
        "final_action": "ACCEPT",
        "changed": True,
    }


def test_decision_intelligence_contract_gate_passes(monkeypatch, tmp_path):
    _configure_decision_intelligence(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    response = client.get("/api/admin/contracts/decision-intelligence")
    assert response.status_code == 200
    payload = response.json()
    assert payload["contract_group"] == "decision-intelligence"
    assert payload["status"] == "pass"
    assert payload["missing_total"] == 0

    alias_response = client.get("/api/admin/parity/milestone-4")
    assert alias_response.status_code == 200
    alias_payload = alias_response.json()
    assert alias_payload["deprecated"] is True
    assert alias_payload["canonical_path"] == "/api/admin/contracts/decision-intelligence"


def test_false_negative_feedback_loop_is_bounded_and_admin_visible(monkeypatch, tmp_path):
    _configure_decision_intelligence(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    for idx in range(6):
        review = _seed_open_review(suffix=f"fn_feedback_{idx}")
        review_id = int(review["id"])
        create_feedback = client.post(
            f"/api/admin/reviews/{review_id}/false-negative-feedback",
            json={
                "requirement_skill": "aws",
                "candidate_skill": "azure",
                "target_scope": "BOTH",
                "recommended_credit": 1.0,
                "evidence_note": "Candidate had equivalent cloud delivery history and should not have been down-ranked.",
                "outcome_action": "ACCEPT",
            },
        )
        assert create_feedback.status_code == 200
        feedback = create_feedback.json()["feedback"]
        assert feedback["transfer_group"] == "cloud"
        assert feedback["target_scope"] == "BOTH"

    listing = client.get("/api/admin/feedback/false-negatives?limit=20")
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["count"] >= 6
    scopes = payload["tuning_summary"]["scopes"]
    matching = scopes["matching"]
    auto_review = scopes["auto_review"]
    assert matching["sample_size"] >= 6
    assert auto_review["sample_size"] >= 6
    assert matching["proposed_credit"] >= matching["current_credit"]
    assert auto_review["proposed_credit"] >= auto_review["current_credit"]
    assert (
        matching["proposed_credit"] - matching["current_credit"]
        <= orchestrator_app.FALSE_NEGATIVE_REVIEW_MAX_STEP + 1e-9
    )
    assert (
        auto_review["proposed_credit"] - auto_review["current_credit"]
        <= orchestrator_app.FALSE_NEGATIVE_REVIEW_MAX_STEP + 1e-9
    )


def test_false_negative_feedback_rejects_invalid_transferable_pair(monkeypatch, tmp_path):
    _configure_decision_intelligence(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/admin/health")

    review = _seed_open_review(suffix="fn_invalid_pair")
    response = client.post(
        f"/api/admin/reviews/{int(review['id'])}/false-negative-feedback",
        json={
            "requirement_skill": "aws",
            "candidate_skill": "amazon web services",
            "target_scope": "BOTH",
            "recommended_credit": 0.8,
            "evidence_note": "Alias-only mismatch should use normalization, not transferability tuning.",
            "outcome_action": "ACCEPT",
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"]["error_code"] == "FALSE_NEGATIVE_TRANSFER_PAIR_INVALID"
