"""Retention policy helpers for audit, timeline, and workflow artifacts."""
from __future__ import annotations

import logging
import os
from dataclasses import asdict, dataclass
from typing import Callable, Dict

from services.orchestrator import db as orchestrator_db
from services.orchestrator.checkpoints import get_checkpoint_db_path
from services.orchestrator.observability import maybe_trace_orchestration

logger = logging.getLogger(__name__)

_DISABLED_VALUES = {"", "0", "false", "no", "off", "disabled", "none"}


@dataclass(frozen=True)
class RetentionPolicy:
    key: str
    artifact_class: str
    action: str
    env_var: str | None
    retention_days: int | None
    enabled: bool
    cleanup_supported: bool
    description: str
    notes: str = ""

    def as_dict(self) -> Dict[str, object]:
        return asdict(self)


CleanupRunner = Callable[[RetentionPolicy, str | None], int]


def _read_optional_positive_int(name: str, default: int | None = None) -> int | None:
    raw = os.getenv(name)
    if raw is None:
        return default
    cleaned = raw.strip().lower()
    if cleaned in _DISABLED_VALUES:
        return None
    try:
        value = int(cleaned)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer or disabled with 0/false/none.") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be >= 1 when enabled.")
    return value


def _audit_log_policy() -> RetentionPolicy:
    retention_days = _read_optional_positive_int("AUDIT_LOG_RETENTION_DAYS", default=30)
    return RetentionPolicy(
        key="audit_logs.default",
        artifact_class="audit_logs",
        action="purge",
        env_var="AUDIT_LOG_RETENTION_DAYS",
        retention_days=retention_days,
        enabled=retention_days is not None,
        cleanup_supported=True,
        description="Purge raw orchestration audit log payloads after the configured TTL.",
    )


def _restricted_timeline_policy() -> RetentionPolicy:
    retention_days = _read_optional_positive_int("RESTRICTED_TIMELINE_RETENTION_DAYS", default=30)
    return RetentionPolicy(
        key="screening_timeline_restricted.default",
        artifact_class="screening_timeline_restricted",
        action="scrub",
        env_var="RESTRICTED_TIMELINE_RETENTION_DAYS",
        retention_days=retention_days,
        enabled=retention_days is not None,
        cleanup_supported=True,
        description="Scrub encrypted raw restricted reasoning from timeline events while retaining structured provenance.",
    )


def _archived_screenings_policy() -> RetentionPolicy:
    retention_days = _read_optional_positive_int("ARCHIVED_SCREENING_RETENTION_DAYS")
    return RetentionPolicy(
        key="screenings.archived_ttl",
        artifact_class="screenings",
        action="purge",
        env_var="ARCHIVED_SCREENING_RETENTION_DAYS",
        retention_days=retention_days,
        enabled=retention_days is not None,
        cleanup_supported=True,
        description="Purge archived screenings after the configured TTL using the existing review/timeline cascade.",
        notes="Disabled by default to avoid surprising destructive cleanup in existing environments.",
    )


def _archived_jobs_policy() -> RetentionPolicy:
    retention_days = _read_optional_positive_int("ARCHIVED_JOB_RETENTION_DAYS")
    return RetentionPolicy(
        key="jobs.archived_ttl",
        artifact_class="jobs",
        action="purge",
        env_var="ARCHIVED_JOB_RETENTION_DAYS",
        retention_days=retention_days,
        enabled=retention_days is not None,
        cleanup_supported=True,
        description="Purge archived jobs once no linked screenings remain.",
        notes="Disabled by default; only eligible jobs without linked screenings are removed.",
    )


def _deleted_candidates_policy() -> RetentionPolicy:
    retention_days = _read_optional_positive_int("DELETED_CANDIDATE_RETENTION_DAYS")
    return RetentionPolicy(
        key="candidates.deleted_ttl",
        artifact_class="candidates",
        action="purge",
        env_var="DELETED_CANDIDATE_RETENTION_DAYS",
        retention_days=retention_days,
        enabled=retention_days is not None,
        cleanup_supported=True,
        description="Purge deleted candidates once no linked screenings remain.",
        notes="Disabled by default; candidate purge is blocked until screening data is removed.",
    )


def _audit_chain_policy() -> RetentionPolicy:
    return RetentionPolicy(
        key="audit_chain.immutable",
        artifact_class="audit_events_chain",
        action="retain",
        env_var=None,
        retention_days=None,
        enabled=True,
        cleanup_supported=False,
        description="Retain the append-only audit chain indefinitely for tamper evidence.",
    )


def _audit_anchor_policy() -> RetentionPolicy:
    return RetentionPolicy(
        key="audit_anchors.immutable",
        artifact_class="audit_anchors",
        action="retain",
        env_var=None,
        retention_days=None,
        enabled=True,
        cleanup_supported=False,
        description="Retain audit anchors indefinitely to preserve external integrity references.",
    )


def _checkpoint_policy() -> RetentionPolicy:
    retention_days = _read_optional_positive_int("LANGGRAPH_CHECKPOINT_RETENTION_DAYS")
    return RetentionPolicy(
        key="langgraph_checkpoints.advisory",
        artifact_class="langgraph_checkpoints",
        action="review",
        env_var="LANGGRAPH_CHECKPOINT_RETENTION_DAYS",
        retention_days=retention_days,
        enabled=retention_days is not None,
        cleanup_supported=False,
        description="Expose checkpoint retention intent and file statistics for operator review.",
        notes="Automatic checkpoint GC is not enabled yet because the LangGraph-owned SQLite schema is external to orchestrator.db.",
    )


_POLICY_BUILDERS = (
    _audit_log_policy,
    _restricted_timeline_policy,
    _archived_screenings_policy,
    _archived_jobs_policy,
    _deleted_candidates_policy,
    _audit_chain_policy,
    _audit_anchor_policy,
    _checkpoint_policy,
)


def build_retention_policy_matrix() -> list[RetentionPolicy]:
    return [builder() for builder in _POLICY_BUILDERS]


def _run_audit_log_policy(policy: RetentionPolicy, reference_time: str | None) -> int:
    return orchestrator_db.purge_expired_audit_logs(
        retention_days=policy.retention_days,
        reference_time=reference_time,
        policy_key=policy.key,
    )


def _run_restricted_timeline_policy(policy: RetentionPolicy, reference_time: str | None) -> int:
    if policy.retention_days is None:
        return 0
    return orchestrator_db.scrub_expired_restricted_timeline_events(
        policy.retention_days,
        reference_time=reference_time,
        policy_key=policy.key,
    )


def _run_archived_screenings_policy(policy: RetentionPolicy, reference_time: str | None) -> int:
    if policy.retention_days is None:
        return 0
    return orchestrator_db.purge_archived_screening_jobs(
        policy.retention_days,
        reference_time=reference_time,
        policy_key=policy.key,
    )


def _run_archived_jobs_policy(policy: RetentionPolicy, reference_time: str | None) -> int:
    if policy.retention_days is None:
        return 0
    return orchestrator_db.purge_archived_jobs(
        policy.retention_days,
        reference_time=reference_time,
        policy_key=policy.key,
    )


def _run_deleted_candidates_policy(policy: RetentionPolicy, reference_time: str | None) -> int:
    if policy.retention_days is None:
        return 0
    return orchestrator_db.purge_deleted_candidates(
        policy.retention_days,
        reference_time=reference_time,
        policy_key=policy.key,
    )


_POLICY_RUNNERS: dict[str, CleanupRunner] = {
    "audit_logs.default": _run_audit_log_policy,
    "screening_timeline_restricted.default": _run_restricted_timeline_policy,
    "screenings.archived_ttl": _run_archived_screenings_policy,
    "jobs.archived_ttl": _run_archived_jobs_policy,
    "candidates.deleted_ttl": _run_deleted_candidates_policy,
}


def apply_configured_retention_policies(*, reference_time: str | None = None) -> Dict[str, int]:
    results: Dict[str, int] = {}
    for policy in build_retention_policy_matrix():
        if not policy.enabled or not policy.cleanup_supported:
            continue
        runner = _POLICY_RUNNERS.get(policy.key)
        if runner is None:
            continue
        with maybe_trace_orchestration(
            logger=logger,
            tags=["hirewise", "retention", policy.key],
            metadata={
                "policy_key": policy.key,
                "artifact_class": policy.artifact_class,
                "action": policy.action,
                "affected_count": 0,
            },
        ):
            results[policy.key] = int(runner(policy, reference_time))
    return results


def get_checkpoint_storage_status() -> Dict[str, object]:
    path = get_checkpoint_db_path()
    exists = path.exists()
    return {
        "path": str(path),
        "exists": exists,
        "size_bytes": int(path.stat().st_size) if exists else 0,
        "parent": str(path.parent),
    }


def get_retention_status(*, retention_limit: int = 10) -> Dict[str, object]:
    return {
        "policies": [policy.as_dict() for policy in build_retention_policy_matrix()],
        "checkpoint_db": get_checkpoint_storage_status(),
        "recent_runs": orchestrator_db.list_retention_runs(limit=retention_limit),
    }
