from __future__ import annotations

import services.orchestrator.app as orchestrator_app


def _screening_row(*, trust_payload, fairness_flags):
    return {
        "result": {
            "screening_result": {
                "candidate_id": "cand-1",
                "job_id": "1",
                "action": "ESCALATE",
                "score": 50.0,
                "explanation": "x",
                "should_escalate": True,
                "reasoning_trace": {
                    "recommendation_trust": trust_payload,
                    "fairness_review": {
                        "fairness_audit": {
                            "flags": fairness_flags,
                            "bias_detected": bool(fairness_flags),
                        }
                    },
                },
            }
        }
    }


def test_build_deliberation_rollout_summary_reports_hold(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "DELIBERATION_CUTOVER_MIN_SAMPLES", 2)
    monkeypatch.setattr(orchestrator_app, "DELIBERATION_CUTOVER_MAX_CRITICAL_MISMATCH_RATE", 0.6)
    monkeypatch.setattr(orchestrator_app, "DELIBERATION_CUTOVER_REQUIRE_NO_FAIRNESS_REGRESSION", True)
    monkeypatch.setattr(orchestrator_app, "DELIBERATION_V2_FAILURE_ALERT_RATE", 0.7)
    monkeypatch.setattr(orchestrator_app, "DELIBERATION_STREAM_LAG_ALERT_SECS", 10.0)
    monkeypatch.setattr(orchestrator_app, "TIMELINE_WRITE_RETRY_ALERT_THRESHOLD", 1)

    rows = [
        _screening_row(
            trust_payload={
                "primary_engine": "v2",
                "trusted": False,
                "shadow_comparison": {
                    "enabled": True,
                    "primary_action": "ACCEPT",
                    "shadow_action": "REJECT",
                    "critical_mismatch": True,
                },
            },
            fairness_flags=["possible bias"],
        ),
        _screening_row(
            trust_payload={
                "primary_engine": "v2",
                "trusted": True,
                "shadow_comparison": {
                    "enabled": True,
                    "primary_action": "ESCALATE",
                    "shadow_action": "ESCALATE",
                    "critical_mismatch": False,
                },
            },
            fairness_flags=[],
        ),
    ]
    alerts = [
        {"event_type": "DELIBERATION_STREAM_LAG", "payload": {"lag_seconds": 14.2}},
        {"event_type": "TIMELINE_WRITE_RETRIED", "payload": {"write_retries": 2}},
    ]

    monkeypatch.setattr(orchestrator_app, "list_screening_results_since", lambda since_created_at: rows)
    monkeypatch.setattr(
        orchestrator_app,
        "list_audit_chain_events",
        lambda **kwargs: alerts,
    )

    summary = orchestrator_app._build_deliberation_release_summary()

    assert summary["status"] == "HOLD"
    assert summary["sample_count"] == 2
    assert summary["critical_mismatch_count"] == 1
    assert summary["fairness_regression_count"] == 1
    assert summary["v2_total"] == 2
    assert summary["v2_fail_count"] == 1
    assert summary["release_guardrails"]["sample_gate"]["actual"] == 2
    assert summary["cutover_gates"]["fairness_gate"]["passed"] is False
    assert summary["alerts"]["counts"]["stream_lag"] == 1
    assert summary["alerts"]["counts"]["timeline_write_retry"] == 1
    assert summary["alerts"]["max_stream_lag_seconds"] == 14.2


def test_build_deliberation_rollout_summary_reports_ready(monkeypatch):
    monkeypatch.setattr(orchestrator_app, "DELIBERATION_CUTOVER_MIN_SAMPLES", 2)
    monkeypatch.setattr(orchestrator_app, "DELIBERATION_CUTOVER_MAX_CRITICAL_MISMATCH_RATE", 0.6)
    monkeypatch.setattr(orchestrator_app, "DELIBERATION_CUTOVER_REQUIRE_NO_FAIRNESS_REGRESSION", True)
    monkeypatch.setattr(orchestrator_app, "DELIBERATION_V2_FAILURE_ALERT_RATE", 0.8)

    rows = [
        _screening_row(
            trust_payload={
                "primary_engine": "v2",
                "trusted": True,
                "shadow_comparison": {
                    "enabled": True,
                    "primary_action": "ESCALATE",
                    "shadow_action": "ESCALATE",
                    "critical_mismatch": False,
                },
            },
            fairness_flags=[],
        ),
        _screening_row(
            trust_payload={
                "primary_engine": "v2",
                "trusted": True,
                "shadow_comparison": {
                    "enabled": True,
                    "primary_action": "ACCEPT",
                    "shadow_action": "ESCALATE",
                    "critical_mismatch": True,
                },
            },
            fairness_flags=[],
        ),
    ]

    monkeypatch.setattr(orchestrator_app, "list_screening_results_since", lambda since_created_at: rows)
    monkeypatch.setattr(orchestrator_app, "list_audit_chain_events", lambda **kwargs: [])

    summary = orchestrator_app._build_deliberation_release_summary()

    assert summary["status"] == "READY"
    assert summary["sample_count"] == 2
    assert summary["critical_mismatch_count"] == 1
    assert summary["fairness_regression_count"] == 0
    assert summary["release_guardrails"]["sample_gate"]["passed"] is True
    assert summary["release_guardrails"]["mismatch_gate"]["passed"] is True
    assert summary["release_guardrails"]["fairness_gate"]["passed"] is True
    assert summary["release_guardrails"]["v2_failure_gate"]["passed"] is True
