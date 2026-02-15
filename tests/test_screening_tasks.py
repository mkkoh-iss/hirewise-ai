"""Tests for screening job task execution."""
from __future__ import annotations

from typing import Any, Dict

import pytest

from services.orchestrator import db as orchestrator_db
import services.orchestrator.tasks as tasks


@pytest.mark.asyncio
async def _dummy_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if url.endswith(":8001/run"):
        return {"structured_job_requirements": {"mandatory_skills": [], "preferred_skills": []}}
    if url.endswith(":8002/run"):
        return {"candidate_profile": {"candidate_id": payload.get("candidate_id", "c1")}}
    if url.endswith(":8003/run"):
        return {"matching_score": {"score": 80.0, "matched_skills": {}, "evidence": []}}
    if url.endswith(":8004/run"):
        return {"fairness_audit": {"bias_detected": False, "recommendation": "ACCEPT"}}
    if url.endswith(":8005/run"):
        return {"explanation": {"summary": "ok", "key_points": [], "evidence_citations": []}}
    if url.endswith(":8006/run"):
        return {"escalation_decision": {"action": "ACCEPT"}}
    return {}


@pytest.mark.asyncio
async def _dummy_post_json_escalate(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if url.endswith(":8001/run"):
        return {"structured_job_requirements": {"mandatory_skills": [], "preferred_skills": []}}
    if url.endswith(":8002/run"):
        return {"candidate_profile": {"candidate_id": payload.get("candidate_id", "c1")}}
    if url.endswith(":8003/run"):
        return {"matching_score": {"score": 65.0, "matched_skills": {}, "evidence": []}}
    if url.endswith(":8004/run"):
        return {"fairness_audit": {"bias_detected": False, "recommendation": "ESCALATE", "flags": []}}
    if url.endswith(":8005/run"):
        return {"explanation": {"summary": "borderline", "key_points": [], "evidence_citations": []}}
    if url.endswith(":8006/run"):
        return {"escalation_decision": {"action": "ESCALATE"}}
    return {}


def test_run_screening_job_success(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_task", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_task")

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["result"]["screening_result"]["action"] == "ACCEPT"
    assert orchestrator_db.get_review_by_screening_id(screening["id"]) is None


def test_run_screening_job_creates_review_on_escalate(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_escalate", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_escalate")

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json_escalate)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])
    review = orchestrator_db.get_review_by_screening_id(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert updated["result"]["screening_result"]["action"] == "ESCALATE"
    assert review is not None
    assert review["status"] == "OPEN"
    assert review["ai_action"] == "ESCALATE"


def test_run_screening_job_stage_persistence_failures_do_not_fail_screening(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_stage_flaky", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_stage_flaky")

    stage_calls: list[str] = []

    def _flaky_stage_update(screening_id: int, stage: str) -> None:
        stage_calls.append(stage)
        if stage == "matching":
            raise RuntimeError("stage update failed")

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    monkeypatch.setattr(tasks, "update_screening_job_stage", _flaky_stage_update)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])

    assert updated is not None
    assert updated["status"] == "SUCCEEDED"
    assert "matching" in stage_calls


def test_run_screening_job_fails_when_joined_context_has_missing_candidate(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Title",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_deleted", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_deleted")
    assert orchestrator_db.soft_delete_candidate("cand_deleted") is True

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)

    tasks.run_screening_job(screening["id"])
    updated = orchestrator_db.get_screening_job(screening["id"])

    assert updated is not None
    assert updated["status"] == "FAILED"
    assert updated["error"] == "Job or candidate not found."


def test_run_screening_job_skips_archived_screening(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Archived Screening Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_archived_screening", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_archived_screening")
    assert orchestrator_db.archive_screening_job(screening["id"]) is True

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    tasks.run_screening_job(screening["id"])

    archived = orchestrator_db.get_screening_job(screening["id"], include_archived=True)
    assert archived is not None
    assert archived["status"] == "QUEUED"
    assert archived["result"] is None


def test_run_screening_job_fails_when_job_is_archived(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator_db, "DB_PATH", tmp_path / "test.db")
    orchestrator_db.init_db()

    job = orchestrator_db.create_job(
        title="Archived Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate("cand_archived_job", "text", "Python dev")
    screening = orchestrator_db.create_screening_job(job["id"], "cand_archived_job")
    assert orchestrator_db.archive_job(job["id"]) is True

    monkeypatch.setattr(tasks, "post_json", _dummy_post_json)
    tasks.run_screening_job(screening["id"])

    updated = orchestrator_db.get_screening_job(screening["id"])
    assert updated is not None
    assert updated["status"] == "FAILED"
    assert updated["error"] == "Job or candidate not found."
