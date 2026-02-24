"""Tests for review queue persistence helpers."""
from __future__ import annotations

from services.orchestrator import db as orchestrator_db


def _seed_screening(tmp_path, candidate_id: str = "cand_review_db", job_title: str = "Review DB Job"):
    orchestrator_db.DB_PATH = tmp_path / "test.db"
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title=job_title,
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate(candidate_id, "text", "Resume text")
    screening = orchestrator_db.create_screening_job(job["id"], candidate_id)
    return job, screening


def _seed_open_review(tmp_path, candidate_id: str = "cand_review_label"):
    job, screening = _seed_screening(tmp_path, candidate_id=candidate_id, job_title="Review Label Job")
    result = {
        "candidate_id": candidate_id,
        "job_id": str(job["id"]),
        "action": "ESCALATE",
        "score": 52.0,
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    review = orchestrator_db.create_review_case_if_needed(screening["id"], result)
    assert review is not None
    return job, screening, review


def test_create_review_case_only_for_escalate(tmp_path):
    job, screening = _seed_screening(tmp_path, candidate_id="cand_no_review")
    accept_result = {
        "candidate_id": "cand_no_review",
        "job_id": str(job["id"]),
        "action": "ACCEPT",
        "score": 90.0,
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": False,
    }
    no_review = orchestrator_db.create_review_case_if_needed(screening["id"], accept_result)
    assert no_review is None

    _, screening_escalate = _seed_screening(tmp_path, candidate_id="cand_with_review", job_title="Review DB Job 2")
    escalate_result = {
        "candidate_id": "cand_with_review",
        "job_id": "2",
        "action": "ESCALATE",
        "score": 68.5,
        "reasoning_trace": {
            "fairness_review": {
                "fairness_audit": {
                    "flags": ["Potential reference to protected criterion: age"],
                }
            }
        },
        "should_escalate": True,
    }
    review = orchestrator_db.create_review_case_if_needed(screening_escalate["id"], escalate_result)
    assert review is not None
    assert review["status"] == "OPEN"
    assert review["ai_action"] == "ESCALATE"
    assert review["fairness_flags"] == ["Potential reference to protected criterion: age"]
    assert orchestrator_db.count_reviews(status="OPEN") == 1


def test_resolve_review_case_atomic_transition(tmp_path):
    _, screening = _seed_screening(tmp_path, candidate_id="cand_atomic")
    escalate_result = {
        "candidate_id": "cand_atomic",
        "job_id": "1",
        "action": "ESCALATE",
        "score": 62.0,
        "reasoning_trace": {"fairness_review": {"fairness_audit": {"flags": []}}},
        "should_escalate": True,
    }
    review = orchestrator_db.create_review_case_if_needed(screening["id"], escalate_result)
    assert review is not None

    resolved = orchestrator_db.resolve_review_case(
        review_id=review["id"],
        reviewer_action="ACCEPT",
        reviewer_notes="Approved after manual review.",
        reviewer_id="reviewer_atomic",
    )
    assert resolved is not None
    assert resolved["status"] == "RESOLVED"
    assert resolved["reviewer_action"] == "ACCEPT"

    second = orchestrator_db.resolve_review_case(
        review_id=review["id"],
        reviewer_action="REJECT",
        reviewer_notes="Second attempt",
        reviewer_id="reviewer_atomic_2",
    )
    assert second is None


def test_review_requirement_label_upsert_and_list(tmp_path):
    _, _, review = _seed_open_review(tmp_path, candidate_id="cand_label_upsert")

    first = orchestrator_db.upsert_review_requirement_label(
        review_id=int(review["id"]),
        requirement_skill="snowflake",
        label="TRAINABLE_GAP",
        note="Can be learned quickly with onboarding.",
        actor_user_id=1,
    )
    second = orchestrator_db.upsert_review_requirement_label(
        review_id=int(review["id"]),
        requirement_skill="snowflake",
        label="TRUE_BLOCKER",
        note="Required on day one for this role.",
        actor_user_id=2,
    )

    assert first["id"] == second["id"]
    assert second["label"] == "TRUE_BLOCKER"
    assert second["actor_user_id"] == 2

    items = orchestrator_db.list_review_requirement_labels(int(review["id"]))
    assert len(items) == 1
    assert items[0]["requirement_skill"] == "snowflake"
    assert items[0]["label"] == "TRUE_BLOCKER"

    grouped = orchestrator_db.list_review_requirement_labels_by_review_ids([int(review["id"])])
    assert int(review["id"]) in grouped
    assert len(grouped[int(review["id"])]) == 1


def test_purge_screening_job_removes_requirement_labels(tmp_path):
    _, screening, review = _seed_open_review(tmp_path, candidate_id="cand_label_purge")
    orchestrator_db.upsert_review_requirement_label(
        review_id=int(review["id"]),
        requirement_skill="python",
        label="NOISE",
        note="Parsing artifact, not a blocker.",
        actor_user_id=1,
    )

    assert orchestrator_db.list_review_requirement_labels(int(review["id"]))
    deleted = orchestrator_db.purge_screening_job(int(screening["id"]))
    assert deleted is True
    assert orchestrator_db.list_review_requirement_labels(int(review["id"])) == []
