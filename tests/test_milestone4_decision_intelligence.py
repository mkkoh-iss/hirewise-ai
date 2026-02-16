"""Milestone 4 (R9, R11) ranking, GPT summary metadata, and parity tests."""
from __future__ import annotations

import json
import sqlite3
import time

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from services.orchestrator.auth import hash_password, normalize_email, validate_password_strength


def _configure_ranking_auth(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "n" * 32)
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "AUTH_REGISTER_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "AUTH_TOKEN_PEPPER", "")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)
    orchestrator_db.init_db()


def _create_user(*, email: str, password: str, role: str) -> None:
    normalized_email = normalize_email(email)
    normalized_password = validate_password_strength(
        password,
        min_length=orchestrator_app.AUTH_PASSWORD_MIN_LENGTH,
    )
    digest = hash_password(
        normalized_password,
        iterations=orchestrator_app.AUTH_PASSWORD_HASH_ITERATIONS,
    )
    try:
        orchestrator_db.create_user(
            email=normalized_email,
            role=role,
            password_hash=digest.digest,
            password_salt=digest.salt,
        )
    except sqlite3.IntegrityError:
        pass


def _login_user(client: TestClient, *, email: str, password: str) -> dict:
    response = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200
    return response.json()


def _seed_scored_screening(
    *,
    job_id: int,
    candidate_id: str,
    score: float,
    confidence: float,
    fairness_flags: list[str] | None = None,
    bias_detected: bool = False,
    action: str = "ACCEPT",
    should_escalate: bool = False,
) -> int:
    fairness_flags = fairness_flags or []
    try:
        orchestrator_db.create_candidate(candidate_id, "text", f"Resume for {candidate_id}")
    except sqlite3.IntegrityError:
        pass

    screening = orchestrator_db.create_screening_job(job_id, candidate_id)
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
                "escalation_decision": {
                    "action": action,
                    "confidence": confidence,
                    "reason": "ranking regression test",
                }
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
        title=f"Milestone 4 Review Job {suffix}",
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
            "explanation": "Escalation required for milestone 4 finalization checks.",
            "reasoning_trace": {
                "fairness_review": {
                    "fairness_audit": {
                        "flags": ["requires_manual_review"],
                        "bias_detected": False,
                    }
                },
            },
        },
    )
    assert review is not None
    return review


def _assign_review(client: TestClient, *, review_id: int, token_actor: str, assignee_user_id: int) -> None:
    assign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": assignee_user_id, "note": "Assign for milestone 4 test"},
        headers={"Authorization": f"Bearer {token_actor}"},
    )
    assert assign.status_code == 200


def test_top_candidates_config_fingerprint_changes_when_weights_change(monkeypatch):
    baseline = orchestrator_app._top_candidates_config_fingerprint()
    assert baseline == orchestrator_app._top_candidates_config_fingerprint()

    monkeypatch.setattr(orchestrator_app, "TOP_CANDIDATES_SCORE_WEIGHT_NORM", 0.50)
    monkeypatch.setattr(orchestrator_app, "TOP_CANDIDATES_FAIRNESS_WEIGHT_NORM", 0.30)
    monkeypatch.setattr(orchestrator_app, "TOP_CANDIDATES_CONFIDENCE_WEIGHT_NORM", 0.20)

    changed = orchestrator_app._top_candidates_config_fingerprint()
    assert changed != baseline


def test_final_summary_prompt_payload_field_level_truncation_produces_valid_json(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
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


def test_top_candidates_ignores_legacy_snapshot_rows_without_config_fingerprint(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.rank.legacy@example.com", password="StrongPass!123", role="ADMIN")
    admin_token = _login_user(client, email="admin.rank.legacy@example.com", password="StrongPass!123")["access_token"]

    job = orchestrator_db.create_job(
        title="Top Candidate Legacy Fingerprint Job",
        description="Role for legacy fingerprint cache isolation checks",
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
        candidate_id="cand_m4_legacy_1",
        score=88.0,
        confidence=0.91,
        fairness_flags=[],
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_legacy_2",
        score=82.0,
        confidence=0.87,
        fairness_flags=[],
    )

    screenings = orchestrator_db.list_rankable_screenings_for_job(job_id)
    ranking_result, input_hash, candidate_count = orchestrator_app._build_top_candidates_result(
        job=orchestrator_db.get_job(job_id, include_archived=True),
        limit=3,
        screenings=screenings,
    )
    watermark = orchestrator_db.get_rankable_screenings_watermark(job_id)["watermark"]

    legacy_result = dict(ranking_result)
    legacy_result["items"] = [
        {
            "rank": 1,
            "candidate_id": "legacy_snapshot_candidate",
            "screening_id": 0,
            "composite_score": 1.0,
            "composite_score_percent": 100.0,
            "factors": {},
        }
    ]

    with sqlite3.connect(orchestrator_db.DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO ranking_snapshots (
                job_id,
                limit_value,
                algorithm_version,
                config_fingerprint,
                watermark,
                input_hash,
                candidate_count,
                result_json,
                created_by_user_id,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            """,
            (
                job_id,
                3,
                orchestrator_app.TOP_CANDIDATES_ALGORITHM_VERSION,
                "",
                watermark,
                input_hash,
                candidate_count,
                json.dumps(legacy_result, ensure_ascii=True),
                None,
            ),
        )
        conn.commit()

    response = client.get(
        f"/api/admin/jobs/{job_id}/top-candidates?limit=3",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["snapshot"]["cache_hit"] is False
    assert payload["snapshot"]["watermark_hit"] is False
    assert payload["snapshot"]["config_fingerprint"]
    assert payload["items"][0]["candidate_id"] != "legacy_snapshot_candidate"


def test_admin_top_candidates_rejects_invalid_limit_and_non_admin_access(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.rank.auth@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="candidate.rank.auth@example.com", password="StrongPass!123", role="CANDIDATE")
    admin_token = _login_user(client, email="admin.rank.auth@example.com", password="StrongPass!123")["access_token"]
    candidate_token = _login_user(client, email="candidate.rank.auth@example.com", password="StrongPass!123")[
        "access_token"
    ]

    job = orchestrator_db.create_job(
        title="Top Candidate Auth Job",
        description="Role for ranking auth checks",
        mandatory_skills=["Python"],
        preferred_skills=["FastAPI"],
        structured_requirements={
            "mandatory_skills": ["Python"],
            "preferred_skills": ["FastAPI"],
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )
    _seed_scored_screening(
        job_id=int(job["id"]),
        candidate_id="cand_m4_auth_1",
        score=95.0,
        confidence=0.92,
        fairness_flags=[],
    )

    invalid_limit = client.get(
        f"/api/admin/jobs/{job['id']}/top-candidates?limit=2",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert invalid_limit.status_code == 400
    assert invalid_limit.json()["detail"]["error_code"] == "TOP_CANDIDATES_LIMIT_INVALID"

    invalid_job_id = client.get(
        "/api/admin/jobs/-1/top-candidates?limit=3",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert invalid_job_id.status_code == 400
    assert invalid_job_id.json()["detail"]["error_code"] == "JOB_ID_INVALID"

    candidate_forbidden = client.get(
        f"/api/admin/jobs/{job['id']}/top-candidates?limit=3",
        headers={"Authorization": f"Bearer {candidate_token}"},
    )
    assert candidate_forbidden.status_code == 403


def test_admin_top_candidates_ranks_dedupes_and_caches_snapshot(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.rank.cache@example.com", password="StrongPass!123", role="ADMIN")
    admin_token = _login_user(client, email="admin.rank.cache@example.com", password="StrongPass!123")["access_token"]

    job = orchestrator_db.create_job(
        title="Top Candidate Cache Job",
        description="Role for deterministic ranking checks",
        mandatory_skills=["Python"],
        preferred_skills=["SQL"],
        structured_requirements={
            "mandatory_skills": ["Python"],
            "preferred_skills": ["SQL"],
            "nice_to_have": [],
            "experience_level": "senior",
        },
    )
    job_id = int(job["id"])

    # Candidate with two screenings: latest should win.
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_dup",
        score=99.0,
        confidence=0.95,
        fairness_flags=[],
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_dup",
        score=40.0,
        confidence=0.55,
        fairness_flags=["bias_marker"],
        bias_detected=True,
        action="ESCALATE",
        should_escalate=True,
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_best",
        score=85.0,
        confidence=0.9,
        fairness_flags=[],
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_mid",
        score=70.0,
        confidence=0.8,
        fairness_flags=["manual_review"],
    )

    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_archived",
        score=98.0,
        confidence=0.98,
        fairness_flags=[],
    )
    assert orchestrator_db.archive_candidate("cand_m4_archived")

    orchestrator_db.create_candidate("cand_m4_failed", "text", "Resume failed")
    failed_screening = orchestrator_db.create_screening_job(job_id, "cand_m4_failed")
    orchestrator_db.set_screening_job_failed(int(failed_screening["id"]), "timeout")

    original_list_rankable = orchestrator_app.list_rankable_screenings_for_job
    list_rankable_calls = {"count": 0}

    def _counted_list_rankable(resolved_job_id: int):
        list_rankable_calls["count"] += 1
        return original_list_rankable(resolved_job_id)

    monkeypatch.setattr(orchestrator_app, "list_rankable_screenings_for_job", _counted_list_rankable)

    first = client.get(
        f"/api/admin/jobs/{job_id}/top-candidates?limit=3",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert first.status_code == 200
    first_payload = first.json()

    assert first_payload["limit"] == 3
    assert first_payload["total_candidates_considered"] == 3
    assert first_payload["snapshot"]["cache_hit"] is False
    assert first_payload["snapshot"]["watermark_hit"] is False
    first_config_fingerprint = first_payload["snapshot"]["config_fingerprint"]
    assert first_config_fingerprint
    assert first_payload["items"][0]["candidate_id"] == "cand_m4_best"
    assert first_payload["items"][1]["candidate_id"] == "cand_m4_mid"
    assert first_payload["items"][2]["candidate_id"] == "cand_m4_dup"
    assert first_payload["items"][2]["factors"]["bias_detected"] is True
    assert first_payload["items"][2]["factors"]["fairness_risk"] == 1.0
    first_snapshot_id = int(first_payload["snapshot"]["id"])

    second = client.get(
        f"/api/admin/jobs/{job_id}/top-candidates?limit=3",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert second.status_code == 200
    second_payload = second.json()
    assert second_payload["snapshot"]["cache_hit"] is True
    assert second_payload["snapshot"]["watermark_hit"] is True
    assert second_payload["snapshot"]["config_fingerprint"] == first_config_fingerprint
    assert int(second_payload["snapshot"]["id"]) == first_snapshot_id
    assert [item["candidate_id"] for item in second_payload["items"]] == [
        "cand_m4_best",
        "cand_m4_mid",
        "cand_m4_dup",
    ]
    monkeypatch.setattr(orchestrator_app, "TOP_CANDIDATES_SCORE_WEIGHT_NORM", 0.50)
    monkeypatch.setattr(orchestrator_app, "TOP_CANDIDATES_FAIRNESS_WEIGHT_NORM", 0.30)
    monkeypatch.setattr(orchestrator_app, "TOP_CANDIDATES_CONFIDENCE_WEIGHT_NORM", 0.20)

    third = client.get(
        f"/api/admin/jobs/{job_id}/top-candidates?limit=3",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert third.status_code == 200
    third_payload = third.json()
    assert third_payload["snapshot"]["cache_hit"] is False
    assert third_payload["snapshot"]["watermark_hit"] is False
    assert third_payload["snapshot"]["config_fingerprint"] != first_config_fingerprint
    assert int(third_payload["snapshot"]["id"]) != first_snapshot_id

    assert list_rankable_calls["count"] == 2


def test_admin_finalize_review_persists_gpt5_summary_metadata(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.m4.finalize.one@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.m4.finalize.two@example.com", password="StrongPass!123", role="ADMIN")
    token_one = _login_user(client, email="admin.m4.finalize.one@example.com", password="StrongPass!123")[
        "access_token"
    ]
    token_two = _login_user(client, email="admin.m4.finalize.two@example.com", password="StrongPass!123")[
        "access_token"
    ]
    assignee_user_id = int(
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_two}"}).json()["user"]["id"]
    )

    review = _seed_open_review(suffix="gpt_summary")
    review_id = int(review["id"])

    assign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": assignee_user_id, "note": "Assign for GPT summary metadata test"},
        headers={"Authorization": f"Bearer {token_one}"},
    )
    assert assign.status_code == 200

    async def _fake_generate_summary(**_kwargs):
        return (
            "AI-generated summary for milestone 4 decision support.",
            {
                "provider": "openai",
                "model": "gpt-5",
                "latency_ms": 42.3,
                "error_code": "",
                "run_id": "run_m4_gpt",
                "used_fallback": False,
                "decision_support": {
                    "recommended_action": "ACCEPT",
                    "rationale": "High match quality with manageable fairness risk.",
                },
            },
        )

    monkeypatch.setattr(orchestrator_app, "_generate_final_summary_with_decision_support", _fake_generate_summary)

    finalize = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={
            "action": "ACCEPT",
            "reason": "Accept after manual policy verification.",
            "summary": "",
        },
        headers={"Authorization": f"Bearer {token_two}"},
    )
    assert finalize.status_code == 200
    payload = finalize.json()
    assert payload["final_decision"]["final_summary"] == "AI-generated summary for milestone 4 decision support."
    provenance = payload["final_decision"]["provenance"]
    assert provenance["summary_source"] == "gpt-5"
    assert provenance["summary_generated"] is True
    assert provenance["summary_model_metadata"]["model"] == "gpt-5"
    assert provenance["summary_model_metadata"]["run_id"] == "run_m4_gpt"
    assert provenance["summary_model_metadata"]["error_code"] == ""
    assert provenance["decision_support"]["recommended_action"] == "ACCEPT"


def test_admin_finalize_review_fallback_summary_records_error_metadata(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.m4.fallback.one@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.m4.fallback.two@example.com", password="StrongPass!123", role="ADMIN")
    token_one = _login_user(client, email="admin.m4.fallback.one@example.com", password="StrongPass!123")[
        "access_token"
    ]
    token_two = _login_user(client, email="admin.m4.fallback.two@example.com", password="StrongPass!123")[
        "access_token"
    ]
    assignee_user_id = int(
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_two}"}).json()["user"]["id"]
    )

    review = _seed_open_review(suffix="fallback_summary")
    review_id = int(review["id"])

    assign = client.post(
        f"/api/admin/reviews/{review_id}/assign",
        json={"assignee_user_id": assignee_user_id, "note": "Assign for fallback summary metadata test"},
        headers={"Authorization": f"Bearer {token_one}"},
    )
    assert assign.status_code == 200

    async def _fake_generate_summary_failure(**_kwargs):
        return (
            None,
            {
                "provider": "openai",
                "model": "gpt-5",
                "latency_ms": 15.0,
                "error_code": "OPENAI_TIMEOUT",
                "run_id": "run_m4_timeout",
                "used_fallback": True,
                "decision_support": {},
            },
        )

    monkeypatch.setattr(
        orchestrator_app,
        "_generate_final_summary_with_decision_support",
        _fake_generate_summary_failure,
    )

    finalize = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={
            "action": "REJECT",
            "reason": "Reject based on unresolved risk indicators.",
            "summary": "",
        },
        headers={"Authorization": f"Bearer {token_two}"},
    )
    assert finalize.status_code == 200
    payload = finalize.json()
    assert payload["final_decision"]["final_summary"]
    provenance = payload["final_decision"]["provenance"]
    assert provenance["summary_source"] == "fallback_template"
    assert provenance["summary_generated"] is True
    assert provenance["summary_model_metadata"]["error_code"] == "OPENAI_TIMEOUT"
    assert provenance["summary_model_metadata"]["run_id"] == "run_m4_timeout"


def test_admin_finalize_review_redacted_output_triggers_fallback_and_error_code(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.m4.redacted.one@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.m4.redacted.two@example.com", password="StrongPass!123", role="ADMIN")
    token_one = _login_user(client, email="admin.m4.redacted.one@example.com", password="StrongPass!123")[
        "access_token"
    ]
    token_two = _login_user(client, email="admin.m4.redacted.two@example.com", password="StrongPass!123")[
        "access_token"
    ]
    assignee_user_id = int(
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_two}"}).json()["user"]["id"]
    )

    review = _seed_open_review(suffix="redacted_output")
    review_id = int(review["id"])
    _assign_review(client, review_id=review_id, token_actor=token_one, assignee_user_id=assignee_user_id)

    async def _fake_generate_summary_redacted(**_kwargs):
        return (
            "    ",
            {
                "provider": "openai",
                "model": "gpt-5",
                "latency_ms": 11.5,
                "error_code": "",
                "run_id": "run_m4_redacted",
                "used_fallback": True,
                "decision_support": {"recommended_action": "ACCEPT", "rationale": "token=unsafe-value"},
            },
        )

    monkeypatch.setattr(orchestrator_app, "_generate_final_summary_with_decision_support", _fake_generate_summary_redacted)

    finalize = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={
            "action": "ACCEPT",
            "reason": "Accept after sanitized output checks.",
            "summary": "",
        },
        headers={"Authorization": f"Bearer {token_two}"},
    )
    assert finalize.status_code == 200
    payload = finalize.json()
    provenance = payload["final_decision"]["provenance"]
    assert provenance["summary_source"] == "fallback_template"
    assert provenance["summary_model_metadata"]["error_code"] == "OPENAI_OUTPUT_REDACTED"
    assert provenance["summary_model_metadata"]["run_id"] == "run_m4_redacted"
    assert "[REDACTED_SECRET_ASSIGNMENT]" in provenance["decision_support"]["rationale"]


def test_admin_finalize_review_sanitizes_generated_summary_and_decision_support(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.m4.sanitize.one@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.m4.sanitize.two@example.com", password="StrongPass!123", role="ADMIN")
    token_one = _login_user(client, email="admin.m4.sanitize.one@example.com", password="StrongPass!123")[
        "access_token"
    ]
    token_two = _login_user(client, email="admin.m4.sanitize.two@example.com", password="StrongPass!123")[
        "access_token"
    ]
    assignee_user_id = int(
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_two}"}).json()["user"]["id"]
    )

    review = _seed_open_review(suffix="sanitize_generated")
    review_id = int(review["id"])
    _assign_review(client, review_id=review_id, token_actor=token_one, assignee_user_id=assignee_user_id)

    async def _fake_generate_summary(**_kwargs):
        return (
            "Contact reviewer@example.com and bearer sk-1234567890ABCDEFGHIJ for approval.",
            {
                "provider": "openai",
                "model": "gpt-5",
                "latency_ms": 14.5,
                "error_code": "",
                "run_id": "run_m4_sanitize",
                "used_fallback": False,
                "decision_support": {
                    "recommended_action": "ACCEPT",
                    "rationale": "Decision reviewed by reviewer@example.com token=abc123",
                },
            },
        )

    monkeypatch.setattr(orchestrator_app, "_generate_final_summary_with_decision_support", _fake_generate_summary)

    finalize = client.post(
        f"/api/admin/reviews/{review_id}/finalize",
        json={
            "action": "ACCEPT",
            "reason": "Proceed after sanitized summary persistence check.",
            "summary": "",
        },
        headers={"Authorization": f"Bearer {token_two}"},
    )
    assert finalize.status_code == 200
    payload = finalize.json()
    assert "[REDACTED_EMAIL]" in payload["final_decision"]["final_summary"]
    assert "[REDACTED_TOKEN]" in payload["final_decision"]["final_summary"]
    assert "reviewer@example.com" not in payload["final_decision"]["final_summary"]
    provenance = payload["final_decision"]["provenance"]
    rationale = provenance["decision_support"]["rationale"]
    assert "[REDACTED_EMAIL]" in rationale
    assert "[REDACTED_SECRET_ASSIGNMENT]" in rationale
    assert "reviewer@example.com" not in rationale


def test_api_final_decisions_include_summary_model_metadata_for_gpt_and_fallback(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.m4.list.one@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.m4.list.two@example.com", password="StrongPass!123", role="ADMIN")
    token_one = _login_user(client, email="admin.m4.list.one@example.com", password="StrongPass!123")["access_token"]
    token_two = _login_user(client, email="admin.m4.list.two@example.com", password="StrongPass!123")["access_token"]
    assignee_user_id = int(
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_two}"}).json()["user"]["id"]
    )

    review_gpt = _seed_open_review(suffix="list_gpt")
    review_fallback = _seed_open_review(suffix="list_fallback")

    for review in (review_gpt, review_fallback):
        assigned = client.post(
            f"/api/admin/reviews/{int(review['id'])}/assign",
            json={"assignee_user_id": assignee_user_id, "note": "Assign for final-decision listing metadata test"},
            headers={"Authorization": f"Bearer {token_one}"},
        )
        assert assigned.status_code == 200

    review_gpt_id = int(review_gpt["id"])
    review_fallback_id = int(review_fallback["id"])

    async def _fake_generate_summary(**kwargs):
        review = kwargs["review"]
        if int(review["id"]) == review_gpt_id:
            return (
                "GPT summary for list endpoint verification.",
                {
                    "provider": "openai",
                    "model": "gpt-5",
                    "latency_ms": 31.2,
                    "error_code": "",
                    "run_id": "run_list_gpt",
                    "used_fallback": False,
                    "decision_support": {
                        "recommended_action": "ACCEPT",
                        "rationale": "Strong alignment after human verification.",
                    },
                },
            )
        return (
            None,
            {
                "provider": "openai",
                "model": "gpt-5",
                "latency_ms": 44.1,
                "error_code": "OPENAI_TIMEOUT",
                "run_id": "run_list_timeout",
                "used_fallback": True,
                "decision_support": {},
            },
        )

    monkeypatch.setattr(orchestrator_app, "_generate_final_summary_with_decision_support", _fake_generate_summary)

    finalize_gpt = client.post(
        f"/api/admin/reviews/{review_gpt_id}/finalize",
        json={"action": "ACCEPT", "reason": "Approve for advancement.", "summary": ""},
        headers={"Authorization": f"Bearer {token_two}"},
    )
    assert finalize_gpt.status_code == 200

    finalize_fallback = client.post(
        f"/api/admin/reviews/{review_fallback_id}/finalize",
        json={"action": "REJECT", "reason": "Reject due to unresolved risk.", "summary": ""},
        headers={"Authorization": f"Bearer {token_two}"},
    )
    assert finalize_fallback.status_code == 200

    listed = client.get(
        "/api/admin/final-decisions?page=1&page_size=50",
        headers={"Authorization": f"Bearer {token_one}"},
    )
    assert listed.status_code == 200
    listed_payload = listed.json()
    assert listed_payload["total"] == 2

    by_review = {int(item["review_id"]): item for item in listed_payload["items"]}
    assert review_gpt_id in by_review
    assert review_fallback_id in by_review

    gpt_provenance = by_review[review_gpt_id]["provenance"]
    assert gpt_provenance["summary_source"] == "gpt-5"
    assert gpt_provenance["summary_model_metadata"]["model"] == "gpt-5"
    assert gpt_provenance["summary_model_metadata"]["run_id"] == "run_list_gpt"
    assert gpt_provenance["summary_model_metadata"]["error_code"] == ""

    fallback_provenance = by_review[review_fallback_id]["provenance"]
    assert fallback_provenance["summary_source"] == "fallback_template"
    assert fallback_provenance["summary_model_metadata"]["model"] == "gpt-5"
    assert fallback_provenance["summary_model_metadata"]["run_id"] == "run_list_timeout"
    assert fallback_provenance["summary_model_metadata"]["error_code"] == "OPENAI_TIMEOUT"


def test_final_summary_prompt_payload_redacts_sensitive_fields(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    review = _seed_open_review(suffix="redaction")

    payload = orchestrator_app._build_final_summary_ai_prompt_payload(
        review=review,
        screening_result={
            "screening_result": {
                "explanation": (
                    "Contact jane.doe@example.com or +1 (415) 555-0102. "
                    "Use bearer sk-1234567890ABCDEF1234567890 for follow-up."
                )
            }
        },
        final_action="ACCEPT",
        final_reason="Reviewer email reviewer@example.com token=supersecretvalue12345",
    )

    assert "candidate_id" not in payload
    assert payload["candidate_ref"].startswith("cand_")
    assert "[REDACTED_EMAIL]" in payload["final_reason"]
    assert "[REDACTED_SECRET_ASSIGNMENT]" in payload["final_reason"]
    assert "[REDACTED_EMAIL]" in payload["model_explanation_excerpt"]
    assert "[REDACTED_PHONE]" in payload["model_explanation_excerpt"]
    assert "[REDACTED_TOKEN]" in payload["model_explanation_excerpt"]
    assert "jane.doe@example.com" not in payload["model_explanation_excerpt"]
    assert "reviewer@example.com" not in payload["final_reason"]


def test_top_candidates_large_pool_benchmark_sanity(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.rank.benchmark@example.com", password="StrongPass!123", role="ADMIN")
    admin_token = _login_user(client, email="admin.rank.benchmark@example.com", password="StrongPass!123")[
        "access_token"
    ]

    job = orchestrator_db.create_job(
        title="Top Candidate Benchmark Job",
        description="Role for ranking benchmark sanity checks",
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

    candidate_count = 140
    for idx in range(candidate_count):
        score = float(50 + (idx % 50))
        confidence = 0.55 + ((idx % 30) / 100.0)
        fairness_flags = [] if idx % 4 else ["manual_review"]
        _seed_scored_screening(
            job_id=job_id,
            candidate_id=f"cand_m4_perf_{idx:03d}",
            score=score,
            confidence=confidence,
            fairness_flags=fairness_flags,
            action="ACCEPT",
            should_escalate=False,
        )

    started = time.perf_counter()
    response = client.get(
        f"/api/admin/jobs/{job_id}/top-candidates?limit=5",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    assert response.status_code == 200
    payload = response.json()
    assert payload["total_candidates_considered"] == candidate_count
    assert len(payload["items"]) == 5
    # Lightweight perf sanity guard; avoids strict micro-benchmark flakiness.
    assert elapsed_ms < 8000.0


def test_latency_metrics_include_milestone4_ranking_and_finalize_modes(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.m4.metrics.one@example.com", password="StrongPass!123", role="ADMIN")
    _create_user(email="admin.m4.metrics.two@example.com", password="StrongPass!123", role="ADMIN")
    token_one = _login_user(client, email="admin.m4.metrics.one@example.com", password="StrongPass!123")["access_token"]
    token_two = _login_user(client, email="admin.m4.metrics.two@example.com", password="StrongPass!123")["access_token"]
    assignee_user_id = int(
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_two}"}).json()["user"]["id"]
    )

    job = orchestrator_db.create_job(
        title="Milestone 4 Metrics Job",
        description="Role for latency mode instrumentation checks",
        mandatory_skills=["Python"],
        preferred_skills=["SQL"],
        structured_requirements={
            "mandatory_skills": ["Python"],
            "preferred_skills": ["SQL"],
            "nice_to_have": [],
            "experience_level": "senior",
        },
    )
    job_id = int(job["id"])
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_metrics_1",
        score=91.0,
        confidence=0.94,
        fairness_flags=[],
    )
    _seed_scored_screening(
        job_id=job_id,
        candidate_id="cand_m4_metrics_2",
        score=84.0,
        confidence=0.86,
        fairness_flags=["manual_review"],
    )

    first_ranking = client.get(
        f"/api/admin/jobs/{job_id}/top-candidates?limit=3",
        headers={"Authorization": f"Bearer {token_one}"},
    )
    assert first_ranking.status_code == 200
    assert first_ranking.json()["snapshot"]["cache_hit"] is False

    second_ranking = client.get(
        f"/api/admin/jobs/{job_id}/top-candidates?limit=3",
        headers={"Authorization": f"Bearer {token_one}"},
    )
    assert second_ranking.status_code == 200
    assert second_ranking.json()["snapshot"]["watermark_hit"] is True

    original_watermark = orchestrator_app.get_rankable_screenings_watermark
    call_count = {"count": 0}

    def _unstable_watermark(resolved_job_id: int):
        payload = dict(original_watermark(resolved_job_id))
        call_count["count"] += 1
        payload["watermark"] = f"{payload.get('watermark', '')}_unstable_{call_count['count']}"
        return payload

    monkeypatch.setattr(orchestrator_app, "get_rankable_screenings_watermark", _unstable_watermark)
    third_ranking = client.get(
        f"/api/admin/jobs/{job_id}/top-candidates?limit=3",
        headers={"Authorization": f"Bearer {token_one}"},
    )
    assert third_ranking.status_code == 200
    assert third_ranking.json()["snapshot"]["cache_hit"] is True
    assert third_ranking.json()["snapshot"]["watermark_hit"] is False

    review_manual = _seed_open_review(suffix="latency_manual")
    review_gpt = _seed_open_review(suffix="latency_gpt")
    review_fallback = _seed_open_review(suffix="latency_fallback")
    for review in (review_manual, review_gpt, review_fallback):
        _assign_review(
            client,
            review_id=int(review["id"]),
            token_actor=token_one,
            assignee_user_id=assignee_user_id,
        )

    manual_finalize = client.post(
        f"/api/admin/reviews/{int(review_manual['id'])}/finalize",
        json={
            "action": "ACCEPT",
            "reason": "Manual path for metrics instrumentation.",
            "summary": "Manually authored summary.",
        },
        headers={"Authorization": f"Bearer {token_two}"},
    )
    assert manual_finalize.status_code == 200

    review_gpt_id = int(review_gpt["id"])

    async def _fake_generate_summary(**kwargs):
        current_review = kwargs["review"]
        if int(current_review["id"]) == review_gpt_id:
            return (
                "Generated summary for latency metrics test.",
                {
                    "provider": "openai",
                    "model": "gpt-5",
                    "latency_ms": 20.5,
                    "error_code": "",
                    "run_id": "run_metrics_gpt",
                    "used_fallback": False,
                    "decision_support": {"recommended_action": "ACCEPT", "rationale": "safe rationale"},
                },
            )
        return (
            None,
            {
                "provider": "openai",
                "model": "gpt-5",
                "latency_ms": 30.2,
                "error_code": "OPENAI_TIMEOUT",
                "run_id": "run_metrics_timeout",
                "used_fallback": True,
                "decision_support": {},
            },
        )

    monkeypatch.setattr(orchestrator_app, "_generate_final_summary_with_decision_support", _fake_generate_summary)

    gpt_finalize = client.post(
        f"/api/admin/reviews/{review_gpt_id}/finalize",
        json={"action": "ACCEPT", "reason": "Generated path for metrics instrumentation.", "summary": ""},
        headers={"Authorization": f"Bearer {token_two}"},
    )
    assert gpt_finalize.status_code == 200

    fallback_finalize = client.post(
        f"/api/admin/reviews/{int(review_fallback['id'])}/finalize",
        json={"action": "REJECT", "reason": "Fallback path for metrics instrumentation.", "summary": ""},
        headers={"Authorization": f"Bearer {token_two}"},
    )
    assert fallback_finalize.status_code == 200

    metrics = client.get(
        "/api/perf/latency",
        headers={"Authorization": f"Bearer {token_one}"},
    )
    assert metrics.status_code == 200
    payload = metrics.json()["metrics"]

    ranking_metrics = payload["GET /api/admin/jobs/{job_id}/top-candidates"]
    assert "computed" in ranking_metrics
    assert "watermark_hit" in ranking_metrics
    assert "snapshot_hit" in ranking_metrics

    finalize_metrics = payload["POST /api/admin/reviews/{review_id}/finalize"]
    assert "manual" in finalize_metrics
    assert "gpt-5" in finalize_metrics
    assert "fallback_template" in finalize_metrics


def test_milestone4_parity_gate_passes(monkeypatch, tmp_path):
    _configure_ranking_auth(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)

    _create_user(email="admin.parity4@example.com", password="StrongPass!123", role="ADMIN")
    admin_token = _login_user(client, email="admin.parity4@example.com", password="StrongPass!123")["access_token"]

    parity = client.get(
        "/api/admin/parity/milestone-4",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert parity.status_code == 200
    payload = parity.json()
    assert payload["milestone"] == "4"
    assert payload["status"] == "pass"
    assert payload["missing_total"] == 0
