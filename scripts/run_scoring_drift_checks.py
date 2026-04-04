#!/usr/bin/env python3
"""Weekly scoring drift checks with incident auto-creation."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any, Dict

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.orchestrator import db as orchestrator_db

DRIFT_SCOPE = "WEEKLY_DRIFT"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_score_100(score: Any) -> float:
    if not isinstance(score, (int, float)):
        return 0.0
    value = float(score)
    if 0.0 <= value <= 1.0:
        value *= 100.0
    if value < 0.0:
        return 0.0
    if value > 100.0:
        return 100.0
    return value


def _normalize_action(action: Any) -> str:
    normalized = str(action or "").strip().upper()
    if normalized in {"ACCEPT", "REJECT", "ESCALATE"}:
        return normalized
    return "ESCALATE"


def _normalize_confidence(value: Any) -> float | None:
    if not isinstance(value, (int, float)):
        return None
    normalized = float(value)
    if normalized > 1.0:
        normalized = normalized / 100.0
    return max(0.0, min(1.0, normalized))


def _extract_screening_payload(item: Dict[str, Any]) -> Dict[str, Any]:
    result = item.get("result")
    if not isinstance(result, dict):
        return {}
    nested = result.get("screening_result")
    if isinstance(nested, dict):
        return nested
    return result


def _extract_matching_confidence(screening_result: Dict[str, Any]) -> float | None:
    trace = screening_result.get("reasoning_trace")
    if not isinstance(trace, dict):
        return None
    matching_node = trace.get("candidate_matching")
    if not isinstance(matching_node, dict):
        return None
    matching_score = matching_node.get("matching_score")
    if not isinstance(matching_score, dict):
        return None
    confidence = _normalize_confidence(matching_score.get("evidence_confidence"))
    if confidence is not None:
        return confidence
    return _normalize_confidence(matching_score.get("confidence"))


def _extract_fairness_flag_count(screening_result: Dict[str, Any]) -> int:
    trace = screening_result.get("reasoning_trace")
    if not isinstance(trace, dict):
        return 0
    fairness_review = trace.get("fairness_review")
    if not isinstance(fairness_review, dict):
        return 0
    fairness_audit = fairness_review.get("fairness_audit")
    if not isinstance(fairness_audit, dict):
        return 0
    flags = fairness_audit.get("flags")
    if not isinstance(flags, list):
        return 0
    return len([str(item).strip() for item in flags if str(item).strip()])


@dataclass(frozen=True)
class DriftMetrics:
    sample_size: int
    acceptance_rate: float
    rejection_rate: float
    escalation_rate: float
    median_score: float
    fairness_flag_rate: float
    action_counts: Dict[str, int]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "sample_size": self.sample_size,
            "acceptance_rate": self.acceptance_rate,
            "rejection_rate": self.rejection_rate,
            "escalation_rate": self.escalation_rate,
            "median_score": self.median_score,
            "fairness_flag_rate": self.fairness_flag_rate,
            "action_counts": dict(self.action_counts),
        }


def _confidence_reliability_bins(items: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
    boundaries = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
    bins: list[Dict[str, Any]] = []
    for lower, upper in zip(boundaries[:-1], boundaries[1:]):
        bins.append(
            {
                "range": f"{lower:.1f}-{upper:.1f}",
                "lower_bound": lower,
                "upper_bound": upper,
                "sample_size": 0,
                "accept_count": 0,
                "non_accept_count": 0,
                "accept_rate_proxy": 0.0,
            }
        )

    for item in items:
        screening_result = _extract_screening_payload(item)
        if not screening_result:
            continue
        confidence = _extract_matching_confidence(screening_result)
        if confidence is None:
            continue

        index = len(bins) - 1
        for idx, bucket in enumerate(bins):
            upper = float(bucket["upper_bound"])
            if confidence < upper or idx == len(bins) - 1:
                index = idx
                break
        target = bins[index]
        target["sample_size"] = int(target["sample_size"]) + 1
        action = _normalize_action(screening_result.get("action"))
        if action == "ACCEPT":
            target["accept_count"] = int(target["accept_count"]) + 1
        else:
            target["non_accept_count"] = int(target["non_accept_count"]) + 1

    for bucket in bins:
        sample_size = int(bucket["sample_size"])
        if sample_size > 0:
            bucket["accept_rate_proxy"] = float(bucket["accept_count"]) / float(sample_size)
        else:
            bucket["accept_rate_proxy"] = 0.0
    return bins


def _compute_metrics(items: list[Dict[str, Any]]) -> DriftMetrics:
    action_counts = {"ACCEPT": 0, "REJECT": 0, "ESCALATE": 0}
    scores: list[float] = []
    flagged = 0
    for item in items:
        screening_result = _extract_screening_payload(item)
        if not screening_result:
            continue
        action = _normalize_action(screening_result.get("action"))
        action_counts[action] += 1
        scores.append(_normalize_score_100(screening_result.get("score")))
        if _extract_fairness_flag_count(screening_result) > 0:
            flagged += 1
    sample_size = int(sum(action_counts.values()))
    if sample_size <= 0:
        return DriftMetrics(
            sample_size=0,
            acceptance_rate=0.0,
            rejection_rate=0.0,
            escalation_rate=0.0,
            median_score=0.0,
            fairness_flag_rate=0.0,
            action_counts=action_counts,
        )
    return DriftMetrics(
        sample_size=sample_size,
        acceptance_rate=action_counts["ACCEPT"] / float(sample_size),
        rejection_rate=action_counts["REJECT"] / float(sample_size),
        escalation_rate=action_counts["ESCALATE"] / float(sample_size),
        median_score=float(median(scores)) if scores else 0.0,
        fairness_flag_rate=flagged / float(sample_size),
        action_counts=action_counts,
    )


def _parse_iso(raw: str) -> datetime:
    value = str(raw or "").strip()
    if not value:
        return datetime.fromtimestamp(0, tz=timezone.utc)
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _select_baseline_rows(items: list[Dict[str, Any]], *, recent_since: datetime) -> list[Dict[str, Any]]:
    selected: list[Dict[str, Any]] = []
    for item in items:
        created_at = _parse_iso(str(item.get("created_at") or ""))
        if created_at < recent_since:
            selected.append(item)
    return selected


def _policy_hash(config: Dict[str, Any]) -> str:
    encoded = json.dumps(config, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _evaluate_rules(
    *,
    recent: DriftMetrics,
    baseline: DriftMetrics,
    min_sample_size: int,
    acceptance_rate_min: float,
    acceptance_drop_max: float,
    non_accept_rate_max: float,
    escalation_rate_max: float,
    median_score_drop_max: float,
    fairness_flag_rate_max: float,
) -> list[str]:
    rules: list[str] = []
    if recent.sample_size < int(min_sample_size):
        rules.append("RECENT_SAMPLE_BELOW_MINIMUM")
        return rules

    non_accept_rate = 1.0 - float(recent.acceptance_rate)
    if recent.acceptance_rate < float(acceptance_rate_min):
        rules.append("ACCEPTANCE_RATE_BELOW_MINIMUM")
    if non_accept_rate > float(non_accept_rate_max):
        rules.append("NON_ACCEPT_RATE_ABOVE_MAX")
    if recent.escalation_rate > float(escalation_rate_max):
        rules.append("ESCALATION_RATE_ABOVE_MAX")
    if recent.fairness_flag_rate > float(fairness_flag_rate_max):
        rules.append("FAIRNESS_FLAG_RATE_ABOVE_MAX")
    if baseline.sample_size >= int(min_sample_size):
        acceptance_drop = baseline.acceptance_rate - recent.acceptance_rate
        median_score_drop = baseline.median_score - recent.median_score
        if acceptance_drop > float(acceptance_drop_max):
            rules.append("ACCEPTANCE_RATE_DROP_BEYOND_THRESHOLD")
        if median_score_drop > float(median_score_drop_max):
            rules.append("MEDIAN_SCORE_DROP_BEYOND_THRESHOLD")
    return rules


def run_drift_check(
    *,
    db_path: Path,
    recent_days: int,
    baseline_days: int,
    min_sample_size: int,
    acceptance_rate_min: float,
    acceptance_drop_max: float,
    non_accept_rate_max: float,
    escalation_rate_max: float,
    median_score_drop_max: float,
    fairness_flag_rate_max: float,
    dry_run: bool,
    enforce: bool = False,
) -> Dict[str, Any]:
    orchestrator_db.DB_PATH = db_path
    orchestrator_db.init_db()

    now = _utc_now()
    recent_since = now - timedelta(days=int(recent_days))
    baseline_since = now - timedelta(days=int(max(recent_days + 1, baseline_days)))

    recent_rows = orchestrator_db.list_screening_results_since(since_created_at=recent_since.isoformat())
    baseline_window_rows = orchestrator_db.list_screening_results_since(since_created_at=baseline_since.isoformat())
    baseline_rows = _select_baseline_rows(baseline_window_rows, recent_since=recent_since)

    recent_metrics = _compute_metrics(recent_rows)
    baseline_metrics = _compute_metrics(baseline_rows)
    confidence_bins_recent = _confidence_reliability_bins(recent_rows)
    confidence_bins_baseline = _confidence_reliability_bins(baseline_rows)
    triggered_rules = _evaluate_rules(
        recent=recent_metrics,
        baseline=baseline_metrics,
        min_sample_size=min_sample_size,
        acceptance_rate_min=acceptance_rate_min,
        acceptance_drop_max=acceptance_drop_max,
        non_accept_rate_max=non_accept_rate_max,
        escalation_rate_max=escalation_rate_max,
        median_score_drop_max=median_score_drop_max,
        fairness_flag_rate_max=fairness_flag_rate_max,
    )
    status = "BREACHED" if triggered_rules else "HEALTHY"

    config = {
        "recent_days": int(recent_days),
        "baseline_days": int(baseline_days),
        "min_sample_size": int(min_sample_size),
        "acceptance_rate_min": float(acceptance_rate_min),
        "acceptance_drop_max": float(acceptance_drop_max),
        "non_accept_rate_max": float(non_accept_rate_max),
        "escalation_rate_max": float(escalation_rate_max),
        "median_score_drop_max": float(median_score_drop_max),
        "fairness_flag_rate_max": float(fairness_flag_rate_max),
    }
    policy_hash = _policy_hash(config)
    incident_payload = {
        "recent": recent_metrics.as_dict(),
        "baseline": baseline_metrics.as_dict(),
        "config": config,
        "calibration": {
            "method": "confidence_to_acceptance_proxy_from_ai_actions",
            "recent_confidence_bins": confidence_bins_recent,
            "baseline_confidence_bins": confidence_bins_baseline,
        },
        "generated_at": now.isoformat(),
    }

    incident = None
    resolved_count = 0
    enforcement_state = None
    enforcement_mode = "DISABLED"
    if not dry_run:
        if status == "BREACHED":
            open_incidents = orchestrator_db.list_policy_guardrail_incidents(
                scope_key=DRIFT_SCOPE,
                status="OPEN",
                limit=1,
            )
            is_duplicate = False
            if open_incidents:
                latest = open_incidents[0]
                if (
                    set(latest.get("triggered_rules") or []) == set(triggered_rules)
                    and str(latest.get("policy_hash") or "") == policy_hash
                ):
                    is_duplicate = True
            if not is_duplicate:
                incident = orchestrator_db.create_policy_guardrail_incident(
                    scope_key=DRIFT_SCOPE,
                    status="OPEN",
                    policy_version="drift-v1",
                    policy_hash=policy_hash,
                    triggered_rules=triggered_rules,
                    metrics=incident_payload,
                )
                orchestrator_db.append_audit_chain_event(
                    event_id=f"weekly-drift-{incident['id']}",
                    event_type="SCORING_WEEKLY_DRIFT_BREACHED",
                    payload={
                        "scope": DRIFT_SCOPE,
                        "incident_id": int(incident["id"]),
                        "triggered_rules": list(triggered_rules),
                    },
                )
        else:
            resolved_count = orchestrator_db.resolve_policy_guardrail_incidents(
                scope_key=DRIFT_SCOPE,
                resolution_note="Weekly scoring drift check returned to healthy bounds.",
            )
            if resolved_count > 0:
                orchestrator_db.append_audit_chain_event(
                    event_id=f"weekly-drift-resolved-{now.strftime('%Y%m%d%H%M%S')}",
                    event_type="SCORING_WEEKLY_DRIFT_RESOLVED",
                    payload={
                        "scope": DRIFT_SCOPE,
                        "resolved_incidents": int(resolved_count),
                    },
                )

        if enforce:
            enforced_rules = list(triggered_rules)
            if status == "BREACHED" and "ENFORCE_ESCALATION_ONLY_MODE" not in enforced_rules:
                enforced_rules.append("ENFORCE_ESCALATION_ONLY_MODE")
            enforcement_mode = "ESCALATION_ONLY" if status == "BREACHED" else "NORMAL"
            enforcement_state = orchestrator_db.upsert_policy_guardrail_state(
                scope_key=DRIFT_SCOPE,
                status="BREACHED_ENFORCED" if status == "BREACHED" else "HEALTHY",
                policy_version="drift-v1",
                policy_hash=policy_hash,
                policy_source="weekly_drift_check:enforce",
                window_started_at=recent_since.isoformat(),
                window_ended_at=now.isoformat(),
                sample_size=int(recent_metrics.sample_size),
                acceptance_rate=float(recent_metrics.acceptance_rate),
                rejection_rate=float(recent_metrics.rejection_rate),
                escalation_rate=float(recent_metrics.escalation_rate),
                median_score=float(recent_metrics.median_score),
                fairness_flag_rate=float(recent_metrics.fairness_flag_rate),
                triggered_rules=enforced_rules,
            )
            if status == "BREACHED":
                orchestrator_db.append_audit_chain_event(
                    event_id=f"weekly-drift-enforced-{now.strftime('%Y%m%d%H%M%S')}",
                    event_type="SCORING_WEEKLY_DRIFT_ENFORCED",
                    payload={
                        "scope": DRIFT_SCOPE,
                        "mode": enforcement_mode,
                        "triggered_rules": enforced_rules,
                    },
                )
    elif enforce:
        enforcement_mode = "DRY_RUN_NO_WRITE"

    return {
        "scope": DRIFT_SCOPE,
        "status": status,
        "triggered_rules": triggered_rules,
        "recent_window_start": recent_since.isoformat(),
        "baseline_window_start": baseline_since.isoformat(),
        "recent_metrics": recent_metrics.as_dict(),
        "baseline_metrics": baseline_metrics.as_dict(),
        "calibration": {
            "method": "confidence_to_acceptance_proxy_from_ai_actions",
            "recent_confidence_bins": confidence_bins_recent,
            "baseline_confidence_bins": confidence_bins_baseline,
            "notes": "Uses AI actions as a proxy. Final-review calibration should be tracked separately.",
        },
        "incident_created": incident,
        "resolved_incidents": int(resolved_count),
        "enforcement": {
            "enabled": bool(enforce),
            "mode": enforcement_mode,
            "state": enforcement_state,
        },
        "dry_run": bool(dry_run),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run weekly scoring drift checks.")
    parser.add_argument("--db", default="orchestrator.db", help="Path to orchestrator SQLite database")
    parser.add_argument("--recent-days", type=int, default=7, help="Recent analysis window in days")
    parser.add_argument("--baseline-days", type=int, default=35, help="Baseline window lookback in days")
    parser.add_argument("--min-sample-size", type=int, default=20, help="Minimum sample size for drift checks")
    parser.add_argument(
        "--acceptance-rate-min",
        type=float,
        default=0.10,
        help="Minimum acceptable recent acceptance rate",
    )
    parser.add_argument(
        "--acceptance-drop-max",
        type=float,
        default=0.20,
        help="Maximum allowed acceptance-rate drop vs baseline",
    )
    parser.add_argument(
        "--non-accept-rate-max",
        type=float,
        default=0.90,
        help="Maximum allowed recent non-accept rate (reject + escalate)",
    )
    parser.add_argument(
        "--escalation-rate-max",
        type=float,
        default=0.80,
        help="Maximum allowed recent escalation rate",
    )
    parser.add_argument(
        "--median-score-drop-max",
        type=float,
        default=12.0,
        help="Maximum allowed median-score drop vs baseline",
    )
    parser.add_argument(
        "--fairness-flag-rate-max",
        type=float,
        default=0.70,
        help="Maximum allowed recent fairness-flag rate",
    )
    parser.add_argument(
        "--enforce",
        action="store_true",
        help="Persist weekly-drift guardrail state and return non-zero on breach.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Compute status without writing incidents")
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    result = run_drift_check(
        db_path=Path(args.db).resolve(),
        recent_days=max(1, int(args.recent_days)),
        baseline_days=max(8, int(args.baseline_days)),
        min_sample_size=max(1, int(args.min_sample_size)),
        acceptance_rate_min=max(0.0, min(1.0, float(args.acceptance_rate_min))),
        acceptance_drop_max=max(0.0, min(1.0, float(args.acceptance_drop_max))),
        non_accept_rate_max=max(0.0, min(1.0, float(args.non_accept_rate_max))),
        escalation_rate_max=max(0.0, min(1.0, float(args.escalation_rate_max))),
        median_score_drop_max=max(0.0, float(args.median_score_drop_max)),
        fairness_flag_rate_max=max(0.0, min(1.0, float(args.fairness_flag_rate_max))),
        dry_run=bool(args.dry_run),
        enforce=bool(args.enforce),
    )
    print(json.dumps(result, ensure_ascii=True, indent=2, sort_keys=True))
    if bool(args.enforce) and result["status"] == "BREACHED":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
