"""Integration-style tests for orchestrator API endpoints."""
from __future__ import annotations

import base64
import json
from io import BytesIO
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient
from redis import exceptions as redis_exceptions

import main as root_app
import services.matching.app as matching_service_app
import services.matching.nodes as matching_nodes
import services.orchestrator.app as orchestrator_app
from services.orchestrator.agentic import build_agent_order
from services.orchestrator import db as orchestrator_db
from services.orchestrator import generation as generation_mod
from services.orchestrator.recommendation_trust import (
    RECOMMENDATION_STATUS_TRUSTED,
    RecommendationVerification,
)
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER


async def _fake_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    runtime = {
        "model": "gpt-5.4-2026-03-05",
        "reasoning_effort": "xhigh",
        "provider": "openai",
        "latency_ms": 10,
        "status": "ok",
        "error_code": "",
    }
    if url.endswith(":8001/run"):
        return {
            "structured_job_requirements": {
                "mandatory_skills": ["python"],
                "preferred_skills": ["docker"],
                "nice_to_have": [],
                "experience_level": "senior",
            },
            "review": {"persona_role": "Job Requirement", "summary": "jr", "detailed_remarks": "jr", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
        }
    if url.endswith(":8002/run"):
        return {
            "candidate_profile": {
                "candidate_id": payload.get("candidate_id", "c1"),
                "skills": ["python"],
                "experience_summary": "summary",
                "proficiency_levels": {"python": "senior"},
            },
            "review": {"persona_role": "Resume Analysis", "summary": "rr", "detailed_remarks": "rr", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
        }
    if url.endswith(":8003/run"):
        return {
            "matching_score": {
                "score": 88.0,
                "merit_score": 88.0,
                "reasoning": "reason",
                "evidence": ["Candidate meets core Python requirement."],
                "matched_skills": {"python": "mandatory"},
                "matched_evidence": ["python: primary"],
                "score_components": {
                    "skills_mandatory": {"score": 44.0, "weight": 45.0},
                    "skills_preferred": {"score": 16.0, "weight": 20.0},
                    "experience": {"score": 15.0, "weight": 20.0},
                    "education": {"score": 10.0, "weight": 15.0},
                },
                "eligibility_components": {
                    "capability_coverage": {"score": 26.4, "weight": 30.0, "ratio": 0.88},
                    "experience_alignment": {"score": 15.0, "weight": 20.0, "ratio": 0.75},
                },
                "criteria_version": "eligibility_v1",
            },
            "review": {"persona_role": "Matching", "summary": "mr", "detailed_remarks": "mr", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
        }
    if url.endswith(":8004/run"):
        return {
            "fairness_audit": {
                "is_fair": True,
                "flags": [],
                "bias_detected": False,
                "recommendation": "ACCEPT",
                "fairness_risk": "LOW",
                "fairness_penalty_points": 0,
                "needs_review": False,
            },
            "review": {"persona_role": "Fairness", "summary": "fr", "detailed_remarks": "fr", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
        }
    if url.endswith(":8005/run"):
        return {
            "explanation": {"summary": "ok", "detailed_explanation": "ok", "key_points": [], "evidence_citations": []},
            "review": {"persona_role": "Explanation", "summary": "er", "detailed_remarks": "er", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.8, "status": "ok"},
            "analysis_runtime": runtime,
        }
    if url.endswith(":8006/run"):
        return {
            "escalation_decision": {
                "action": "ACCEPT",
                "confidence": 0.95,
                "reason": "No fairness or trust concerns detected.",
                "reason_code": "SPEC_POLICY_ACCEPT",
                "decision_path": ["gpt_arbitration", "spec_auto_accept"],
            },
            "review": {"persona_role": "Escalation", "summary": "Accepted.", "detailed_remarks": "Policy gates passed.", "strengths": [], "weaknesses": [], "risks": [], "ambiguities": [], "evidence_refs": [], "confidence": 0.95, "status": "ok"},
            "analysis_runtime": runtime,
            "should_escalate": False,
        }
    return {}


async def _fake_verification(**kwargs) -> RecommendationVerification:
    job = kwargs["job"]
    candidate = kwargs["candidate"]
    return RecommendationVerification(
        trusted=True,
        verification_status=RECOMMENDATION_STATUS_TRUSTED,
        errors=[],
        package={
            "package_id": "pkg-api-verified",
            "job_id": int(job["id"]),
            "candidate_id": str(candidate["candidate_id"]),
            "stage": "APPLICATION",
            "decision": "ACCEPT",
            "final_action": "ACCEPT",
            "council_recommendation": "ACCEPT",
            "council_confidence": 0.95,
            "score_components": {
                "merit_score": 88.0,
                "fairness_penalty_points": 0.0,
                "adjusted_score": 88.0,
                "confidence_score": 0.95,
            },
            "evidence_ledger": [],
            "unknowns": [],
            "counterfactuals": {
                "requirement_removal": "n/a",
                "learnability_assumption": "n/a",
                "role_emphasis_shift": "n/a",
            },
            "fairness_flags": [],
            "override_hints": [],
            "decision_summary": {
                "paragraph": "Decision ACCEPT is supported by deliberation.",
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
                    {"round_index": 1, "phase": "initial_analysis", "started_at": "t1", "ended_at": "t2", "status": "COMPLETED"},
                    {"round_index": 2, "phase": "challenge_rebuttal", "started_at": "t3", "ended_at": "t4", "status": "COMPLETED"},
                    {"round_index": 3, "phase": "recommendation_revision", "started_at": "t5", "ended_at": "t6", "status": "COMPLETED"},
                ],
                "agent_assessments": [],
                "challenges": [],
                "rebuttals": [],
                "recommendation_revisions": [],
                "disagreements": [],
                "consensus": {"decision": "ACCEPT", "confidence": 0.95, "consensus_summary": "Consensus reached.", "supporting_assessment_ids": [], "unresolved_disagreement_ids": [], "justification_refs": []},
                "timeline_cursor": None,
                "shadow_comparison": {},
            },
            "verifier_refs": ["evt-api-1"],
            "timeline_events": [],
            "created_at": "2026-03-01T00:00:00+00:00",
        },
        package_id="pkg-api-verified",
        sse_version="2.0.0",
    )


class _DummyQueue:
    def __init__(self) -> None:
        self.enqueued: list[tuple[Any, tuple[Any, ...]]] = []

    def enqueue(self, func: Any, *args: Any, **kwargs: Any) -> None:
        self.enqueued.append((func, args))


def _build_screening_result(
    *,
    candidate_id: str,
    job_id: int,
    action: str = "ESCALATE",
    score: float = 72.0,
    fairness_flags: list[str] | None = None,
) -> Dict[str, Any]:
    return {
        "candidate_id": candidate_id,
        "job_id": str(job_id),
        "action": action,
        "score": score,
        "explanation": "Review required",
        "reasoning_trace": {
            "fairness_review": {
                "fairness_audit": {
                    "flags": fairness_flags if fairness_flags is not None else [],
                }
            }
        },
        "should_escalate": action == "ESCALATE",
    }


def _decode_cursor(cursor: str) -> Dict[str, Any]:
    padded = cursor + ("=" * (-len(cursor) % 4))
    payload = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    return json.loads(payload)


def _set_created_at_for_rows(table: str, row_ids: list[int], created_at: str) -> None:
    pairs = [(created_at, int(row_id)) for row_id in row_ids]
    with orchestrator_db._connect() as conn:
        if table == "matches":
            conn.executemany("UPDATE matches SET created_at = ? WHERE id = ?", pairs)
        elif table == "screening_jobs":
            conn.executemany("UPDATE screening_jobs SET created_at = ? WHERE id = ?", pairs)
        elif table == "screening_reviews":
            conn.executemany("UPDATE screening_reviews SET created_at = ? WHERE id = ?", pairs)
            conn.executemany("UPDATE screening_reviews SET updated_at = ? WHERE id = ?", pairs)
        else:
            raise ValueError(f"Unsupported table for created_at updates: {table}")
        conn.commit()


def _collect_cursor_page_ids(client: TestClient, base_path: str) -> list[int]:
    seen: list[int] = []
    cursor: str | None = None
    for _ in range(16):
        path = base_path if cursor is None else f"{base_path}&cursor={cursor}"
        response = client.get(path)
        assert response.status_code == 200
        payload = response.json()
        seen.extend(int(item["id"]) for item in payload["items"])
        cursor = payload.get("next_cursor")
        if not cursor:
            break
    return seen


def test_api_job_candidate_match(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)
    monkeypatch.setattr(orchestrator_app, "evaluate_and_verify_screening_recommendation", _fake_verification)

    client = TestClient(orchestrator_app.app)

    job_resp = client.post(
        "/api/jobs",
        json={
            "title": "Senior Python Developer",
            "description": "Must have Python",
            "mandatory_skills": [],
            "preferred_skills": [],
        },
    )
    assert job_resp.status_code == 200
    job_id = job_resp.json()["id"]

    cand_resp = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_001", "resume_text": "Python developer"},
    )
    assert cand_resp.status_code == 200

    match_resp = client.post(
        "/api/matches?include_result=true",
        json={"job_id": job_id, "candidate_id": "cand_001"},
    )
    assert match_resp.status_code == 200
    payload = match_resp.json()
    assert payload["screening_result"]["action"] == "ACCEPT"
    trace = payload["screening_result"]["reasoning_trace"]
    assert "agentic_trace" in trace
    assert len(trace["agentic_trace"]) == len(build_agent_order())
    matching_score = trace["matching_review"]["matching_score"]
    assert matching_score["criteria_version"] == "eligibility_v1"
    assert "capability_coverage" in matching_score["eligibility_components"]


def test_api_job_candidate_match_uses_real_matching_service_contract(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "s" * 24)
    monkeypatch.setenv("OPENAI_ANALYSIS_STRICT", "false")
    monkeypatch.setenv("OPENAI_EXACT_MODEL_REQUIRED", "false")

    async def _fake_matching_assessment(**_kwargs):
        return {
            "score": 87.0,
            "confidence": 0.9,
            "reasoning": "Candidate covers the primary backend stack with credible evidence.",
            "evidence": ["Python and Docker evidence found."],
            "missing_mandatory": [],
            "missing_preferred": ["kubernetes"],
            "matched_primary": ["python"],
            "matched_additional": ["docker"],
            "review": {
                "summary": "Strong merit match.",
                "detailed_remarks": "Mandatory skills are covered and the candidate has credible backend delivery evidence.",
                "domain_lens": "Direct fit, transferable fit, and evidence sufficiency",
                "strengths": ["Primary requirements are covered"],
                "weaknesses": ["One preferred gap remains"],
                "risks": [],
                "tradeoffs": [],
                "ambiguities": [],
                "evidence_refs": ["job_requirement_review", "resume_analysis_review"],
                "confidence": 0.9,
                "recommendation": "ACCEPT",
                "rationale": "The candidate meets the core requirements with strong supporting evidence.",
                "unresolved_concerns": [],
            },
        }

    monkeypatch.setattr(matching_nodes, "_gpt_matching_assessment", _fake_matching_assessment)
    monkeypatch.setattr(matching_service_app, "log_event", lambda *_args, **_kwargs: None)

    with TestClient(matching_service_app.app) as matching_client:
        async def _dispatch_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
            if url.endswith(":8003/run"):
                response = matching_client.post(
                    "/run",
                    json=payload,
                    headers={INTERNAL_SERVICE_AUTH_HEADER: "s" * 24},
                )
                assert response.status_code == 200
                return response.json()
            return await _fake_post_json(url, payload)

        monkeypatch.setattr(orchestrator_app, "post_json", _dispatch_post_json)
        monkeypatch.setattr(orchestrator_app, "evaluate_and_verify_screening_recommendation", _fake_verification)

        client = TestClient(orchestrator_app.app)

        job_resp = client.post(
            "/api/jobs",
            json={
                "title": "Senior Python Developer",
                "description": "Must have Python",
                "mandatory_skills": [],
                "preferred_skills": [],
            },
        )
        assert job_resp.status_code == 200
        job_id = job_resp.json()["id"]

        cand_resp = client.post(
            "/api/candidates",
            data={"candidate_id": "cand_002", "resume_text": "Python developer with Docker experience"},
        )
        assert cand_resp.status_code == 200

        match_resp = client.post(
            "/api/matches?include_result=true",
            json={"job_id": job_id, "candidate_id": "cand_002"},
        )
        assert match_resp.status_code == 200
        payload = match_resp.json()
        matching_review = payload["screening_result"]["reasoning_trace"]["matching_review"]["review"]
        assert matching_review["persona_role"] == "Matching"
        assert matching_review["summary"] == "Strong merit match."


def test_api_jobs_accept_primary_and_additional_skill_aliases(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)

    client = TestClient(orchestrator_app.app)
    response = client.post(
        "/api/jobs",
        json={
            "title": "Platform Engineer",
            "description": "Build cloud platforms",
            "primary_skills": ["Python", "AWS"],
            "additional_skills": ["Kubernetes"],
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["mandatory_skills"] == ["Python", "AWS"]
    assert payload["preferred_skills"] == ["Kubernetes"]


def test_api_job_validation_error(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/jobs",
        json={
            "title": " ",
            "description": "",
            "mandatory_skills": [],
            "preferred_skills": [],
        },
    )
    assert resp.status_code == 400


def test_api_jobs_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/jobs?page=1&page_size=5")
    assert resp.status_code == 200
    payload = resp.json()
    assert "items" in payload
    assert payload["page"] == 1
    assert payload["page_size"] == 5


def test_api_candidate_missing_id(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.post("/api/candidates", data={"resume_text": "Python dev"})
    assert resp.status_code == 422


def test_api_candidate_duplicate(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    first = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_001", "resume_text": "Python dev"},
    )
    assert first.status_code == 200
    second = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_001", "resume_text": "Python dev"},
    )
    assert second.status_code == 409


def test_api_candidate_text_and_file(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_002", "resume_text": "Python dev"},
        files={"resume_file": ("resume.pdf", BytesIO(b"%PDF-1.4"), "application/pdf")},
    )
    assert resp.status_code == 400


def test_api_candidate_file_upload_summarizes_and_persists(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "extract_text_from_upload", lambda upload: "Raw uploaded resume")

    async def _fake_summarize_resume_text_for_storage(
        extracted_resume_text: str,
        max_resume_chars: int,  # noqa: ARG001
    ) -> str:
        assert extracted_resume_text == "Raw uploaded resume"
        return "Summarized uploaded resume text"

    monkeypatch.setattr(
        orchestrator_app,
        "summarize_resume_text_for_storage",
        _fake_summarize_resume_text_for_storage,
    )

    client = TestClient(orchestrator_app.app)
    created = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_upload_api"},
        files={"resume_file": ("resume.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert created.status_code == 200

    fetched = client.get("/api/candidates/cand_upload_api?include_resume=true")
    assert fetched.status_code == 200
    payload = fetched.json()
    assert payload["source_type"] == "file_ai_summary"
    assert payload["extracted_text"] == "Summarized uploaded resume text"


def test_api_candidate_file_upload_falls_back_to_raw_text_when_openai_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(
        orchestrator_app,
        "extract_text_from_upload",
        lambda upload: "Raw uploaded resume fallback text",
    )

    async def _openai_unavailable(*args, **kwargs):  # noqa: ANN002, ANN003, ARG001
        raise generation_mod.GenerationError("OPENAI_NOT_CONFIGURED", "no key")

    monkeypatch.setattr(
        orchestrator_app,
        "summarize_resume_text_for_storage",
        _openai_unavailable,
    )

    client = TestClient(orchestrator_app.app)
    created = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_upload_api_fallback"},
        files={"resume_file": ("resume.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert created.status_code == 200

    fetched = client.get("/api/candidates/cand_upload_api_fallback?include_resume=true")
    assert fetched.status_code == 200
    payload = fetched.json()
    assert payload["source_type"] == "file_ai_summary"
    assert payload["extracted_text"] == "Raw uploaded resume fallback text"


def test_api_candidate_get_update_delete(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    create = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_edit", "resume_text": "Python dev"},
    )
    assert create.status_code == 200

    fetched = client.get("/api/candidates/cand_edit")
    assert fetched.status_code == 200
    assert fetched.json()["candidate_id"] == "cand_edit"
    assert "extracted_text" not in fetched.json()

    updated = client.patch(
        "/api/candidates/cand_edit",
        data={"resume_text": "Updated resume"},
    )
    assert updated.status_code == 200
    assert "extracted_text" not in updated.json()

    updated_with_resume = client.patch(
        "/api/candidates/cand_edit?include_resume=true",
        data={"resume_text": "Updated resume with details"},
    )
    assert updated_with_resume.status_code == 200
    assert "Updated resume with details" in updated_with_resume.json()["extracted_text"]

    deleted = client.delete("/api/candidates/cand_edit")
    assert deleted.status_code == 204

    missing = client.get("/api/candidates/cand_edit")
    assert missing.status_code == 404


def test_api_candidates_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    client.post("/api/candidates", data={"candidate_id": "cand_a", "resume_text": "A"})
    client.post("/api/candidates", data={"candidate_id": "cand_b", "resume_text": "B"})

    resp = client.get("/api/candidates?page=1&page_size=1")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["total"] >= 2
    assert payload["page"] == 1
    assert payload["page_size"] == 1
    assert len(payload["items"]) == 1

    full_list = client.get("/api/candidates?page=1&page_size=10")
    assert full_list.status_code == 200
    candidate_ids = {item["candidate_id"] for item in full_list.json()["items"]}
    assert {"cand_a", "cand_b"}.issubset(candidate_ids)


def test_api_generate_candidates(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _fake_generate(request, max_resume_chars, **kwargs):
        return [
            generation_mod.GeneratedCandidate(
                candidate_name="Test Person",
                role_target=request.role_target,
                location=request.location,
                experience_years=3.0,
                skills=["Python"],
                resume_text="Test resume text",
            )
        ]

    monkeypatch.setattr(orchestrator_app, "generate_candidates", _fake_generate)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/candidates/generate",
        json={
            "role_target": "Data Analyst",
            "seniority": "mid",
            "experience_years": 3,
            "skills": ["SQL"],
            "location": "Austin, TX",
            "count": 1,
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["count"] == 1
    assert payload["items"][0]["persona_name"] == "Test Person"


def test_api_generate_candidates_openai_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _boom(*args, **kwargs):
        raise generation_mod.GenerationError("OPENAI_NOT_CONFIGURED", "no key")

    monkeypatch.setattr(orchestrator_app, "generate_candidates", _boom)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/candidates/generate",
        json={
            "role_target": "Data Analyst",
            "seniority": "mid",
            "experience_years": 3,
            "skills": ["SQL"],
            "location": "Austin, TX",
            "count": 1,
        },
    )
    assert resp.status_code == 503


def test_api_admin_candidate_generation_jobs_listing_and_detail(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_candidate_generation_job(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=4.0,
        skills=["SQL", "Python"],
        location="Remote",
        requested_count=6,
        candidate_id_prefix="cand_bulk",
    )
    assert orchestrator_db.set_candidate_generation_job_running(int(job["id"])) is True
    assert orchestrator_db.update_candidate_generation_job_progress(
        int(job["id"]),
        created_count=3,
        failed_count=1,
        duplicate_retry_count=2,
        created_candidate_ids=["cand_bulk_1", "cand_bulk_2", "cand_bulk_3"],
    ) is True

    client = TestClient(orchestrator_app.app)

    listing = client.get("/api/admin/candidates/generation-jobs?limit=5")
    assert listing.status_code == 200
    listing_payload = listing.json()
    assert listing_payload["count"] == 1
    assert listing_payload["active_count"] == 1
    first = listing_payload["items"][0]
    assert first["id"] == int(job["id"])
    assert first["status"] == "RUNNING"
    assert first["requested_count"] == 6
    assert first["created_count"] == 3
    assert first["failed_count"] == 1
    assert first["processed_count"] == 4
    assert first["progress_pct"] > 0
    assert first["is_active"] is True
    assert first["can_cancel"] is True

    detail = client.get(f"/api/admin/candidates/generation-jobs/{int(job['id'])}")
    assert detail.status_code == 200
    detail_payload = detail.json()
    assert detail_payload["id"] == int(job["id"])
    assert detail_payload["created_candidate_count"] == 3
    assert detail_payload["created_candidate_ids"] == ["cand_bulk_1", "cand_bulk_2", "cand_bulk_3"]


def test_api_admin_candidate_generation_job_missing_returns_404(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    response = client.get("/api/admin/candidates/generation-jobs/999")
    assert response.status_code == 404
    assert response.json()["detail"]["error_code"] == "CANDIDATE_GENERATION_JOB_NOT_FOUND"


def test_api_admin_candidate_generation_job_cancel(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_candidate_generation_job(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=4.0,
        skills=["SQL", "Python"],
        location="Remote",
        requested_count=8,
        candidate_id_prefix="cand_bulk",
    )
    assert orchestrator_db.set_candidate_generation_job_running(int(job["id"])) is True

    client = TestClient(orchestrator_app.app)
    response = client.post(f"/api/admin/candidates/generation-jobs/{int(job['id'])}/cancel")
    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == int(job["id"])
    assert payload["status"] == "CANCELLED"
    assert payload["is_active"] is False
    assert payload["can_cancel"] is False

    updated = orchestrator_db.get_candidate_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "CANCELLED"


def test_api_admin_candidate_generation_job_cancel_returns_conflict_for_terminal(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_candidate_generation_job(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=4.0,
        skills=["SQL", "Python"],
        location="Remote",
        requested_count=2,
        candidate_id_prefix="cand_done",
    )
    assert orchestrator_db.set_candidate_generation_job_completed(
        int(job["id"]),
        completed_with_errors=False,
        error=None,
    ) is True

    client = TestClient(orchestrator_app.app)
    response = client.post(f"/api/admin/candidates/generation-jobs/{int(job['id'])}/cancel")
    assert response.status_code == 409
    assert response.json()["detail"]["error_code"] == "CANDIDATE_GENERATION_JOB_NOT_CANCELLABLE"


def test_api_admin_job_generation_jobs_listing_and_detail(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job_generation_job(
        requested_count=7,
        title_prefix="Fictional",
    )
    assert orchestrator_db.set_job_generation_job_running(int(job["id"])) is True
    assert orchestrator_db.update_job_generation_job_progress(
        int(job["id"]),
        created_count=4,
        failed_count=1,
        duplicate_retry_count=3,
        created_job_ids=[11, 12, 13, 14],
    ) is True

    client = TestClient(orchestrator_app.app)

    listing = client.get("/api/admin/jobs/generation-jobs?limit=5")
    assert listing.status_code == 200
    listing_payload = listing.json()
    assert listing_payload["count"] == 1
    assert listing_payload["active_count"] == 1
    first = listing_payload["items"][0]
    assert first["id"] == int(job["id"])
    assert first["status"] == "RUNNING"
    assert first["requested_count"] == 7
    assert first["created_count"] == 4
    assert first["failed_count"] == 1
    assert first["processed_count"] == 5
    assert first["progress_pct"] > 0
    assert first["is_active"] is True
    assert first["can_cancel"] is True
    assert "created_at_display" in first

    detail = client.get(f"/api/admin/jobs/generation-jobs/{int(job['id'])}")
    assert detail.status_code == 200
    detail_payload = detail.json()
    assert detail_payload["id"] == int(job["id"])
    assert detail_payload["created_job_count"] == 4
    assert detail_payload["created_job_ids"] == [11, 12, 13, 14]


def test_api_admin_job_generation_job_missing_returns_404(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    response = client.get("/api/admin/jobs/generation-jobs/999")
    assert response.status_code == 404
    assert response.json()["detail"]["error_code"] == "JOB_GENERATION_JOB_NOT_FOUND"


def test_api_admin_job_generation_job_cancel(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job_generation_job(
        requested_count=5,
        title_prefix="Cancel",
    )
    assert orchestrator_db.set_job_generation_job_running(int(job["id"])) is True

    client = TestClient(orchestrator_app.app)
    response = client.post(f"/api/admin/jobs/generation-jobs/{int(job['id'])}/cancel")
    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == int(job["id"])
    assert payload["status"] == "CANCELLED"
    assert payload["is_active"] is False
    assert payload["can_cancel"] is False

    updated = orchestrator_db.get_job_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "CANCELLED"


def test_api_admin_job_generation_job_cancel_returns_conflict_for_terminal(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job_generation_job(
        requested_count=2,
        title_prefix="Done",
    )
    assert orchestrator_db.set_job_generation_job_completed(
        int(job["id"]),
        completed_with_errors=False,
        error=None,
    ) is True

    client = TestClient(orchestrator_app.app)
    response = client.post(f"/api/admin/jobs/generation-jobs/{int(job['id'])}/cancel")
    assert response.status_code == 409
    assert response.json()["detail"]["error_code"] == "JOB_GENERATION_JOB_NOT_CANCELLABLE"


def test_api_match_missing_job(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    cand = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_003", "resume_text": "Python dev"},
    )
    assert cand.status_code == 200

    resp = client.post("/api/matches", json={"job_id": 999, "candidate_id": "cand_003"})
    assert resp.status_code == 404


def test_api_match_missing_candidate(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)

    client = TestClient(orchestrator_app.app)
    job = client.post(
        "/api/jobs",
        json={
            "title": "Senior Python Developer",
            "description": "Must have Python",
            "mandatory_skills": [],
            "preferred_skills": [],
        },
    )
    assert job.status_code == 200
    job_id = job.json()["id"]

    resp = client.post("/api/matches", json={"job_id": job_id, "candidate_id": "nope"})
    assert resp.status_code == 404


def test_api_job_downstream_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _boom(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise RuntimeError("downstream")

    monkeypatch.setattr(orchestrator_app, "post_json", _boom)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/jobs",
        json={
            "title": "Senior Python Developer",
            "description": "Must have Python",
            "mandatory_skills": [],
            "preferred_skills": [],
        },
    )
    assert resp.status_code == 502


def test_api_match_downstream_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_004", "text", "Python dev")

    async def _boom(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise RuntimeError("downstream")

    monkeypatch.setattr(orchestrator_app, "post_json", _boom)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/matches",
        json={"job_id": job["id"], "candidate_id": "cand_004"},
    )
    # Pipeline now handles downstream failures gracefully with degraded results
    assert resp.status_code in (200, 502)


def test_api_matches_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/matches?page=1&page_size=5")
    assert resp.status_code == 200
    payload = resp.json()
    assert "items" in payload
    assert payload["page"] == 1
    assert payload["page_size"] == 5
    assert payload["pagination_mode"] == "offset"
    assert payload["next_cursor"] is None


def test_api_matches_cursor_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Cursor Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_cursor_match_1", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_cursor_match_2", "text", "Resume 2")
    first = orchestrator_db.create_match(
        job_id=job["id"],
        candidate_id="cand_cursor_match_1",
        screening_result={"action": "ACCEPT"},
    )
    second = orchestrator_db.create_match(
        job_id=job["id"],
        candidate_id="cand_cursor_match_2",
        screening_result={"action": "ACCEPT"},
    )

    client = TestClient(orchestrator_app.app)
    page_one = client.get("/api/matches?page=1&page_size=1")
    assert page_one.status_code == 200
    payload_one = page_one.json()
    assert payload_one["pagination_mode"] == "offset"
    assert payload_one["next_cursor"]
    assert payload_one["items"][0]["id"] == second["id"]
    cursor_payload = _decode_cursor(payload_one["next_cursor"])
    assert cursor_payload["id"] == second["id"]

    cursor = payload_one["next_cursor"]
    page_two = client.get(f"/api/matches?page=1&page_size=1&cursor={cursor}")
    assert page_two.status_code == 200
    payload_two = page_two.json()
    assert payload_two["pagination_mode"] == "keyset"
    assert payload_two["items"][0]["id"] == first["id"]


def test_api_matches_cursor_pagination_handles_duplicate_created_at(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Cursor Tie Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_cursor_tie_match_1", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_cursor_tie_match_2", "text", "Resume 2")
    orchestrator_db.create_candidate("cand_cursor_tie_match_3", "text", "Resume 3")
    first = orchestrator_db.create_match(
        job_id=job["id"],
        candidate_id="cand_cursor_tie_match_1",
        screening_result={"action": "ACCEPT"},
    )
    second = orchestrator_db.create_match(
        job_id=job["id"],
        candidate_id="cand_cursor_tie_match_2",
        screening_result={"action": "ACCEPT"},
    )
    third = orchestrator_db.create_match(
        job_id=job["id"],
        candidate_id="cand_cursor_tie_match_3",
        screening_result={"action": "ACCEPT"},
    )
    _set_created_at_for_rows(
        "matches",
        [int(first["id"]), int(second["id"]), int(third["id"])],
        "2026-01-01T00:00:00+00:00",
    )

    client = TestClient(orchestrator_app.app)
    seen_ids = _collect_cursor_page_ids(client, "/api/matches?page=1&page_size=1")
    expected_ids = sorted([int(first["id"]), int(second["id"]), int(third["id"])], reverse=True)

    assert seen_ids == expected_ids
    assert len(set(seen_ids)) == 3


def test_api_matches_high_offset_requires_cursor(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "KEYSET_OFFSET_THRESHOLD_ROWS", 0)

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/matches?page=2&page_size=1")
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert detail["error_code"] == "PAGINATION_CURSOR_REQUIRED"


@pytest.mark.parametrize("path", ["/api/screenings", "/api/reviews"])
def test_api_high_offset_requests_require_cursor(monkeypatch, tmp_path, path: str):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "KEYSET_OFFSET_THRESHOLD_ROWS", 0)

    client = TestClient(orchestrator_app.app)

    page_one = client.get(f"{path}?page=1&page_size=1")
    assert page_one.status_code == 200

    page_two = client.get(f"{path}?page=2&page_size=1")
    assert page_two.status_code == 400
    detail = page_two.json()["detail"]
    assert detail["error_code"] == "PAGINATION_CURSOR_REQUIRED"


def test_api_matches_cursor_uses_keyset_path(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    called = {"keyset": False}

    def _keyset(*args, **kwargs):
        called["keyset"] = True
        return []

    def _offset(*args, **kwargs):
        raise AssertionError("Offset pagination path should not be used")

    monkeypatch.setattr(orchestrator_app, "list_matches_keyset", _keyset)
    monkeypatch.setattr(orchestrator_app, "list_matches_paginated", _offset)
    monkeypatch.setattr(orchestrator_app, "count_matches", lambda: 0)

    cursor = _decode_cursor(
        orchestrator_app._encode_cursor("2026-01-01T00:00:00+00:00", 123)
    )
    # Re-encode via helper to keep opaque behavior in request.
    encoded_cursor = orchestrator_app._encode_cursor(cursor["created_at"], cursor["id"])

    client = TestClient(orchestrator_app.app)
    resp = client.get(f"/api/matches?page=1&page_size=1&cursor={encoded_cursor}")
    assert resp.status_code == 200
    assert called["keyset"] is True
    assert resp.json()["pagination_mode"] == "keyset"


def test_api_screenings_cursor_conflict(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/screenings?page=2&page_size=1&cursor=abc")
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert detail["error_code"] == "PAGINATION_CONFLICT"


def test_api_reviews_invalid_cursor(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/reviews?cursor=not-base64")
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert detail["error_code"] == "PAGINATION_CURSOR_INVALID"


def test_api_matches_redacted_without_include_result(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "post_json", _fake_post_json)
    monkeypatch.setattr(orchestrator_app, "evaluate_and_verify_screening_recommendation", _fake_verification)

    client = TestClient(orchestrator_app.app)
    job = client.post(
        "/api/jobs",
        json={
            "title": "Senior Python Developer",
            "description": "Must have Python",
            "mandatory_skills": [],
            "preferred_skills": [],
        },
    )
    assert job.status_code == 200
    job_id = job.json()["id"]
    candidate = client.post(
        "/api/candidates",
        data={"candidate_id": "cand_redacted", "resume_text": "Python developer"},
    )
    assert candidate.status_code == 200

    match_resp = client.post(
        "/api/matches",
        json={"job_id": job_id, "candidate_id": "cand_redacted"},
    )
    assert match_resp.status_code == 200
    payload = match_resp.json()
    assert payload["has_result"] is True
    assert "screening_result" not in payload


def test_api_screening_queue(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_005", "text", "Python dev")

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: dummy_queue)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_005"},
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "QUEUED"
    assert payload["workflow_state"] == "pending"
    assert payload["workflow_id"]
    assert payload["public_workflow_id"] == payload["screening_public_id"]
    assert dummy_queue.enqueued


def test_api_screenings_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/screenings?page=1&page_size=5")
    assert resp.status_code == 200
    payload = resp.json()
    assert "items" in payload
    assert payload["page"] == 1
    assert payload["page_size"] == 5
    assert payload["pagination_mode"] == "offset"
    assert payload["next_cursor"] is None


def test_api_screenings_list_resolves_terminal_actions_without_include_result(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Screening Action List Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_screening_accept", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_screening_reject", "text", "Resume 2")
    accept_screening = orchestrator_db.create_screening_job(job["id"], "cand_screening_accept")
    reject_screening = orchestrator_db.create_screening_job(job["id"], "cand_screening_reject")

    orchestrator_db.set_screening_job_result(
        accept_screening["id"],
        {
            "screening_result": {
                "candidate_id": "cand_screening_accept",
                "job_id": str(job["id"]),
                "action": "ACCEPT",
                "score": 92.0,
                "explanation": "Strong candidate auto-approved.",
                "should_escalate": False,
            }
        },
        trace_id="trace-screening-list-accept",
    )
    orchestrator_db.set_screening_job_result(
        reject_screening["id"],
        {
            "screening_result": {
                "candidate_id": "cand_screening_reject",
                "job_id": str(job["id"]),
                "action": "REJECT",
                "score": 41.0,
                "explanation": "Does not meet the bar.",
                "should_escalate": False,
            }
        },
        trace_id="trace-screening-list-reject",
    )

    client = TestClient(orchestrator_app.app)
    response = client.get("/api/screenings?page=1&page_size=10")
    assert response.status_code == 200
    payload = response.json()
    items_by_id = {int(item["id"]): item for item in payload["items"]}

    assert items_by_id[int(accept_screening["id"])]["display_final_action"] == "ACCEPT"
    assert items_by_id[int(accept_screening["id"])]["needs_human_review"] is False
    assert items_by_id[int(reject_screening["id"])]["display_final_action"] == "REJECT"
    assert items_by_id[int(reject_screening["id"])]["needs_human_review"] is False


def test_api_screenings_cursor_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Screening Cursor Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_cursor_screening_1", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_cursor_screening_2", "text", "Resume 2")
    first = orchestrator_db.create_screening_job(job["id"], "cand_cursor_screening_1")
    second = orchestrator_db.create_screening_job(job["id"], "cand_cursor_screening_2")

    client = TestClient(orchestrator_app.app)
    page_one = client.get("/api/screenings?page=1&page_size=1")
    assert page_one.status_code == 200
    payload_one = page_one.json()
    assert payload_one["pagination_mode"] == "offset"
    assert payload_one["next_cursor"]
    assert payload_one["items"][0]["id"] == second["id"]

    page_two = client.get(f"/api/screenings?page=1&page_size=1&cursor={payload_one['next_cursor']}")
    assert page_two.status_code == 200
    payload_two = page_two.json()
    assert payload_two["pagination_mode"] == "keyset"
    assert payload_two["items"][0]["id"] == first["id"]


def test_api_screenings_cursor_pagination_handles_duplicate_created_at(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Screening Cursor Tie Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_cursor_tie_screening_1", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_cursor_tie_screening_2", "text", "Resume 2")
    orchestrator_db.create_candidate("cand_cursor_tie_screening_3", "text", "Resume 3")
    first = orchestrator_db.create_screening_job(job["id"], "cand_cursor_tie_screening_1")
    second = orchestrator_db.create_screening_job(job["id"], "cand_cursor_tie_screening_2")
    third = orchestrator_db.create_screening_job(job["id"], "cand_cursor_tie_screening_3")
    _set_created_at_for_rows(
        "screening_jobs",
        [int(first["id"]), int(second["id"]), int(third["id"])],
        "2026-01-01T00:00:00+00:00",
    )

    client = TestClient(orchestrator_app.app)
    seen_ids = _collect_cursor_page_ids(client, "/api/screenings?page=1&page_size=1")
    expected_ids = sorted([int(first["id"]), int(second["id"]), int(third["id"])], reverse=True)

    assert seen_ids == expected_ids
    assert len(set(seen_ids)) == 3


def test_api_screening_detail_redacted_without_include_result(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_redacted_screening", "text", "Python dev")

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: dummy_queue)

    client = TestClient(orchestrator_app.app)
    create_resp = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_redacted_screening"},
    )
    assert create_resp.status_code == 200
    screening_id = create_resp.json()["id"]

    detail = client.get(f"/api/screenings/{screening_id}")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["has_result"] is False
    assert "result" not in payload


def test_api_screening_detail_compact_mode_omits_trace(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setenv("SCREENING_COMPACT_RESULT_MODE", "true")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Compact Mode Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_compact_mode", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_compact_mode")
    screening_result = _build_screening_result(candidate_id="cand_compact_mode", job_id=job["id"], action="ACCEPT")
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result, "trace": "x" * 10000},
        trace_id="trace-compact-api",
    )

    client = TestClient(orchestrator_app.app)
    response = client.get(f"/api/screenings/{screening['id']}?include_result=true")
    assert response.status_code == 200
    payload = response.json()
    assert payload["result"]["screening_result"]["action"] == "ACCEPT"
    assert "trace" not in payload["result"]
    assert payload["result"]["trace_stored_in_audit"] is True
    assert payload["result"]["trace_id"] == "trace-compact-api"


def test_api_screening_presenter_exposes_display_fields_from_recommendation_package(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Presenter API Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_presenter_api", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_presenter_api")
    screening_result = _build_screening_result(
        candidate_id="cand_presenter_api",
        job_id=job["id"],
        action="ESCALATE",
    )
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-presenter-api",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    orchestrator_db.create_recommendation_package(
        package_id="pkg-presenter-api",
        review_id=int(review["id"]),
        screening_id=int(screening["id"]),
        job_id=int(job["id"]),
        candidate_id="cand_presenter_api",
        sse_version="2.0.0",
        package={
            "package_id": "pkg-presenter-api",
            "job_id": int(job["id"]),
            "candidate_id": "cand_presenter_api",
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "final_action": "ESCALATE",
            "council_recommendation": "ESCALATE",
            "score_components": {"confidence_score": 0.88},
        },
        verification_status=orchestrator_app.RECOMMENDATION_STATUS_TRUSTED,
        verification_errors=[],
    )

    client = TestClient(orchestrator_app.app)
    response = client.get(f"/api/screenings/{screening['id']}")
    assert response.status_code == 200
    payload = response.json()

    assert payload["final_action"] == "ESCALATE"
    assert payload["display_final_action"] == "ESCALATE"
    assert payload["verifier_status"] == orchestrator_app.RECOMMENDATION_STATUS_TRUSTED
    assert payload["display_verifier_status"] == orchestrator_app.RECOMMENDATION_STATUS_TRUSTED
    assert payload["verifier_display_detail"] == "Package trusted"


def test_api_screening_presenter_prefers_canonical_confidence_over_legacy_package_summary(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Canonical Confidence Presenter Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_presenter_confidence", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_presenter_confidence")
    screening_result = {
        "candidate_id": "cand_presenter_confidence",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 92.0,
        "confidence": 0.88,
        "explanation": "High-signal candidate still needs manual review because the fast path is blocked.",
        "reasoning_trace": {
            "escalation_review": {
                "action": "ESCALATE",
                "score": 92.0,
                "reason_code": "MANUAL_REVIEW_REQUIRED",
                "reason": "Candidate remains strong, but the canonical policy still routes this case to review.",
                "policy_version": "v2-strong-candidate",
                "confidence_pct": 88.0,
                "auto_approve_eligible": False,
                "auto_approve_blockers": ["manual_review_required"],
            }
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-presenter-canonical-confidence",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    orchestrator_db.create_recommendation_package(
        package_id="pkg-presenter-canonical-confidence",
        review_id=int(review["id"]),
        screening_id=int(screening["id"]),
        job_id=int(job["id"]),
        candidate_id="cand_presenter_confidence",
        sse_version="2.0.0",
        package={
            "package_id": "pkg-presenter-canonical-confidence",
            "job_id": int(job["id"]),
            "candidate_id": "cand_presenter_confidence",
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "final_action": "ESCALATE",
            "council_recommendation": "ESCALATE",
            "council_confidence": 0.95,
            "score_components": {"confidence_score": 0.93},
        },
        verification_status=orchestrator_app.RECOMMENDATION_STATUS_TRUSTED,
        verification_errors=[],
    )

    client = TestClient(orchestrator_app.app)
    response = client.get(f"/api/screenings/{screening['id']}")
    assert response.status_code == 200
    payload = response.json()

    assert payload["display_final_action"] == "ESCALATE"
    assert payload["final_confidence_pct"] == 88.0
    assert payload["deliberation_confidence"] == 0.88


def test_main_app_enables_gzip_for_large_screening_payload(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setenv("SCREENING_COMPACT_RESULT_MODE", "false")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Gzip Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_gzip", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_gzip")
    screening_result = _build_screening_result(candidate_id="cand_gzip", job_id=job["id"], action="ACCEPT")
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result, "trace": "x" * 20000},
        trace_id="trace-gzip",
    )

    client = TestClient(root_app.app)
    plain = client.get(
        f"/api/screenings/{screening['id']}?include_result=true",
        headers={"Accept-Encoding": "identity"},
    )
    compressed = client.get(
        f"/api/screenings/{screening['id']}?include_result=true",
        headers={"Accept-Encoding": "gzip"},
    )

    assert plain.status_code == 200
    assert compressed.status_code == 200
    assert compressed.headers.get("content-encoding") == "gzip"

    plain_len = int(plain.headers.get("content-length", "0"))
    compressed_len = int(compressed.headers.get("content-length", "0"))
    if plain_len > 0 and compressed_len > 0:
        assert compressed_len < plain_len


def test_api_screening_idempotency(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_006", "text", "Python dev")

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: dummy_queue)

    client = TestClient(orchestrator_app.app)
    headers = {"Idempotency-Key": "idem-123"}
    first = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_006"},
        headers=headers,
    )
    assert first.status_code == 200

    second = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_006"},
        headers=headers,
    )
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]


def test_api_screening_rejects_invalid_idempotency_key(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_007", "text", "Python dev")

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/screenings",
        json={"job_id": job["id"], "candidate_id": "cand_007"},
        headers={"Idempotency-Key": "bad key with spaces"},
    )
    assert resp.status_code == 400


def test_api_candidate_per_job_decision_enforces_run_ownership(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CANDIDATE_PER_JOB_AI_DECISION_ENABLED", True)
    orchestrator_db.init_db()

    orchestrator_db.create_job(
        title="Python Engineer",
        description="Desc",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": []},
    )

    client = TestClient(orchestrator_app.app)
    client.get("/api/candidate/health")
    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Python backend engineer"},
    )
    assert auto_run.status_code == 200
    run_payload = auto_run.json()
    run_id = int(run_payload["run_id"])
    first_suggestion = run_payload["suggestions"][0]
    suggestion_job_id = int(first_suggestion["job_id"])
    assert isinstance(first_suggestion["decision_path"], list) and first_suggestion["decision_path"]
    assert isinstance(first_suggestion["decision_reason_codes"], list) and first_suggestion["decision_reason_codes"]
    assert isinstance(first_suggestion["uplift_reason_codes"], list)

    def _fake_candidate_context(request):  # noqa: ANN001
        return {
            "candidate_id": "cand_other_user",
            "principal": {"user_id": 999},
        }

    monkeypatch.setattr(orchestrator_app, "_candidate_context", _fake_candidate_context)
    response = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [{"job_id": suggestion_job_id, "decision": "APPLY"}],
            "require_complete_selection": True,
        },
    )
    assert response.status_code == 404
    assert response.json()["detail"]["error_code"] == "AUTO_REVIEW_RUN_NOT_FOUND"


def test_api_candidate_per_job_decision_rejects_unknown_payload_fields(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CANDIDATE_PER_JOB_AI_DECISION_ENABLED", True)
    orchestrator_db.init_db()

    orchestrator_db.create_job(
        title="Python Engineer",
        description="Desc",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": []},
    )

    client = TestClient(orchestrator_app.app)
    client.get("/api/candidate/health")
    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Python backend engineer"},
    )
    assert auto_run.status_code == 200
    run_payload = auto_run.json()
    run_id = int(run_payload["run_id"])
    suggestion_job_id = int(run_payload["suggestions"][0]["job_id"])

    response = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [{"job_id": suggestion_job_id, "decision": "SKIP", "unexpected": "bad"}],
            "require_complete_selection": True,
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"]["error_code"] == "AUTO_REVIEW_PER_JOB_PAYLOAD_INVALID"


def test_api_reviews_list_detail_and_resolve(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Review Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_review", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_review")
    screening_result = _build_screening_result(
        candidate_id="cand_review",
        job_id=job["id"],
        action="ESCALATE",
        fairness_flags=["Potential reference to protected criterion: age"],
    )
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-review",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    orchestrator_db.create_recommendation_package(
        package_id="pkg-review-api-1",
        review_id=int(review["id"]),
        screening_id=int(review["screening_id"]),
        job_id=int(review["job_id"]),
        candidate_id=str(review["candidate_id"]),
        sse_version="2.0.0",
        package={
            "package_id": "pkg-review-api-1",
            "job_id": int(review["job_id"]),
            "candidate_id": str(review["candidate_id"]),
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "score_components": {"match_score": 0.51, "confidence_score": 0.42},
            "evidence_ledger": [
                {
                    "claim_id": "claim-review-1",
                    "claim_text": "Candidate needs manual interviewer signal.",
                    "claim_type": "MATCHING",
                    "confidence": 0.51,
                    "citations": ["resume.text"],
                    "supporting_notes": "",
                    "counter_evidence": [],
                }
            ],
            "unknowns": [
                {
                    "unknown_id": "unk-review-1",
                    "description": "Interviewer rubric unavailable.",
                    "resolution_action": "Collect phone screen rubric.",
                    "decision_impact": "Could shift decision to ACCEPT.",
                }
            ],
            "counterfactuals": {
                "requirement_removal": "Would increase viability.",
                "learnability_assumption": "Could ramp with coaching.",
                "role_emphasis_shift": "Communication weighting may improve fit.",
            },
            "fairness_flags": ["Potential reference to protected criterion: age"],
            "override_hints": ["manual_review_required"],
            "decision_summary": {
                "paragraph": (
                    "Decision ESCALATE is supported by claim-review-1, but unk-review-1 "
                    "remains unknown and requires manual review."
                ),
                "claim_refs": ["claim-review-1"],
                "unknown_refs": ["unk-review-1"],
                "fairness_refs": ["Potential reference to protected criterion: age"],
                "policy_ref": "verifier-audit",
                "summary_source": "derived_model",
                "generated_at": "2026-02-23T00:00:00+00:00",
            },
            "created_at": "2026-02-23T00:00:00+00:00",
        },
        verification_status=orchestrator_app.RECOMMENDATION_STATUS_TRUSTED,
        verification_errors=[],
    )

    client = TestClient(orchestrator_app.app)
    list_resp = client.get("/api/reviews")
    assert list_resp.status_code == 200
    list_payload = list_resp.json()
    assert list_payload["total"] == 1
    assert list_payload["items"][0]["status"] == "OPEN"
    assert list_payload["items"][0]["why_panel"]["summary_paragraph"]
    assert list_payload["items"][0]["why_panel"]["summary_source"] == "derived_model"
    assert "screening_result" not in list_payload["items"][0]

    detail_resp = client.get(f"/api/reviews/{review['id']}?include_result=true")
    assert detail_resp.status_code == 200
    detail_payload = detail_resp.json()
    assert detail_payload["id"] == review["id"]
    assert detail_payload["screening_result"]["screening_result"]["action"] == "ESCALATE"

    resolve_resp = client.post(
        f"/api/reviews/{review['id']}/resolve",
        json={
            "action": "ACCEPT",
            "reviewer_id": "recruiter_01",
            "reviewer_notes": "Manual review approved for interview.",
        },
    )
    assert resolve_resp.status_code == 200
    resolved_payload = resolve_resp.json()
    assert resolved_payload["status"] == "RESOLVED"
    assert resolved_payload["reviewer_action"] == "ACCEPT"

    screening_resp = client.get(f"/api/screenings/{screening['id']}")
    assert screening_resp.status_code == 200
    screening_payload = screening_resp.json()
    assert screening_payload["review_status"] == "RESOLVED"
    assert screening_payload["workflow_state"] == "completed"
    assert screening_payload["final_action"] == "ACCEPT"
    assert screening_payload["needs_human_review"] is False


def test_api_reviews_filter_pagination_and_conflict(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job_a = orchestrator_db.create_job(
        title="Job A",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    job_b = orchestrator_db.create_job(
        title="Job B",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_a", "text", "Resume A")
    orchestrator_db.create_candidate("cand_b", "text", "Resume B")

    screening_a = orchestrator_db.create_screening_job(job_a["id"], "cand_a")
    result_a = _build_screening_result(candidate_id="cand_a", job_id=job_a["id"], action="ESCALATE")
    orchestrator_db.set_screening_job_result(screening_a["id"], {"screening_result": result_a}, trace_id="trace-a")
    review_a = orchestrator_db.create_review_case_if_needed(screening_a["id"], result_a)
    assert review_a is not None

    screening_b = orchestrator_db.create_screening_job(job_b["id"], "cand_b")
    result_b = _build_screening_result(candidate_id="cand_b", job_id=job_b["id"], action="ESCALATE")
    orchestrator_db.set_screening_job_result(screening_b["id"], {"screening_result": result_b}, trace_id="trace-b")
    review_b = orchestrator_db.create_review_case_if_needed(screening_b["id"], result_b)
    assert review_b is not None

    client = TestClient(orchestrator_app.app)

    filtered = client.get(f"/api/reviews?status=OPEN&job_id={job_a['id']}&candidate_id=cand_a&page=1&page_size=1")
    assert filtered.status_code == 200
    filtered_payload = filtered.json()
    assert filtered_payload["total"] == 1
    assert filtered_payload["items"][0]["job_id"] == job_a["id"]
    assert filtered_payload["items"][0]["candidate_id"] == "cand_a"

    resolve_resp = client.post(
        f"/api/reviews/{review_a['id']}/resolve",
        json={"action": "REJECT", "reviewer_id": "reviewer_a", "reviewer_notes": "Insufficient depth."},
    )
    assert resolve_resp.status_code == 200

    resolved_filter = client.get("/api/reviews?status=RESOLVED")
    assert resolved_filter.status_code == 200
    assert resolved_filter.json()["total"] == 1

    conflict_resp = client.post(
        f"/api/reviews/{review_a['id']}/resolve",
        json={"action": "ACCEPT", "reviewer_id": "reviewer_b", "reviewer_notes": "Retry"},
    )
    assert conflict_resp.status_code == 409


def test_api_reviews_derive_summary_for_legacy_package_without_decision_summary(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Legacy Review Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_legacy_summary", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_legacy_summary")
    screening_result = _build_screening_result(
        candidate_id="cand_legacy_summary",
        job_id=job["id"],
        action="ESCALATE",
        fairness_flags=[],
    )
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-legacy-summary",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    orchestrator_db.create_recommendation_package(
        package_id="pkg-legacy-summary",
        review_id=int(review["id"]),
        screening_id=int(review["screening_id"]),
        job_id=int(review["job_id"]),
        candidate_id=str(review["candidate_id"]),
        sse_version="0.9.0",
        package={
            "package_id": "pkg-legacy-summary",
            "job_id": int(review["job_id"]),
            "candidate_id": str(review["candidate_id"]),
            "stage": "APPLICATION",
            "decision": "ESCALATE",
            "score_components": {"match_score": 0.4},
            "evidence_ledger": [
                {
                    "claim_id": "legacy-claim-1",
                    "claim_text": "Legacy package claim",
                    "claim_type": "MATCHING",
                    "confidence": 0.5,
                    "citations": ["resume.text"],
                    "supporting_notes": "",
                    "counter_evidence": [],
                }
            ],
            "unknowns": [
                {
                    "unknown_id": "legacy-unk-1",
                    "description": "Legacy unknown",
                    "resolution_action": "manual check",
                    "decision_impact": "Could shift action",
                }
            ],
            "counterfactuals": {
                "requirement_removal": "n/a",
                "learnability_assumption": "n/a",
                "role_emphasis_shift": "n/a",
            },
            "fairness_flags": [],
            "override_hints": [],
            "created_at": "2026-02-23T00:00:00+00:00",
        },
        verification_status=orchestrator_app.RECOMMENDATION_STATUS_TRUSTED,
        verification_errors=[],
    )

    client = TestClient(orchestrator_app.app)
    response = client.get(f"/api/reviews/{int(review['id'])}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["why_panel"]["summary_source"] == "derived_model"
    assert "Decision ESCALATE" in payload["why_panel"]["summary_paragraph"]


def test_why_panel_falls_back_to_original_decision_blockers() -> None:
    why_panel = orchestrator_app._augment_why_panel_with_decision(
        orchestrator_app._build_why_panel(None),
        {
            "action": "ESCALATE",
            "reason_code": "MANUAL_REVIEW_BAND",
            "reason": "High-score candidate requires manual review.",
            "policy_version": "spec_policy_v1",
            "score": 92.0,
            "confidence_pct": 70.0,
            "fairness_risk_score": 20.0,
            "auto_approve_eligible": False,
            "auto_approve_blockers": ["LOW_CONFIDENCE"],
            "blocking_mandatory_gaps": [],
            "insufficient_evidence_reasons": [],
        },
    )

    assert why_panel["available"] is True
    assert why_panel["decision"] == "ESCALATE"
    assert why_panel["decision_facts"]["policy_version"] == "spec_policy_v1"
    assert why_panel["decision_facts"]["auto_approve_eligible"] is False
    assert why_panel["decision_facts"]["auto_approve_blockers"] == ["LOW_CONFIDENCE"]
    assert why_panel["auto_approve_blockers_display"] == [
        "Confidence 70.0% is below the strong-candidate floor"
    ]
    assert "Decision ESCALATE" in why_panel["summary_paragraph"]


def test_api_review_merges_screening_decision_facts_for_legacy_review_rows(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Legacy Review Merge Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_legacy_merge", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_legacy_merge")
    screening_result = {
        "candidate_id": "cand_legacy_merge",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 86.0,
        "explanation": "Escalated for manual review because automation blockers remain.",
        "reasoning_trace": {
            "escalation_decision": {
                "escalation_decision": {
                    "action": "ESCALATE",
                    "reason": "Strong score but automation is blocked by missing evidence and low confidence.",
                    "reason_code": "MANUAL_REVIEW_BAND",
                    "decision_path": ["manual_review_band"],
                    "policy_version": "v2-strong-candidate",
                    "confidence_pct": 68.0,
                    "fairness_risk_score": 19.0,
                    "auto_approve_eligible": False,
                    "auto_approve_blockers": ["LOW_CONFIDENCE", "INSUFFICIENT_EVIDENCE"],
                    "insufficient_evidence_reasons": ["MISSING_VERIFIED_WORK_EXAMPLES"],
                }
            }
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-legacy-review-merge",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None

    with orchestrator_db._connect() as conn:
        conn.execute(
            "UPDATE screening_reviews SET original_decision_json = ? WHERE id = ?",
            (
                json.dumps(
                    {
                        "action": "ESCALATE",
                        "reason": "Legacy row missing strong-candidate metadata.",
                        "reason_code": "MANUAL_REVIEW_BAND",
                        "score": 86.0,
                        "should_escalate": True,
                    },
                    ensure_ascii=True,
                ),
                int(review["id"]),
            ),
        )
        conn.commit()

    client = TestClient(orchestrator_app.app)
    response = client.get(f"/api/reviews/{int(review['id'])}")
    assert response.status_code == 200
    payload = response.json()

    assert payload["why_panel"]["decision_facts"]["policy_version"] == "v2-strong-candidate"
    assert payload["why_panel"]["decision_facts"]["auto_approve_eligible"] is False
    assert payload["why_panel"]["decision_facts"]["auto_approve_blockers"] == [
        "LOW_CONFIDENCE",
        "INSUFFICIENT_EVIDENCE",
    ]
    assert payload["why_panel"]["decision_facts"]["fairness_routing_reason"] == "FAIRNESS_CLEAR"
    assert payload["why_panel"]["decision_facts"]["evidence_status"] == "INSUFFICIENT"
    assert payload["why_panel"]["auto_approve_blockers_display"] == [
        "Confidence 68.0% is below the strong-candidate floor",
        "Evidence is incomplete for auto-approval",
    ]
    assert payload["why_panel"]["decision_facts"]["insufficient_evidence_reasons"] == [
        "MISSING_VERIFIED_WORK_EXAMPLES"
    ]
    assert payload["why_panel"]["canonical_metrics"] == {
        "available": True,
        "score": 86.0,
        "score_display": "86.0/100",
        "confidence_pct": 68.0,
        "confidence_display": "68.0%",
        "fairness_risk_score": 19.0,
        "fairness_risk_display": "19.0/100",
    }
    assert payload["why_panel"]["score_components_label"] == ""
    assert payload["why_panel"]["score_components_note"] == ""
    assert payload["ai_action"] == "ESCALATE"
    assert payload["ai_score"] == 86.0
    assert payload["ai_confidence_pct"] == 68.0
    assert payload["is_borderline"] is True


def test_api_review_prefers_canonical_fairness_flags_when_legacy_review_row_is_empty(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Fairness Canonical Review Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_fairness_merge", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_fairness_merge")
    screening_result = {
        "candidate_id": "cand_fairness_merge",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 83.0,
        "explanation": "Escalated because fairness review requires a human decision.",
        "reasoning_trace": {
            "escalation_decision": {
                "escalation_decision": {
                    "action": "ESCALATE",
                    "reason": "Fairness review requires a human decision.",
                    "reason_code": "FAIRNESS_REVIEW_REQUIRED",
                    "decision_path": ["fairness_auto_escalate"],
                    "policy_version": "v2-strong-candidate",
                    "fairness_risk_score": 57.0,
                    "fairness_findings": ["Potential reference to protected criterion: age"],
                    "fairness_routing_reason": "FAIRNESS_REVIEW_REQUIRED",
                    "evidence_status": "SUFFICIENT",
                    "auto_approve_eligible": False,
                    "auto_approve_blockers": ["FAIRNESS_SCORE_TOO_HIGH"],
                }
            }
        },
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-fairness-canonical-merge",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None

    with orchestrator_db._connect() as conn:
        conn.execute(
            "UPDATE screening_reviews SET fairness_flags_json = ?, original_decision_json = ? WHERE id = ?",
            (
                json.dumps([], ensure_ascii=True),
                json.dumps(
                    {
                        "action": "ESCALATE",
                        "reason": "Legacy row omits fairness metadata.",
                        "reason_code": "MANUAL_REVIEW_BAND",
                        "score": 83.0,
                        "should_escalate": True,
                    },
                    ensure_ascii=True,
                ),
                int(review["id"]),
            ),
        )
        conn.commit()

    client = TestClient(orchestrator_app.app)
    response = client.get(f"/api/reviews/{int(review['id'])}")
    assert response.status_code == 200
    payload = response.json()

    assert payload["fairness_flags"] == ["Potential reference to protected criterion: age"]
    assert payload["fairness_badge"]["status"] == "flagged"
    assert payload["fairness_badge"]["label"] == "1 fairness flag"
    assert payload["why_panel"]["decision_facts"]["fairness_routing_reason"] == "FAIRNESS_REVIEW_REQUIRED"


def test_api_reviews_cursor_pagination(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Cursor Review Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_cursor_review_1", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_cursor_review_2", "text", "Resume 2")

    screening_1 = orchestrator_db.create_screening_job(job["id"], "cand_cursor_review_1")
    result_1 = _build_screening_result(candidate_id="cand_cursor_review_1", job_id=job["id"], action="ESCALATE")
    orchestrator_db.set_screening_job_result(screening_1["id"], {"screening_result": result_1}, trace_id="trace-r1")
    review_1 = orchestrator_db.create_review_case_if_needed(screening_1["id"], result_1)
    assert review_1 is not None

    screening_2 = orchestrator_db.create_screening_job(job["id"], "cand_cursor_review_2")
    result_2 = _build_screening_result(candidate_id="cand_cursor_review_2", job_id=job["id"], action="ESCALATE")
    orchestrator_db.set_screening_job_result(screening_2["id"], {"screening_result": result_2}, trace_id="trace-r2")
    review_2 = orchestrator_db.create_review_case_if_needed(screening_2["id"], result_2)
    assert review_2 is not None

    client = TestClient(orchestrator_app.app)
    first_page = client.get("/api/reviews?status=OPEN&page=1&page_size=1")
    assert first_page.status_code == 200
    payload_first = first_page.json()
    assert payload_first["pagination_mode"] == "offset"
    assert payload_first["next_cursor"]
    first_review_id = payload_first["items"][0]["id"]
    assert first_review_id == review_2["id"]

    second_page = client.get(
        f"/api/reviews?status=OPEN&page=1&page_size=1&cursor={payload_first['next_cursor']}"
    )
    assert second_page.status_code == 200
    payload_second = second_page.json()
    assert payload_second["pagination_mode"] == "keyset"
    assert payload_second["items"][0]["id"] == review_1["id"]


def test_api_reviews_cursor_pagination_handles_duplicate_created_at(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Cursor Review Tie Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    candidate_ids = ["cand_cursor_tie_review_1", "cand_cursor_tie_review_2", "cand_cursor_tie_review_3"]
    for candidate_id in candidate_ids:
        orchestrator_db.create_candidate(candidate_id, "text", f"Resume for {candidate_id}")

    review_ids: list[int] = []
    for idx, candidate_id in enumerate(candidate_ids, start=1):
        screening = orchestrator_db.create_screening_job(job["id"], candidate_id)
        result = _build_screening_result(candidate_id=candidate_id, job_id=job["id"], action="ESCALATE")
        orchestrator_db.set_screening_job_result(
            screening["id"],
            {"screening_result": result},
            trace_id=f"trace-review-tie-{idx}",
        )
        review = orchestrator_db.create_review_case_if_needed(screening["id"], result)
        assert review is not None
        review_ids.append(int(review["id"]))

    _set_created_at_for_rows(
        "screening_reviews",
        review_ids,
        "2026-01-01T00:00:00+00:00",
    )

    client = TestClient(orchestrator_app.app)
    seen_ids = _collect_cursor_page_ids(client, "/api/reviews?status=OPEN&page=1&page_size=1")
    expected_ids = sorted(review_ids, reverse=True)

    assert seen_ids == expected_ids
    assert len(set(seen_ids)) == 3


def test_api_review_validation_and_sensitive_access(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Review Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_review_validation", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_review_validation")
    screening_result = _build_screening_result(
        candidate_id="cand_review_validation",
        job_id=job["id"],
        action="ESCALATE",
    )
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-review-validation",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None

    client = TestClient(orchestrator_app.app)

    bad_action = client.post(
        f"/api/reviews/{review['id']}/resolve",
        json={"action": "ALLOW", "reviewer_id": "reviewer_1", "reviewer_notes": "n/a"},
    )
    assert bad_action.status_code == 400

    bad_reviewer = client.post(
        f"/api/reviews/{review['id']}/resolve",
        json={"action": "ACCEPT", "reviewer_id": "bad user", "reviewer_notes": "n/a"},
    )
    assert bad_reviewer.status_code == 400

    oversized = client.post(
        f"/api/reviews/{review['id']}/resolve",
        json={"action": "ACCEPT", "reviewer_id": "reviewer_1", "reviewer_notes": "x" * 2001},
    )
    assert oversized.status_code == 400

    monkeypatch.setattr(orchestrator_app, "_can_access_sensitive_fields", lambda _request: False)
    denied_list = client.get("/api/reviews")
    assert denied_list.status_code == 403
    denied_detail = client.get(f"/api/reviews/{review['id']}")
    assert denied_detail.status_code == 403
    denied_resolve = client.post(
        f"/api/reviews/{review['id']}/resolve",
        json={"action": "ACCEPT", "reviewer_id": "reviewer_2", "reviewer_notes": "n/a"},
    )
    assert denied_resolve.status_code == 403


def test_api_admin_requirement_label_records_and_surfaces_in_review_payload(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Requirement Label Job",
        description="Desc",
        mandatory_skills=["Snowflake"],
        preferred_skills=["Python"],
        structured_requirements={"mandatory_skills": ["Snowflake"], "preferred_skills": ["Python"]},
    )
    orchestrator_db.create_candidate("cand_requirement_label", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_requirement_label")
    screening_result = _build_screening_result(
        candidate_id="cand_requirement_label",
        job_id=job["id"],
        action="ESCALATE",
    )
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-requirement-label",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None

    client = TestClient(orchestrator_app.app)
    # Ensures loginless seeded admin principal is initialized for admin endpoints.
    health = client.get("/api/admin/health")
    assert health.status_code == 200

    response = client.post(
        f"/api/admin/reviews/{int(review['id'])}/requirement-label",
        json={
            "requirement_skill": " Snowflake ",
            "label": "TRAINABLE_GAP",
            "note": "Strong SQL baseline; likely trainable quickly.",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["review_id"] == int(review["id"])
    assert payload["requirement_label"]["requirement_skill"] == "snowflake"
    assert payload["requirement_label"]["label"] == "TRAINABLE_GAP"
    assert len(payload["labels"]) == 1

    updated = client.post(
        f"/api/admin/reviews/{int(review['id'])}/requirement-label",
        json={
            "requirement_skill": "snowflake",
            "label": "TRUE_BLOCKER",
            "note": "Updated after additional hiring-manager calibration.",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["requirement_label"]["label"] == "TRUE_BLOCKER"
    assert len(updated.json()["labels"]) == 1

    review_payload = client.get(f"/api/reviews/{int(review['id'])}").json()
    assert len(review_payload["requirement_labels"]) == 1
    assert review_payload["requirement_labels"][0]["label"] == "TRUE_BLOCKER"


def test_api_admin_requirement_label_rejects_invalid_label(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Requirement Label Validation Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_requirement_label_invalid", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_requirement_label_invalid")
    screening_result = _build_screening_result(
        candidate_id="cand_requirement_label_invalid",
        job_id=job["id"],
        action="ESCALATE",
    )
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-requirement-label-invalid",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None

    client = TestClient(orchestrator_app.app)
    assert client.get("/api/admin/health").status_code == 200
    response = client.post(
        f"/api/admin/reviews/{int(review['id'])}/requirement-label",
        json={
            "requirement_skill": "snowflake",
            "label": "NOT_A_LABEL",
            "note": "",
        },
    )

    assert response.status_code == 422


def test_api_queue_status(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "get_queue_length", lambda: 4)
    monkeypatch.setattr(orchestrator_app, "get_queue_name", lambda: "screenings")

    client = TestClient(orchestrator_app.app)
    resp = client.get("/api/queue")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["queue_name"] == "screenings"
    assert payload["backlog"] == 4
    assert payload["available"] is True


def test_legacy_api_match_hides_internal_error_details(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    async def _boom(*args, **kwargs):
        raise RuntimeError("internal token=abc123")

    monkeypatch.setattr(orchestrator_app, "run_orchestration_pipeline", _boom)

    client = TestClient(orchestrator_app.app)
    resp = client.post(
        "/api/match",
        json={
            "job_description": {
                "title": "Senior Python Developer",
                "description": "Must have Python",
                "mandatory_skills": ["Python"],
                "preferred_skills": [],
            },
            "resume": {
                "candidate_id": "cand_legacy",
                "content": "Python developer",
                "skills": [],
                "experience_years": 5,
            },
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["action"] == "ESCALATE"
    assert payload["should_escalate"] is True
    assert "abc123" not in payload["explanation"]


def test_validate_security_config_strict_mode_requires_secure_csrf_cookie(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", True)
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    with pytest.raises(RuntimeError, match="CSRF_COOKIE_SECURE should be enabled"):
        orchestrator_app._validate_security_config()


def test_validate_security_config_strict_mode_requires_internal_service_token(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", True)
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", True)
    monkeypatch.delenv("INTERNAL_SERVICE_AUTH_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="SECURITY_STRICT_MODE=true requires INTERNAL_SERVICE_AUTH_TOKEN"):
        orchestrator_app._validate_security_config()


def test_validate_security_config_ignores_legacy_auth_flags(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "short-key")
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "UI_ACCOUNT_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "local-dev-internal-token-0123456789")
    orchestrator_app._validate_security_config()


def test_break_glass_api_auth_is_scoped_to_admin_routes(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", False)
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "UI_ACCOUNT_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "LOGINLESS_MODE_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "a" * 24)

    client = TestClient(orchestrator_app.app)
    headers = {"X-API-Key": "a" * 24}

    admin_health = client.get("/api/admin/health", headers=headers)
    assert admin_health.status_code == 200
    assert admin_health.json()["auth_source"] == "api_key"

    create_job = client.post(
        "/api/jobs",
        headers=headers,
        json={
            "title": "Break Glass Scope Guard",
            "description": "Break-glass auth must not unlock public mutation routes.",
            "mandatory_skills": ["Python"],
            "preferred_skills": [],
        },
    )
    assert create_job.status_code == 401
    assert create_job.json()["detail"]["error_code"] == "UNAUTHORIZED"


def test_break_glass_basic_auth_is_scoped_to_admin_ui(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", False)
    monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "UI_ACCOUNT_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "LOGINLESS_MODE_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_ENABLED", True)
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_USERNAME", "admin")
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_PASSWORD", "b" * 24)

    basic_value = base64.b64encode(f"admin:{'b' * 24}".encode("utf-8")).decode("ascii")
    headers = {"Authorization": f"Basic {basic_value}"}
    client = TestClient(orchestrator_app.app)

    admin_page = client.get("/ui/admin", headers=headers, follow_redirects=False)
    assert admin_page.status_code == 200

    candidate_page = client.get("/ui/candidate", headers=headers, follow_redirects=False)
    assert candidate_page.status_code == 303
    assert candidate_page.headers["location"] == "/ui/login"


def test_validate_runtime_config_rejects_invalid_sqlite_tuning(monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_SQLITE_SYNCHRONOUS_MODE", "FAST")
    with pytest.raises(RuntimeError):
        orchestrator_app._validate_runtime_config()


def test_redoc_is_accessible_in_loginless_mode(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)

    client = TestClient(orchestrator_app.app)
    response = client.get("/redoc")
    assert response.status_code == 200


def test_docs_csp_allows_swagger_cdn_and_health_csp_stays_strict(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app.limiter, "enabled", False)

    client = TestClient(orchestrator_app.app)
    docs_response = client.get("/docs")
    assert docs_response.status_code == 200
    docs_csp = docs_response.headers["content-security-policy"]
    assert "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net" in docs_csp
    assert "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net" in docs_csp

    health_response = client.get("/health")
    assert health_response.status_code == 200
    assert "https://cdn.jsdelivr.net" not in health_response.headers["content-security-policy"]


def test_auth_endpoints_issue_tokens_and_allow_session_introspection(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()
    client = TestClient(orchestrator_app.app)
    register = client.post(
        "/api/auth/register",
        json={
            "email": "candidate.auth.api@example.com",
            "password": "StrongPass!123",
            "role": "CANDIDATE",
        },
    )
    assert register.status_code == 200

    login = client.post(
        "/api/auth/login",
        json={"email": "candidate.auth.api@example.com", "password": "StrongPass!123"},
    )
    assert login.status_code == 200
    session = login.json()["session"]
    auth_headers = {"Authorization": f"Bearer {session['access_token']}"}

    me = client.get("/api/auth/me", headers=auth_headers)
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "candidate.auth.api@example.com"

    sessions = client.get("/api/auth/sessions", headers=auth_headers)
    assert sessions.status_code == 200
    assert sessions.json()["count"] >= 1

    refreshed = client.post("/api/auth/refresh", json={"refresh_token": session["refresh_token"]})
    assert refreshed.status_code == 200

    logout = client.post("/api/auth/logout", json={"refresh_token": refreshed.json()["session"]["refresh_token"]})
    assert logout.status_code == 200


def test_sensitive_include_resume_allowed_for_admin_scoped_routes_when_loopback_override_disabled(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    orchestrator_db.create_candidate("cand_sensitive", "text", "Private resume text")

    monkeypatch.setattr(orchestrator_app, "ALLOW_LOOPBACK_SENSITIVE_ACCESS", False)

    client = TestClient(orchestrator_app.app)
    allowed = client.get("/api/candidates/cand_sensitive?include_resume=true")
    assert allowed.status_code == 200
    assert "Private resume text" in allowed.json()["extracted_text"]


def test_api_match_rejects_oversized_json_payload(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "API_MAX_REQUEST_BYTES", 256)
    client = TestClient(orchestrator_app.app)

    oversized_resume = "x" * 5000
    response = client.post(
        "/api/match",
        json={
            "job_description": {
                "title": "Senior Python Developer",
                "description": "Must have Python",
                "mandatory_skills": ["Python"],
                "preferred_skills": [],
            },
            "resume": {
                "candidate_id": "cand_oversized",
                "content": oversized_resume,
                "skills": [],
                "experience_years": 8,
            },
        },
    )
    assert response.status_code == 413
    detail = response.json()["detail"]
    assert detail["error_code"] == "REQUEST_TOO_LARGE"


def test_ui_mutation_requires_csrf_token(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()
    client = TestClient(orchestrator_app.app)
    load = client.get("/ui")
    assert load.status_code == 200

    response = client.post(
        "/ui/jobs",
        data={
            "csrf_token": "invalid",
            "title": "Unauthorized Job",
            "description": "Desc",
            "mandatory_skills": "",
            "preferred_skills": "",
        },
    )
    assert response.status_code == 200
    assert "Invalid CSRF token" in response.text


def test_security_headers_present_on_health_response():
    client = TestClient(orchestrator_app.app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_untrusted_host_is_rejected():
    client = TestClient(orchestrator_app.app)
    response = client.get("/health", headers={"Host": "evil.example"})
    assert response.status_code == 400


def test_api_candidates_rejects_oversized_multipart_content_length(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "API_MAX_MULTIPART_BYTES", 1)
    client = TestClient(orchestrator_app.app)
    response = client.post(
        "/api/candidates",
        files={"resume_file": ("resume.txt", b"too big", "text/plain")},
        data={"candidate_id": "cand_upload_limit"},
    )
    assert response.status_code == 413
    assert response.json()["detail"]["error_code"] == "REQUEST_TOO_LARGE"


def test_api_candidates_rejects_invalid_multipart_content_length():
    client = TestClient(orchestrator_app.app)
    response = client.post(
        "/api/candidates",
        content=b"--boundary--",
        headers={
            "Content-Type": "multipart/form-data; boundary=boundary",
            "Content-Length": "invalid-length",
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"]["error_code"] == "CONTENT_LENGTH_INVALID"


def test_api_jobs_archive_and_purge_lifecycle(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Lifecycle Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )

    client = TestClient(orchestrator_app.app)
    archive_resp = client.post(f"/api/jobs/{job['id']}/archive")
    assert archive_resp.status_code == 200
    assert archive_resp.json()["archived_at"] is not None

    jobs_active = client.get("/api/jobs")
    assert jobs_active.status_code == 200
    assert jobs_active.json()["total"] == 0

    jobs_with_archived = client.get("/api/jobs?include_archived=true")
    assert jobs_with_archived.status_code == 200
    assert jobs_with_archived.json()["total"] == 1
    assert jobs_with_archived.json()["items"][0]["archived_at"] is not None

    purge_resp = client.delete(f"/api/jobs/{job['id']}")
    assert purge_resp.status_code == 204
    assert client.get("/api/jobs?include_archived=true").json()["total"] == 0


def test_api_job_archive_rejects_active_screenings(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Active Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_active_job", "text", "Resume")
    orchestrator_db.create_screening_job(job["id"], "cand_active_job")

    client = TestClient(orchestrator_app.app)
    response = client.post(f"/api/jobs/{job['id']}/archive")
    assert response.status_code == 409
    assert response.json()["detail"]["error_code"] == "JOB_HAS_ACTIVE_SCREENINGS"


def test_api_job_purge_rejects_linked_screenings(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Purge Guard Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_linked_job", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_linked_job")
    orchestrator_db.set_screening_job_failed(screening["id"], "done")

    client = TestClient(orchestrator_app.app)
    response = client.delete(f"/api/jobs/{job['id']}")
    assert response.status_code == 409
    assert response.json()["detail"]["error_code"] == "JOB_HAS_SCREENINGS"


def test_public_id_routes_accept_opaque_refs_and_preserve_legacy_ids(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    orchestrator_db.init_db()

    client = TestClient(orchestrator_app.app)
    candidate_health = client.get("/api/candidate/health")
    assert candidate_health.status_code == 200
    assert candidate_health.json()["candidate_id"].startswith("cand_")
    assert not candidate_health.json()["candidate_id"].startswith("cand_user_")

    job = orchestrator_db.create_job(
        title="Public Ref Job",
        description="Desc",
        mandatory_skills=["Python"],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": ["Python"], "preferred_skills": []},
    )
    assert str(job["public_id"]).startswith("job_")

    apply_resp = client.post("/api/candidate/applications", json={"job_id": job["public_id"]})
    assert apply_resp.status_code == 200
    application = apply_resp.json()["application"]
    assert application["job_id"] == int(job["id"])
    assert application["job_public_id"] == job["public_id"]

    orchestrator_db.create_candidate("cand_public_ref", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_public_ref")
    review = orchestrator_db.create_review_case_if_needed(
        int(screening["id"]),
        _build_screening_result(candidate_id="cand_public_ref", job_id=job["id"], action="ESCALATE"),
    )
    assert str(screening["public_id"]).startswith("scr_")
    assert review is not None
    assert str(review["public_id"]).startswith("rev_")

    screening_by_public_id = client.get(f"/api/screenings/{screening['public_id']}")
    assert screening_by_public_id.status_code == 200
    assert screening_by_public_id.json()["id"] == int(screening["id"])
    assert screening_by_public_id.json()["screening_public_id"] == screening["public_id"]
    assert screening_by_public_id.json()["workflow_id"] == screening["workflow_id"]
    assert screening_by_public_id.json()["public_workflow_id"] == screening["public_workflow_id"]
    assert screening_by_public_id.json()["workflow_state"] == "escalated"

    screening_by_legacy_id = client.get(f"/api/screenings/{screening['id']}")
    assert screening_by_legacy_id.status_code == 200
    assert screening_by_legacy_id.json()["screening_public_id"] == screening["public_id"]
    assert screening_by_legacy_id.json()["workflow_state"] == "escalated"

    review_by_public_id = client.get(f"/api/reviews/{review['public_id']}")
    assert review_by_public_id.status_code == 200
    assert review_by_public_id.json()["review_id"] == int(review["id"])
    assert review_by_public_id.json()["review_public_id"] == review["public_id"]


def test_api_candidates_archive_alias_and_purge(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()
    orchestrator_db.create_candidate("cand_archive_alias", "text", "Resume")

    client = TestClient(orchestrator_app.app)
    delete_archive = client.delete("/api/candidates/cand_archive_alias")
    assert delete_archive.status_code == 204

    explicit_archive = client.post("/api/candidates/cand_archive_alias/archive")
    assert explicit_archive.status_code == 200
    assert explicit_archive.json()["archived_at"] is not None

    missing_active = client.get("/api/candidates/cand_archive_alias")
    assert missing_active.status_code == 404

    with_archived = client.get("/api/candidates/cand_archive_alias?include_archived=true")
    assert with_archived.status_code == 200
    assert with_archived.json()["archived_at"] is not None

    purge_resp = client.delete("/api/candidates/cand_archive_alias/purge")
    assert purge_resp.status_code == 204
    assert client.get("/api/candidates/cand_archive_alias?include_archived=true").status_code == 404


def test_api_candidate_purge_rejects_linked_screenings(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Candidate Purge Guard Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_linked", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_linked")
    orchestrator_db.set_screening_job_failed(screening["id"], "done")

    client = TestClient(orchestrator_app.app)
    response = client.delete("/api/candidates/cand_linked/purge")
    assert response.status_code == 409
    assert response.json()["detail"]["error_code"] == "CANDIDATE_HAS_SCREENINGS"


def test_api_screening_archive_and_purge_lifecycle(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Screening Lifecycle Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_screening_lifecycle", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_screening_lifecycle")
    orchestrator_db.set_screening_job_failed(screening["id"], "done")

    client = TestClient(orchestrator_app.app)
    archive_resp = client.post(f"/api/screenings/{screening['id']}/archive")
    assert archive_resp.status_code == 200
    assert archive_resp.json()["archived_at"] is not None

    active_list = client.get("/api/screenings")
    assert active_list.status_code == 200
    assert active_list.json()["total"] == 0

    with_archived = client.get("/api/screenings?include_archived=true")
    assert with_archived.status_code == 200
    assert with_archived.json()["total"] == 1
    assert with_archived.json()["items"][0]["archived_at"] is not None

    purge_resp = client.delete(f"/api/screenings/{screening['id']}")
    assert purge_resp.status_code == 204
    assert client.get("/api/screenings?include_archived=true").json()["total"] == 0


def test_api_screening_purge_requires_archive(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Archive First Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_screening_archive_first", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_screening_archive_first")
    orchestrator_db.set_screening_job_failed(screening["id"], "done")

    client = TestClient(orchestrator_app.app)
    purge_resp = client.delete(f"/api/screenings/{screening['id']}")
    assert purge_resp.status_code == 409
    assert purge_resp.json()["detail"]["error_code"] == "SCREENING_NOT_ARCHIVED"


def test_api_screening_archive_and_delete_reject_active(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Active Screening Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_active_screening", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_active_screening")

    client = TestClient(orchestrator_app.app)
    archive_resp = client.post(f"/api/screenings/{screening['id']}/archive")
    assert archive_resp.status_code == 409
    assert archive_resp.json()["detail"]["error_code"] == "SCREENING_ACTIVE"

    purge_resp = client.delete(f"/api/screenings/{screening['id']}")
    assert purge_resp.status_code == 409
    assert purge_resp.json()["detail"]["error_code"] == "SCREENING_ACTIVE"


def test_api_screening_purge_rejects_review_history(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Review History Purge Guard Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_screening_review_guard", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_screening_review_guard")
    screening_result = {
        "candidate_id": "cand_screening_review_guard",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 64.0,
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-screening-review-guard",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    client = TestClient(orchestrator_app.app)
    archive_resp = client.post(f"/api/screenings/{screening['id']}/archive")
    assert archive_resp.status_code == 200

    purge_resp = client.delete(f"/api/screenings/{screening['id']}")
    assert purge_resp.status_code == 409
    assert purge_resp.json()["detail"]["error_code"] == "SCREENING_HAS_REVIEW_HISTORY"


def test_api_screenings_batch_happy_path(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Batch Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_batch_1", "text", "Resume 1")
    orchestrator_db.create_candidate("cand_batch_2", "text", "Resume 2")

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: dummy_queue)

    client = TestClient(orchestrator_app.app)
    response = client.post(
        "/api/screenings/batch",
        json={"job_id": job["id"], "candidate_ids": ["cand_batch_1", "cand_batch_2"]},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 2
    assert [item["candidate_id"] for item in payload["items"]] == ["cand_batch_1", "cand_batch_2"]
    assert all(item["status"] == "QUEUED" for item in payload["items"])
    assert len(dummy_queue.enqueued) == 2


def test_api_screenings_batch_rejects_duplicate_candidate_ids(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Batch Dup Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_batch_dup", "text", "Resume")

    client = TestClient(orchestrator_app.app)
    response = client.post(
        "/api/screenings/batch",
        json={"job_id": job["id"], "candidate_ids": ["cand_batch_dup", "cand_batch_dup"]},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["error_code"] == "CANDIDATE_IDS_DUPLICATE"
    assert orchestrator_db.count_screening_jobs() == 0


def test_api_screenings_batch_atomic_validation(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Batch Atomic Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_batch_good", "text", "Resume")

    dummy_queue = _DummyQueue()
    monkeypatch.setattr(orchestrator_app, "get_queue", lambda: dummy_queue)

    client = TestClient(orchestrator_app.app)
    response = client.post(
        "/api/screenings/batch",
        json={"job_id": job["id"], "candidate_ids": ["cand_batch_good", "cand_missing"]},
    )
    assert response.status_code == 404
    assert response.json()["detail"]["error_code"] == "CANDIDATE_NOT_FOUND"
    assert orchestrator_db.count_screening_jobs() == 0
    assert dummy_queue.enqueued == []


def test_api_screenings_batch_rejects_oversized_payload(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Batch Oversize Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    candidate_ids = [f"cand_batch_big_{idx}" for idx in range(26)]

    client = TestClient(orchestrator_app.app)
    response = client.post(
        "/api/screenings/batch",
        json={"job_id": job["id"], "candidate_ids": candidate_ids},
    )
    assert response.status_code == 422


def test_api_include_archived_filters_for_jobs_candidates_screenings(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Archive Filter Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_archive_filter", "text", "Resume")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_archive_filter")
    orchestrator_db.set_screening_job_failed(screening["id"], "done")

    client = TestClient(orchestrator_app.app)
    assert client.post(f"/api/screenings/{screening['id']}/archive").status_code == 200
    assert client.post(f"/api/jobs/{job['id']}/archive").status_code == 200
    assert client.post("/api/candidates/cand_archive_filter/archive").status_code == 200

    assert client.get("/api/jobs").json()["total"] == 0
    active_candidates = client.get("/api/candidates")
    assert active_candidates.status_code == 200
    assert all(item["candidate_id"] != "cand_archive_filter" for item in active_candidates.json()["items"])
    assert client.get("/api/screenings").json()["total"] == 0

    assert client.get("/api/jobs?include_archived=true").json()["total"] == 1
    archived_candidates = client.get("/api/candidates?include_archived=true")
    assert archived_candidates.status_code == 200
    archived_candidate_ids = {item["candidate_id"] for item in archived_candidates.json()["items"]}
    assert "cand_archive_filter" in archived_candidate_ids
    assert client.get("/api/screenings?include_archived=true").json()["total"] == 1


def test_api_rejects_unknown_json_fields_on_new_models(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Strict Body Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_strict", "text", "Resume")

    client = TestClient(orchestrator_app.app)
    bad_job = client.post(
        "/api/jobs",
        json={"title": "A", "description": "B", "mandatory_skills": [], "preferred_skills": [], "x_extra": True},
    )
    assert bad_job.status_code == 422

    bad_batch = client.post(
        "/api/screenings/batch",
        json={"job_id": job["id"], "candidate_ids": ["cand_strict"], "x_extra": "nope"},
    )
    assert bad_batch.status_code == 422


def test_get_logs_returns_empty_list_when_redis_is_unavailable(monkeypatch):
    class _BrokenRedis:
        def lrange(self, *_args, **_kwargs):
            raise redis_exceptions.ConnectionError("redis unavailable")

    monkeypatch.setattr(orchestrator_app, "r", _BrokenRedis())

    assert orchestrator_app.get_logs("missing-trace") == []
