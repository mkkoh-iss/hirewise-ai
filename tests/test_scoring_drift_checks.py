"""Tests for weekly scoring drift checks."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from services.orchestrator import db as orchestrator_db
from scripts.run_scoring_drift_checks import DRIFT_SCOPE, run_drift_check


def _set_screening_created_at(screening_id: int, created_at: str) -> None:
    with orchestrator_db._connect() as conn:
        conn.execute(
            "UPDATE screening_jobs SET created_at = ?, finished_at = ? WHERE id = ?",
            (created_at, created_at, int(screening_id)),
        )
        conn.commit()


def _seed_scored_screening(
    *,
    db_path: Path,
    candidate_id: str,
    action: str,
    score: float,
    created_at: datetime,
    fairness_flags: list[str] | None = None,
) -> int:
    fairness_flags = fairness_flags or []
    orchestrator_db.DB_PATH = db_path
    orchestrator_db.init_db()
    job = orchestrator_db.create_job(
        title="Drift Check Job",
        description="Desc",
        mandatory_skills=[],
        preferred_skills=[],
        structured_requirements={"mandatory_skills": [], "preferred_skills": []},
    )
    orchestrator_db.create_candidate(candidate_id, "text", f"Resume for {candidate_id}")
    screening = orchestrator_db.create_screening_job(int(job["id"]), candidate_id)
    screening_result = {
        "candidate_id": candidate_id,
        "job_id": str(job["id"]),
        "action": action,
        "score": float(score),
        "explanation": "drift-check-seed",
        "reasoning_trace": {
            "fairness_review": {
                "fairness_audit": {
                    "flags": list(fairness_flags),
                }
            }
        },
        "should_escalate": action == "ESCALATE",
    }
    orchestrator_db.set_screening_job_result(
        int(screening["id"]),
        {"screening_result": screening_result},
        trace_id=f"drift-{candidate_id}",
    )
    _set_screening_created_at(int(screening["id"]), created_at.astimezone(timezone.utc).isoformat())
    return int(screening["id"])


def _seed_recent_and_baseline_rows(db_path: Path) -> None:
    now = datetime.now(timezone.utc)
    # Baseline: stronger acceptance profile, low escalation.
    _seed_scored_screening(
        db_path=db_path,
        candidate_id="cand_baseline_1",
        action="ACCEPT",
        score=84.0,
        created_at=now - timedelta(days=15),
    )
    _seed_scored_screening(
        db_path=db_path,
        candidate_id="cand_baseline_2",
        action="ACCEPT",
        score=79.0,
        created_at=now - timedelta(days=16),
    )
    _seed_scored_screening(
        db_path=db_path,
        candidate_id="cand_baseline_3",
        action="ESCALATE",
        score=62.0,
        created_at=now - timedelta(days=17),
    )

    # Recent: unhealthy escalation-heavy behavior.
    _seed_scored_screening(
        db_path=db_path,
        candidate_id="cand_recent_1",
        action="ESCALATE",
        score=53.0,
        created_at=now - timedelta(days=1),
        fairness_flags=["manual_review_required"],
    )
    _seed_scored_screening(
        db_path=db_path,
        candidate_id="cand_recent_2",
        action="ESCALATE",
        score=49.0,
        created_at=now - timedelta(days=2),
    )
    _seed_scored_screening(
        db_path=db_path,
        candidate_id="cand_recent_3",
        action="ESCALATE",
        score=51.0,
        created_at=now - timedelta(days=3),
    )


def test_run_drift_check_dry_run_detects_breach_without_creating_incident(tmp_path):
    db_path = tmp_path / "drift.db"
    _seed_recent_and_baseline_rows(db_path)

    result = run_drift_check(
        db_path=db_path,
        recent_days=7,
        baseline_days=35,
        min_sample_size=3,
        acceptance_rate_min=0.10,
        acceptance_drop_max=0.20,
        non_accept_rate_max=0.90,
        escalation_rate_max=0.70,
        median_score_drop_max=8.0,
        fairness_flag_rate_max=0.70,
        dry_run=True,
    )

    assert result["status"] == "BREACHED"
    assert "ACCEPTANCE_RATE_BELOW_MINIMUM" in result["triggered_rules"]
    assert "NON_ACCEPT_RATE_ABOVE_MAX" in result["triggered_rules"]
    assert "ESCALATION_RATE_ABOVE_MAX" in result["triggered_rules"]
    assert result["calibration"]["method"] == "confidence_to_acceptance_proxy_from_ai_actions"
    assert isinstance(result["calibration"]["recent_confidence_bins"], list)
    assert result["incident_created"] is None
    assert result["enforcement"]["enabled"] is False
    assert orchestrator_db.list_policy_guardrail_incidents(scope_key=DRIFT_SCOPE, limit=10) == []


def test_run_drift_check_creates_and_resolves_incidents(tmp_path):
    db_path = tmp_path / "drift_resolve.db"
    _seed_recent_and_baseline_rows(db_path)

    breached = run_drift_check(
        db_path=db_path,
        recent_days=7,
        baseline_days=35,
        min_sample_size=3,
        acceptance_rate_min=0.10,
        acceptance_drop_max=0.20,
        non_accept_rate_max=0.90,
        escalation_rate_max=0.70,
        median_score_drop_max=8.0,
        fairness_flag_rate_max=0.70,
        dry_run=False,
    )
    assert breached["status"] == "BREACHED"
    assert breached["incident_created"] is not None
    assert breached["resolved_incidents"] == 0
    open_incidents = orchestrator_db.list_policy_guardrail_incidents(scope_key=DRIFT_SCOPE, status="OPEN", limit=10)
    assert len(open_incidents) == 1

    recovered = run_drift_check(
        db_path=db_path,
        recent_days=7,
        baseline_days=35,
        min_sample_size=1,
        acceptance_rate_min=0.0,
        acceptance_drop_max=1.0,
        non_accept_rate_max=1.0,
        escalation_rate_max=1.0,
        median_score_drop_max=100.0,
        fairness_flag_rate_max=1.0,
        dry_run=False,
    )
    assert recovered["status"] == "HEALTHY"
    assert recovered["resolved_incidents"] >= 1
    assert orchestrator_db.list_policy_guardrail_incidents(scope_key=DRIFT_SCOPE, status="OPEN", limit=10) == []


def test_run_drift_check_enforce_mode_persists_enforced_state(tmp_path):
    db_path = tmp_path / "drift_enforce.db"
    _seed_recent_and_baseline_rows(db_path)

    result = run_drift_check(
        db_path=db_path,
        recent_days=7,
        baseline_days=35,
        min_sample_size=3,
        acceptance_rate_min=0.10,
        acceptance_drop_max=0.20,
        non_accept_rate_max=0.90,
        escalation_rate_max=0.70,
        median_score_drop_max=8.0,
        fairness_flag_rate_max=0.70,
        dry_run=False,
        enforce=True,
    )

    assert result["status"] == "BREACHED"
    assert result["enforcement"]["enabled"] is True
    assert result["enforcement"]["mode"] == "ESCALATION_ONLY"
    state = orchestrator_db.get_policy_guardrail_state(DRIFT_SCOPE)
    assert state is not None
    assert state["status"] == "BREACHED_ENFORCED"
    assert "ENFORCE_ESCALATION_ONLY_MODE" in state["triggered_rules"]
