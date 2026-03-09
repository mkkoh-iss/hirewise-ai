"""Tests for async candidate generation background jobs."""
from __future__ import annotations

from services.orchestrator import db as orchestrator_db
from services.orchestrator import generation as generation_mod
import services.orchestrator.tasks as tasks


def test_run_candidate_generation_job_success(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_candidate_generation_job(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=3.0,
        skills=["SQL", "Python"],
        location="Remote",
        requested_count=3,
        candidate_id_prefix="cand_bulk",
    )

    generation_counter = {"value": 0}
    id_counter = {"value": 0}

    async def _fake_generate_candidates(request, max_resume_chars, **kwargs):  # noqa: ANN001, ARG001
        idx = generation_counter["value"]
        generation_counter["value"] += 1
        return [
            generation_mod.GeneratedCandidate(
                candidate_name=f"Persona {idx}",
                role_target=request.role_target,
                location=request.location,
                experience_years=3.0,
                skills=["SQL", "Python"],
                resume_text=f"Generated resume text {idx}",
            )
        ]

    def _fake_build_candidate_id(prefix: str | None = None) -> str:
        id_counter["value"] += 1
        root = prefix or "cand"
        return f"{root}_{id_counter['value']}"

    monkeypatch.setattr(tasks, "generate_candidates", _fake_generate_candidates)
    monkeypatch.setattr(tasks, "build_candidate_id", _fake_build_candidate_id)

    tasks.run_candidate_generation_job(int(job["id"]))

    updated = orchestrator_db.get_candidate_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["created_count"] == 3
    assert updated["failed_count"] == 0
    assert updated["duplicate_retry_count"] == 0
    assert len(updated["created_candidate_ids"]) == 3
    assert orchestrator_db.count_candidates() == 3


def test_run_candidate_generation_job_completes_with_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_candidate_generation_job(
        role_target="Backend Engineer",
        seniority="senior",
        experience_years=6.0,
        skills=["Python", "FastAPI"],
        location="Remote",
        requested_count=3,
        candidate_id_prefix="cand_partial",
    )

    call_counter = {"value": 0}
    id_counter = {"value": 0}

    async def _flaky_generate_candidates(request, max_resume_chars, **kwargs):  # noqa: ANN001, ARG001
        idx = call_counter["value"]
        call_counter["value"] += 1
        if idx == 1:
            raise generation_mod.GenerationError("OPENAI_RATE_LIMITED", "try later")
        return [
            generation_mod.GeneratedCandidate(
                candidate_name=f"Persona {idx}",
                role_target=request.role_target,
                location=request.location,
                experience_years=6.0,
                skills=["Python", "FastAPI"],
                resume_text=f"Flaky generated resume {idx}",
            )
        ]

    def _fake_build_candidate_id(prefix: str | None = None) -> str:
        id_counter["value"] += 1
        root = prefix or "cand"
        return f"{root}_{id_counter['value']}"

    monkeypatch.setattr(tasks, "generate_candidates", _flaky_generate_candidates)
    monkeypatch.setattr(tasks, "build_candidate_id", _fake_build_candidate_id)

    tasks.run_candidate_generation_job(int(job["id"]))

    updated = orchestrator_db.get_candidate_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "COMPLETED_WITH_ERRORS"
    assert updated["created_count"] == 2
    assert updated["failed_count"] == 1
    assert "1 of 3 fictional resume(s) failed." in str(updated["error"])
    assert orchestrator_db.count_candidates() == 2


def test_run_candidate_generation_job_retries_duplicate_resume(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_candidate_generation_job(
        role_target="ML Engineer",
        seniority="mid",
        experience_years=4.0,
        skills=["Python", "PyTorch"],
        location="Remote",
        requested_count=2,
        candidate_id_prefix="cand_distinct",
    )

    resume_sequence = [
        "Duplicate resume payload",
        "Duplicate resume payload",
        "Unique resume payload after retry",
    ]
    call_counter = {"value": 0}
    id_counter = {"value": 0}

    async def _duplicate_then_unique(request, max_resume_chars, **kwargs):  # noqa: ANN001, ARG001
        idx = min(call_counter["value"], len(resume_sequence) - 1)
        call_counter["value"] += 1
        return [
            generation_mod.GeneratedCandidate(
                candidate_name=f"Persona {idx}",
                role_target=request.role_target,
                location=request.location,
                experience_years=4.0,
                skills=["Python", "PyTorch"],
                resume_text=resume_sequence[idx],
            )
        ]

    def _fake_build_candidate_id(prefix: str | None = None) -> str:
        id_counter["value"] += 1
        root = prefix or "cand"
        return f"{root}_{id_counter['value']}"

    monkeypatch.setattr(tasks, "generate_candidates", _duplicate_then_unique)
    monkeypatch.setattr(tasks, "build_candidate_id", _fake_build_candidate_id)

    tasks.run_candidate_generation_job(int(job["id"]))

    updated = orchestrator_db.get_candidate_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["created_count"] == 2
    assert updated["failed_count"] == 0
    assert updated["duplicate_retry_count"] >= 1
    assert orchestrator_db.count_candidates() == 2


def test_run_candidate_generation_job_retries_near_duplicate_resume(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_candidate_generation_job(
        role_target="Data Analyst",
        seniority="mid",
        experience_years=4.0,
        skills=["SQL", "Python", "A/B Testing"],
        location="Remote",
        requested_count=2,
        candidate_id_prefix="cand_near_distinct",
    )

    resume_sequence = [
        (
            "Data Analyst with 4 years experience in SQL and Python, leading A/B testing, "
            "dashboard automation, and stakeholder reporting."
        ),
        (
            "data analyst with 4 years experience in sql and python; leading a b testing, "
            "dashboard automation and stakeholder reporting!!!"
        ),
        (
            "Analytics Engineer with experimentation ownership, metric design, ETL modeling, "
            "and product instrumentation across growth initiatives."
        ),
    ]
    call_counter = {"value": 0}
    id_counter = {"value": 0}

    async def _near_duplicate_then_unique(request, max_resume_chars, **kwargs):  # noqa: ANN001, ARG001
        idx = min(call_counter["value"], len(resume_sequence) - 1)
        call_counter["value"] += 1
        return [
            generation_mod.GeneratedCandidate(
                candidate_name=f"Persona {idx}",
                role_target=request.role_target,
                location=request.location,
                experience_years=4.0,
                skills=["SQL", "Python", "A/B Testing"],
                resume_text=resume_sequence[idx],
            )
        ]

    def _fake_build_candidate_id(prefix: str | None = None) -> str:
        id_counter["value"] += 1
        root = prefix or "cand"
        return f"{root}_{id_counter['value']}"

    monkeypatch.setattr(tasks, "generate_candidates", _near_duplicate_then_unique)
    monkeypatch.setattr(tasks, "build_candidate_id", _fake_build_candidate_id)

    tasks.run_candidate_generation_job(int(job["id"]))

    updated = orchestrator_db.get_candidate_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["created_count"] == 2
    assert updated["failed_count"] == 0
    assert updated["duplicate_retry_count"] >= 1
    assert orchestrator_db.count_candidates() == 2


def test_run_candidate_generation_job_stops_when_cancelled(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_candidate_generation_job(
        role_target="QA Engineer",
        seniority="mid",
        experience_years=4.0,
        skills=["Testing", "Python"],
        location="Remote",
        requested_count=5,
        candidate_id_prefix="cand_cancelled",
    )

    call_counter = {"value": 0}
    id_counter = {"value": 0}

    async def _generate_then_cancel(request, max_resume_chars, **kwargs):  # noqa: ANN001, ARG001
        idx = call_counter["value"]
        call_counter["value"] += 1
        if idx == 1:
            assert orchestrator_db.cancel_candidate_generation_job(
                int(job["id"]),
                "Cancelled from unit test.",
            ) is True
        return [
            generation_mod.GeneratedCandidate(
                candidate_name=f"Persona {idx}",
                role_target=request.role_target,
                location=request.location,
                experience_years=4.0,
                skills=["Testing", "Python"],
                resume_text=f"Cancellation test resume {idx}",
            )
        ]

    def _fake_build_candidate_id(prefix: str | None = None) -> str:
        id_counter["value"] += 1
        root = prefix or "cand"
        return f"{root}_{id_counter['value']}"

    monkeypatch.setattr(tasks, "generate_candidates", _generate_then_cancel)
    monkeypatch.setattr(tasks, "build_candidate_id", _fake_build_candidate_id)

    tasks.run_candidate_generation_job(int(job["id"]))

    updated = orchestrator_db.get_candidate_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "CANCELLED"
    assert updated["created_count"] == 1
    assert updated["failed_count"] == 0
    assert orchestrator_db.count_candidates() == 1


def test_run_job_generation_job_success(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job_generation_job(
        requested_count=3,
        title_prefix="Fictional",
    )

    generation_counter = {"value": 0}

    async def _fake_generate_job_draft(max_description_chars: int, **kwargs):  # noqa: ARG001
        idx = generation_counter["value"]
        generation_counter["value"] += 1
        return generation_mod.GeneratedJobDraft(
            title=f"Backend Engineer {idx}",
            description=f"Design APIs and pipelines for team {idx}.",
            mandatory_skills=["Python", "FastAPI", f"Skill {idx}"],
            preferred_skills=["Docker", f"Preferred {idx}"],
        )

    async def _fake_post_json(url, payload):  # noqa: ANN001
        return {
            "structured_job_requirements": {
                "mandatory_skills": payload.get("mandatory_skills", []),
                "preferred_skills": payload.get("preferred_skills", []),
            }
        }

    monkeypatch.setattr(tasks, "generate_job_draft", _fake_generate_job_draft)
    monkeypatch.setattr(tasks, "post_json", _fake_post_json)

    tasks.run_job_generation_job(int(job["id"]))

    updated = orchestrator_db.get_job_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["created_count"] == 3
    assert updated["failed_count"] == 0
    assert updated["duplicate_retry_count"] == 0
    assert len(updated["created_job_ids"]) == 3
    assert orchestrator_db.count_jobs() == 3

    created_jobs = orchestrator_db.list_jobs(include_archived=False)
    assert all(str(item["title"]).startswith("Fictional ") for item in created_jobs)


def test_run_job_generation_job_retries_near_duplicate_against_existing_jobs(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    orchestrator_db.create_job(
        title="Fictional Data Analyst",
        description="Analyze product funnels and design dashboards for business teams.",
        mandatory_skills=["SQL", "Python", "A/B Testing"],
        preferred_skills=["Looker", "dbt"],
        structured_requirements={"mandatory_skills": ["SQL", "Python"], "preferred_skills": ["Looker", "dbt"]},
    )

    job = orchestrator_db.create_job_generation_job(
        requested_count=1,
        title_prefix="Fictional",
    )

    generated_jobs = [
        generation_mod.GeneratedJobDraft(
            title="Data Analyst",
            description="Analyze product funnels and design dashboards for business teams.",
            mandatory_skills=["SQL", "Python", "A/B Testing"],
            preferred_skills=["Looker", "dbt"],
        ),
        generation_mod.GeneratedJobDraft(
            title="Platform Reliability Engineer",
            description="Build observability systems, optimize reliability, and improve incident readiness.",
            mandatory_skills=["Go", "SRE", "Observability"],
            preferred_skills=["Kubernetes", "Terraform"],
        ),
    ]
    generation_counter = {"value": 0}

    async def _near_duplicate_then_unique(max_description_chars: int, **kwargs):  # noqa: ARG001
        idx = min(generation_counter["value"], len(generated_jobs) - 1)
        generation_counter["value"] += 1
        return generated_jobs[idx]

    async def _fake_post_json(url, payload):  # noqa: ANN001
        return {
            "structured_job_requirements": {
                "mandatory_skills": payload.get("mandatory_skills", []),
                "preferred_skills": payload.get("preferred_skills", []),
            }
        }

    monkeypatch.setattr(tasks, "generate_job_draft", _near_duplicate_then_unique)
    monkeypatch.setattr(tasks, "post_json", _fake_post_json)

    tasks.run_job_generation_job(int(job["id"]))

    updated = orchestrator_db.get_job_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["created_count"] == 1
    assert updated["failed_count"] == 0
    assert updated["duplicate_retry_count"] >= 1
    assert orchestrator_db.count_jobs() == 2


def test_run_job_generation_job_stops_when_cancelled(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job_generation_job(
        requested_count=5,
        title_prefix="CancelTest",
    )

    call_counter = {"value": 0}

    async def _generate_then_cancel(max_description_chars: int, **kwargs):  # noqa: ARG001
        idx = call_counter["value"]
        call_counter["value"] += 1
        if idx == 1:
            assert orchestrator_db.cancel_job_generation_job(
                int(job["id"]),
                "Cancelled from unit test.",
            ) is True
        return generation_mod.GeneratedJobDraft(
            title=f"Role {idx}",
            description=f"Generated description {idx}",
            mandatory_skills=["SkillA", "SkillB"],
            preferred_skills=["SkillC"],
        )

    async def _fake_post_json(url, payload):  # noqa: ANN001
        return {
            "structured_job_requirements": {
                "mandatory_skills": payload.get("mandatory_skills", []),
                "preferred_skills": payload.get("preferred_skills", []),
            }
        }

    monkeypatch.setattr(tasks, "generate_job_draft", _generate_then_cancel)
    monkeypatch.setattr(tasks, "post_json", _fake_post_json)

    tasks.run_job_generation_job(int(job["id"]))

    updated = orchestrator_db.get_job_generation_job(int(job["id"]))
    assert updated is not None
    assert updated["status"] == "CANCELLED"
    assert updated["created_count"] == 1
    assert updated["failed_count"] == 0
    assert orchestrator_db.count_jobs() == 1
