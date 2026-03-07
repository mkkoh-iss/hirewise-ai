"""Candidate workflow contract tests in loginless mode."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

import services.orchestrator.app as orchestrator_app
from services.orchestrator import db as orchestrator_db
from shared import scoring_profiles


def _configure_candidate_workflows(monkeypatch, tmp_path) -> None:
    scoring_profiles._load_env_role_profiles.cache_clear()
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(orchestrator_app, "CSRF_COOKIE_SECURE", False)
    monkeypatch.setattr(orchestrator_app, "AUTO_REVIEW_MAX_OPEN_JOBS", 50)
    monkeypatch.setattr(orchestrator_app, "AUTO_REVIEW_MIN_MANDATORY_RATIO", 0.5)
    monkeypatch.setattr(orchestrator_app, "AUTO_REVIEW_MIN_SCORE", 0.35)
    monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", "local-dev-internal-token-0123456789")
    orchestrator_db.init_db()


def _seed_job(title: str, mandatory: list[str], preferred: list[str]) -> dict:
    return orchestrator_db.create_job(
        title=title,
        description=f"{title} description",
        mandatory_skills=mandatory,
        preferred_skills=preferred,
        structured_requirements={
            "mandatory_skills": mandatory,
            "preferred_skills": preferred,
            "nice_to_have": [],
            "experience_level": "mid-level",
        },
    )


def _seeded_candidate_id() -> str:
    candidates = orchestrator_db.list_users_by_role(orchestrator_app.CANDIDATE_ROLE, active_only=True)
    assert candidates
    candidate = orchestrator_db.get_candidate_by_owner_user_id(int(candidates[0]["id"]), include_archived=True)
    assert candidate is not None
    candidate_id = str(candidate["candidate_id"])
    assert candidate_id.startswith("cand_")
    assert not candidate_id.startswith("cand_user_")
    return candidate_id


def test_candidate_jobs_and_duplicate_apply_rejection(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/candidate/health")
    candidate_id = _seeded_candidate_id()
    assert candidate_id

    first_job = _seed_job("Backend Engineer", ["Python"], ["FastAPI"])
    second_job = _seed_job("Data Engineer", ["SQL"], ["dbt"])

    open_jobs = client.get("/api/candidate/jobs?page=1&page_size=10")
    assert open_jobs.status_code == 200
    assert open_jobs.json()["total"] == 2

    first_apply = client.post("/api/candidate/applications", json={"job_id": first_job["id"]})
    assert first_apply.status_code == 200
    assert first_apply.json()["application"]["mode"] == "MANUAL"
    assert first_apply.json()["application"]["job_public_id"] == first_job["public_id"]

    duplicate_apply = client.post("/api/candidate/applications", json={"job_id": first_job["id"]})
    assert duplicate_apply.status_code == 409
    assert duplicate_apply.json()["detail"]["error_code"] == "APPLICATION_EXISTS"

    second_apply = client.post("/api/candidate/applications", json={"job_id": second_job["id"]})
    assert second_apply.status_code == 200

    refreshed_jobs = client.get("/api/candidate/jobs?page=1&page_size=10")
    assert refreshed_jobs.status_code == 200
    by_id = {item["id"]: item for item in refreshed_jobs.json()["items"]}
    assert by_id[first_job["id"]]["has_applied"] is True
    assert by_id[second_job["id"]]["has_applied"] is True

    public_filter = client.get(f"/api/candidate/applications?job_id={first_job['public_id']}")
    assert public_filter.status_code == 200
    assert public_filter.json()["total"] == 1


def test_candidate_auto_review_accept_all_and_single_decision(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/candidate/health")
    candidate_id = _seeded_candidate_id()

    _seed_job("Python Platform Engineer", ["Python"], ["FastAPI"])
    _seed_job("Go Platform Engineer", ["Go"], ["Kubernetes"])

    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Senior Python engineer building FastAPI services"},
    )
    assert auto_run.status_code == 200
    auto_payload = auto_run.json()
    assert auto_payload["status"] == "PENDING_DECISION"
    assert auto_payload["suggestion_count"] == 2
    assert auto_payload["apply_suggestion_count"] >= 1

    run_id = int(auto_payload["run_id"])
    decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision",
        json={"decision": "ACCEPT_ALL"},
    )
    assert decision.status_code == 200
    decision_payload = decision.json()
    assert decision_payload["status"] == "ACCEPTED_ALL"
    assert decision_payload["created_application_count"] >= 1

    duplicate_decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision",
        json={"decision": "REJECT_ALL"},
    )
    assert duplicate_decision.status_code == 409
    assert duplicate_decision.json()["detail"]["error_code"] == "AUTO_REVIEW_ALREADY_DECIDED"

    auto_apps = client.get("/api/candidate/applications?mode=AUTO")
    assert auto_apps.status_code == 200
    assert auto_apps.json()["total"] == decision_payload["created_application_count"]

    resume_entry = orchestrator_db.get_resume_pool_entry(candidate_id)
    assert resume_entry is not None
    assert resume_entry["status"] == "CONSUMED"


def test_candidate_auto_review_reject_returns_resume_to_pool(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/candidate/health")
    candidate_id = _seeded_candidate_id()

    _seed_job("Analytics Engineer", ["SQL"], ["Python"])

    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Analyst with SQL and Python"},
    )
    assert auto_run.status_code == 200
    run_id = int(auto_run.json()["run_id"])

    decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision",
        json={"decision": "REJECT_ALL"},
    )
    assert decision.status_code == 200
    decision_payload = decision.json()
    assert decision_payload["status"] == "REJECTED_ALL"
    assert decision_payload["created_application_count"] == 0

    applications = client.get("/api/candidate/applications")
    assert applications.status_code == 200
    assert applications.json()["total"] == 0

    resume_entry = orchestrator_db.get_resume_pool_entry(candidate_id)
    assert resume_entry is not None
    assert resume_entry["status"] == "RETURNED_TO_POOL"


def test_candidate_application_filters_and_contract_gate(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/candidate/health")

    first_job = _seed_job("Platform Engineer", ["Python"], [])
    second_job = _seed_job("Data Analyst", ["SQL"], [])

    apply_manual = client.post("/api/candidate/applications", json={"job_id": first_job["id"]})
    assert apply_manual.status_code == 200

    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "SQL analyst with Python"},
    )
    assert auto_run.status_code == 200
    run_id = int(auto_run.json()["run_id"])
    auto_decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision",
        json={"decision": "ACCEPT_ALL"},
    )
    assert auto_decision.status_code == 200

    candidate_manual = client.get("/api/candidate/applications?mode=MANUAL")
    assert candidate_manual.status_code == 200
    assert candidate_manual.json()["total"] == 1

    candidate_auto = client.get("/api/candidate/applications?mode=AUTO")
    assert candidate_auto.status_code == 200
    assert candidate_auto.json()["total"] >= 1

    filter_by_job = client.get(f"/api/candidate/applications?job_id={second_job['id']}")
    assert filter_by_job.status_code == 200

    invalid_filter = client.get("/api/candidate/applications?mode=NOT_A_MODE")
    assert invalid_filter.status_code == 400
    assert invalid_filter.json()["detail"]["error_code"] == "APPLICATION_MODE_INVALID"

    response = client.get("/api/admin/contracts/candidate-workflows")
    assert response.status_code == 200
    payload = response.json()
    assert payload["contract_group"] == "candidate-workflows"
    assert payload["status"] == "pass"
    assert payload["missing_total"] == 0

    alias_response = client.get("/api/admin/parity/milestone-2")
    assert alias_response.status_code == 200
    alias_payload = alias_response.json()
    assert alias_payload["deprecated"] is True
    assert alias_payload["canonical_path"] == "/api/admin/contracts/candidate-workflows"


def test_candidate_per_job_auto_review_decision_creates_selected_apps(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    monkeypatch.setattr(orchestrator_app, "CANDIDATE_PER_JOB_AI_DECISION_ENABLED", True)
    client = TestClient(orchestrator_app.app)
    client.get("/api/candidate/health")
    candidate_id = _seeded_candidate_id()

    _seed_job("Backend Engineer", ["Python"], [])
    _seed_job("Data Analyst", ["SQL"], [])

    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "I build Python APIs and backend services."},
    )
    assert auto_run.status_code == 200
    payload = auto_run.json()
    run_id = int(payload["run_id"])
    suggestions = payload["suggestions"]
    assert len(suggestions) == 2

    chosen_apply_job = int(suggestions[0]["job_id"])
    chosen_skip_job = int(suggestions[1]["job_id"])
    decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [
                {"job_id": chosen_apply_job, "decision": "APPLY"},
                {"job_id": chosen_skip_job, "decision": "SKIP"},
            ],
            "require_complete_selection": True,
        },
    )
    assert decision.status_code == 200
    decision_payload = decision.json()
    assert decision_payload["status"] == "DECIDED_PER_JOB"
    assert decision_payload["created_application_count"] == 1
    assert decision_payload["created_applications"][0]["job_id"] == chosen_apply_job

    by_job = {int(item["job_id"]): item for item in decision_payload["suggestions"]}
    assert by_job[chosen_apply_job]["candidate_decision"] == "APPLY"
    assert by_job[chosen_skip_job]["candidate_decision"] == "SKIP"

    duplicate_decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [{"job_id": chosen_apply_job, "decision": "APPLY"}],
            "require_complete_selection": False,
        },
    )
    assert duplicate_decision.status_code == 409
    assert duplicate_decision.json()["detail"]["error_code"] == "AUTO_REVIEW_ALREADY_DECIDED"

    applications = client.get("/api/candidate/applications")
    assert applications.status_code == 200
    assert applications.json()["total"] == 1

    resume_entry = orchestrator_db.get_resume_pool_entry(candidate_id)
    assert resume_entry is not None
    assert resume_entry["status"] == "CONSUMED"


def test_candidate_per_job_auto_review_all_skip_returns_resume(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    monkeypatch.setattr(orchestrator_app, "CANDIDATE_PER_JOB_AI_DECISION_ENABLED", True)
    client = TestClient(orchestrator_app.app)
    client.get("/api/candidate/health")
    candidate_id = _seeded_candidate_id()

    _seed_job("Data Analyst", ["SQL"], [])

    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Generalist profile with communication and planning."},
    )
    assert auto_run.status_code == 200
    run_id = int(auto_run.json()["run_id"])
    suggestion_job_id = int(auto_run.json()["suggestions"][0]["job_id"])

    decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [{"job_id": suggestion_job_id, "decision": "SKIP"}],
            "require_complete_selection": True,
        },
    )
    assert decision.status_code == 200
    decision_payload = decision.json()
    assert decision_payload["status"] == "DECIDED_PER_JOB"
    assert decision_payload["created_application_count"] == 0

    applications = client.get("/api/candidate/applications")
    assert applications.status_code == 200
    assert applications.json()["total"] == 0

    resume_entry = orchestrator_db.get_resume_pool_entry(candidate_id)
    assert resume_entry is not None
    assert resume_entry["status"] == "RETURNED_TO_POOL"


def test_candidate_per_job_auto_review_validation_and_flag(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    client = TestClient(orchestrator_app.app)
    client.get("/api/candidate/health")

    first_job = _seed_job("Backend Engineer", ["Python"], [])
    second_job = _seed_job("Data Analyst", ["SQL"], [])
    auto_run = client.post(
        "/api/candidate/auto-review",
        json={"resume_text": "Python and SQL generalist profile."},
    )
    assert auto_run.status_code == 200
    run_id = int(auto_run.json()["run_id"])

    disabled_response = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [{"job_id": first_job["id"], "decision": "APPLY"}],
            "require_complete_selection": False,
        },
    )
    assert disabled_response.status_code == 403
    assert disabled_response.json()["detail"]["error_code"] == "AUTO_REVIEW_PER_JOB_DISABLED"

    monkeypatch.setattr(orchestrator_app, "CANDIDATE_PER_JOB_AI_DECISION_ENABLED", True)

    invalid_decision = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [{"job_id": first_job["id"], "decision": "MAYBE"}],
            "require_complete_selection": False,
        },
    )
    assert invalid_decision.status_code == 400
    assert invalid_decision.json()["detail"]["error_code"] == "AUTO_REVIEW_PER_JOB_PAYLOAD_INVALID"

    unknown_job = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [{"job_id": 999999, "decision": "APPLY"}],
            "require_complete_selection": False,
        },
    )
    assert unknown_job.status_code == 400
    assert unknown_job.json()["detail"]["error_code"] == "AUTO_REVIEW_PER_JOB_JOB_INVALID"

    incomplete = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [{"job_id": first_job["id"], "decision": "APPLY"}],
            "require_complete_selection": True,
        },
    )
    assert incomplete.status_code == 400
    assert incomplete.json()["detail"]["error_code"] == "AUTO_REVIEW_PER_JOB_SELECTION_INCOMPLETE"

    complete = client.post(
        f"/api/candidate/auto-review/{run_id}/decision/per-job",
        json={
            "selections": [
                {"job_id": first_job["id"], "decision": "APPLY"},
                {"job_id": second_job["id"], "decision": "SKIP"},
            ],
            "require_complete_selection": True,
        },
    )
    assert complete.status_code == 200


def test_auto_review_scoring_treats_aliases_as_equivalent(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    job = _seed_job(
        "Platform Engineer",
        ["Python", "FastAPI", "AWS", "PostgreSQL", "Terraform"],
        ["Kubernetes"],
    )

    exact_resume = (
        "Senior platform engineer with 8 years of Python FastAPI AWS PostgreSQL Terraform and Kubernetes "
        "delivery. Led reliability initiatives and improved latency by 35%."
    )
    alias_resume = (
        "Senior platform engineer with 8 years of Python FastAPI Amazon Web Services Postgres Terraform and k8s "
        "delivery. Led reliability initiatives and improved latency by 35%."
    )

    exact_result = orchestrator_app._score_auto_match_job(job, exact_resume)
    alias_result = orchestrator_app._score_auto_match_job(job, alias_resume)

    assert alias_result["score"] >= exact_result["score"] - 0.05
    assert "AWS" not in alias_result["mandatory_missing"]
    assert "PostgreSQL" not in alias_result["mandatory_missing"]


def test_auto_review_scoring_can_apply_for_strong_experience_with_partial_mandatory(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    job = _seed_job(
        "Backend Engineer",
        ["Python", "FastAPI", "AWS", "PostgreSQL"],
        ["Docker"],
    )

    resume_text = (
        "Senior backend engineer with 12 years of experience. Python platform ownership across distributed "
        "microservices. Led reliability programs, delivered cloud migrations, optimized costs by 40%, and "
        "mentored multiple teams."
    )

    result = orchestrator_app._score_auto_match_job(job, resume_text)

    assert len(result["mandatory_missing"]) >= 2
    assert result["score"] >= 0.32
    assert result["eligibility_components"]["experience_alignment"] >= 0.72
    assert result["eligibility_components"]["impact_evidence"] >= 0.55
    assert result["eligibility_components"]["capability_coverage"] >= 0.18
    assert result["suggested_action"] == orchestrator_app.AUTO_MATCH_SUGGEST_ACTION_APPLY
    assert any("experience uplift" in entry.lower() for entry in result["evidence"])
    assert "EXPERIENCE_UPLIFT_APPLY" in result["uplift_reason_codes"]
    assert result["decision_path"][-1] == "final_apply"


def test_auto_review_scoring_keeps_unrelated_resume_in_skip_path(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    job = _seed_job("Backend Engineer", ["Python", "FastAPI", "AWS"], ["PostgreSQL"])

    unrelated_resume = (
        "Creative brand designer focused on visual identity, illustration, and print production. "
        "Coordinates style guides and campaign assets."
    )
    result = orchestrator_app._score_auto_match_job(job, unrelated_resume)

    assert result["suggested_action"] == orchestrator_app.AUTO_MATCH_SUGGEST_ACTION_SKIP
    assert result["score"] < orchestrator_app.AUTO_REVIEW_BORDERLINE_SCORE_THRESHOLD
    assert len(result["mandatory_missing"]) == 3
    assert result["uplift_reason_codes"] == []
    assert result["decision_reason_codes"] == ["BELOW_APPLY_THRESHOLDS"]
    assert result["decision_path"][-1] == "final_skip"


def test_auto_review_scoring_resolves_role_profile_thresholds(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    monkeypatch.setenv(
        "MATCHING_ROLE_PROFILES_JSON",
        json.dumps(
            {
                "engineering": {
                    "auto_review_apply_score_threshold": 0.99,
                    "auto_review_borderline_score_threshold": 0.99,
                    "auto_review_coverage_uplift_min_coverage": 0.95,
                    "auto_review_coverage_uplift_max_requirements": 2,
                }
            }
        ),
    )
    scoring_profiles._load_env_role_profiles.cache_clear()
    job = _seed_job("Backend Engineer", ["Python"], [])
    resume = "Python engineer with 5 years experience led team delivery improvements by 25%."

    result = orchestrator_app._score_auto_match_job(job, resume)

    assert result["role_family"] == "engineering"
    assert result["suggested_action"] == orchestrator_app.AUTO_MATCH_SUGGEST_ACTION_APPLY
    assert "COVERAGE_UPLIFT_APPLY" in result["uplift_reason_codes"]


def test_auto_review_scoring_handles_noisy_resume_input(monkeypatch, tmp_path):
    _configure_candidate_workflows(monkeypatch, tmp_path)
    job = _seed_job("Data Engineer", ["SQL", "Python"], ["dbt"])
    noisy_resume = ("@@@###$$$ " * 8000) + " 7 years analytics delivery improved throughput 20%"

    result = orchestrator_app._score_auto_match_job(job, noisy_resume)

    assert 0.0 <= result["score"] <= 1.0
    assert 0.0 <= result["confidence"] <= 1.0
    assert isinstance(result["reason"], str) and result["reason"]
