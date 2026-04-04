"""Tests for retention policies, cleanup hooks, and audit tracking."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from services.orchestrator import db as orchestrator_db
from services.orchestrator import retention as retention_helpers


def _configure(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "retention.db")
    orchestrator_db.init_db()


def _seed_screening(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    job = orchestrator_db.create_job(
        title="Retention Engineer",
        description="Own observability and retention.",
        mandatory_skills=["python"],
        preferred_skills=["sqlite"],
        structured_requirements={"mandatory_skills": ["python"], "preferred_skills": ["sqlite"]},
    )
    orchestrator_db.create_candidate("cand_retention", "text", "Python SQLite")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_retention")
    return job, screening


def test_retention_policy_matrix_exposes_main_artifact_classes(monkeypatch):
    monkeypatch.setenv("ARCHIVED_SCREENING_RETENTION_DAYS", "45")
    monkeypatch.setenv("ARCHIVED_JOB_RETENTION_DAYS", "60")
    monkeypatch.setenv("DELETED_CANDIDATE_RETENTION_DAYS", "90")
    policies = {policy.key: policy for policy in retention_helpers.build_retention_policy_matrix()}

    assert policies["audit_logs.default"].retention_days == 30
    assert policies["screening_timeline_restricted.default"].action == "scrub"
    assert policies["screenings.archived_ttl"].retention_days == 45
    assert policies["jobs.archived_ttl"].retention_days == 60
    assert policies["candidates.deleted_ttl"].retention_days == 90
    assert policies["audit_chain.immutable"].cleanup_supported is False
    assert policies["langgraph_checkpoints.advisory"].artifact_class == "langgraph_checkpoints"


def test_scrub_restricted_timeline_events_preserves_event_and_logs_retention(monkeypatch, tmp_path):
    _, screening = _seed_screening(monkeypatch, tmp_path)
    reference_time = datetime(2026, 3, 1, tzinfo=timezone.utc)
    old_created_at = (reference_time - timedelta(days=31)).isoformat()

    orchestrator_db.append_screening_timeline_event(
        screening_id=screening["id"],
        phase="initial_analysis",
        event_type="agent_assessment",
        payload={"agent": "matching", "reason_codes": ["MATCH_BORDERLINE"]},
        visibility="RESTRICTED",
        raw_ciphertext="encrypted-value",
        created_at=old_created_at,
    )

    affected = orchestrator_db.scrub_expired_restricted_timeline_events(
        30,
        reference_time=reference_time.isoformat(),
    )

    assert affected == 1
    timeline = orchestrator_db.list_screening_timeline_events(screening_id=screening["id"])
    assert timeline[0]["raw_ciphertext"] is None
    assert timeline[0]["reason_codes"] == ["MATCH_BORDERLINE"]

    retention_run = orchestrator_db.list_retention_runs(limit=1)[0]
    assert retention_run["artifact_class"] == "screening_timeline_restricted"
    assert retention_run["action"] == "scrub"
    assert retention_run["affected_count"] == 1

    audit_events = orchestrator_db.list_audit_chain_events(event_types=["RETENTION_POLICY_APPLIED"], limit=1)
    assert audit_events[0]["payload"]["artifact_class"] == "screening_timeline_restricted"
    assert audit_events[0]["payload"]["action"] == "scrub"


def test_purge_archived_screenings_cascades_related_artifacts(monkeypatch, tmp_path):
    job, screening = _seed_screening(monkeypatch, tmp_path)
    screening_result = {
        "candidate_id": "cand_retention",
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 51.0,
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    orchestrator_db.set_screening_job_result(
        screening["id"],
        {"screening_result": screening_result},
        trace_id="trace-retention-screening",
    )
    review = orchestrator_db.create_review_case_if_needed(screening["id"], screening_result)
    assert review is not None
    orchestrator_db.append_screening_timeline_event(
        screening_id=screening["id"],
        phase="pipeline",
        event_type="stage_marker",
        payload={"stage": "matching"},
    )
    orchestrator_db.create_recommendation_package(
        package_id="pkg-retention-screening",
        review_id=int(review["id"]),
        screening_id=int(screening["id"]),
        job_id=int(job["id"]),
        candidate_id="cand_retention",
        sse_version="2.0.0",
        package={"package_id": "pkg-retention-screening", "timeline_events": []},
        verification_status="TRUSTED",
        verification_errors=[],
    )
    assert orchestrator_db.archive_screening_job(int(screening["id"])) is True

    reference_time = datetime(2026, 3, 1, tzinfo=timezone.utc)
    old_archived_at = (reference_time - timedelta(days=45)).isoformat()
    with sqlite3.connect(orchestrator_db.DB_PATH) as conn:
        conn.execute(
            "UPDATE screening_jobs SET archived_at = ? WHERE id = ?",
            (old_archived_at, int(screening["id"])),
        )
        conn.commit()

    affected = orchestrator_db.purge_archived_screening_jobs(
        30,
        reference_time=reference_time.isoformat(),
    )

    assert affected == 1
    assert orchestrator_db.get_screening_job(int(screening["id"]), include_archived=True) is None
    assert orchestrator_db.get_recommendation_package_by_review_id(int(review["id"])) is None
    assert orchestrator_db.list_screening_timeline_events(screening_id=int(screening["id"])) == []
    assert orchestrator_db.count_reviews(status="OPEN") == 0

    retention_run = orchestrator_db.list_retention_runs(limit=1)[0]
    assert retention_run["artifact_class"] == "screenings"
    assert retention_run["action"] == "purge"
    assert retention_run["details"]["screening_ids"] == [int(screening["id"])]


def test_manual_archive_and_purge_actions_are_written_to_audit_chain(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    job = orchestrator_db.create_job(
        title="Ops Job",
        description="Needs retention logging.",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_manual_retention", "text", "Resume")

    assert orchestrator_db.archive_job(int(job["id"])) is True
    assert orchestrator_db.purge_job(int(job["id"])) is True
    assert orchestrator_db.archive_candidate("cand_manual_retention") is True
    assert orchestrator_db.purge_candidate("cand_manual_retention") is True

    archived = orchestrator_db.list_audit_chain_events(event_types=["RETENTION_ENTITY_ARCHIVED"], limit=10)
    purged = orchestrator_db.list_audit_chain_events(event_types=["RETENTION_ENTITY_PURGED"], limit=10)

    assert len(archived) >= 2
    assert len(purged) >= 2
    assert {event["payload"]["artifact_class"] for event in archived} == {"jobs", "candidates"}
    assert {event["payload"]["artifact_class"] for event in purged} == {"jobs", "candidates"}


def test_apply_configured_retention_policies_runs_enabled_cleanup(monkeypatch):
    monkeypatch.setenv("ARCHIVED_SCREENING_RETENTION_DAYS", "45")
    monkeypatch.setenv("ARCHIVED_JOB_RETENTION_DAYS", "60")
    monkeypatch.setenv("DELETED_CANDIDATE_RETENTION_DAYS", "90")

    calls: list[tuple[str, str | None]] = []

    def _runner_factory(policy_key: str, affected_count: int):
        def _runner(policy, reference_time):
            calls.append((policy.key, reference_time))
            assert policy.key == policy_key
            return affected_count

        return _runner

    monkeypatch.setattr(
        retention_helpers,
        "_POLICY_RUNNERS",
        {
            "audit_logs.default": _runner_factory("audit_logs.default", 1),
            "screening_timeline_restricted.default": _runner_factory(
                "screening_timeline_restricted.default",
                2,
            ),
            "screenings.archived_ttl": _runner_factory("screenings.archived_ttl", 3),
            "jobs.archived_ttl": _runner_factory("jobs.archived_ttl", 4),
            "candidates.deleted_ttl": _runner_factory("candidates.deleted_ttl", 5),
        },
    )

    results = retention_helpers.apply_configured_retention_policies(
        reference_time="2026-03-01T00:00:00+00:00"
    )

    assert results == {
        "audit_logs.default": 1,
        "screening_timeline_restricted.default": 2,
        "screenings.archived_ttl": 3,
        "jobs.archived_ttl": 4,
        "candidates.deleted_ttl": 5,
    }
    assert calls == [
        ("audit_logs.default", "2026-03-01T00:00:00+00:00"),
        ("screening_timeline_restricted.default", "2026-03-01T00:00:00+00:00"),
        ("screenings.archived_ttl", "2026-03-01T00:00:00+00:00"),
        ("jobs.archived_ttl", "2026-03-01T00:00:00+00:00"),
        ("candidates.deleted_ttl", "2026-03-01T00:00:00+00:00"),
    ]
