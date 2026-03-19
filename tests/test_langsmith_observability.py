"""Tests for LangSmith observability and redaction policies."""
from __future__ import annotations

from contextlib import contextmanager

import pytest

import services.orchestrator.observability as observability


def test_validate_observability_sets_redaction_defaults(monkeypatch):
    monkeypatch.delenv("LANGSMITH_HIDE_INPUTS", raising=False)
    monkeypatch.delenv("LANGSMITH_HIDE_OUTPUTS", raising=False)
    monkeypatch.delenv("LANGSMITH_HIDE_METADATA", raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")

    observability.validate_observability_runtime_config()

    assert observability.os.getenv("LANGSMITH_HIDE_INPUTS") == "true"
    assert observability.os.getenv("LANGSMITH_HIDE_OUTPUTS") == "true"
    assert observability.os.getenv("LANGSMITH_HIDE_METADATA") == "false"


def test_validate_observability_rejects_unredacted_inputs(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    monkeypatch.setenv("LANGSMITH_HIDE_INPUTS", "false")
    monkeypatch.setenv("LANGSMITH_HIDE_OUTPUTS", "true")
    monkeypatch.setenv("LANGSMITH_HIDE_METADATA", "false")

    with pytest.raises(RuntimeError):
        observability.validate_observability_runtime_config()


def test_maybe_trace_orchestration_filters_metadata(monkeypatch):
    captured: dict[str, object] = {}

    @contextmanager
    def _fake_tracing_context(**kwargs):
        captured.update(kwargs)
        yield

    monkeypatch.setattr(observability, "_LANGSMITH_CLIENT", None)
    monkeypatch.setattr(observability, "tracing_enabled", lambda: True)
    monkeypatch.setattr(observability, "_build_langsmith_client", lambda logger=None: object())

    import langsmith

    monkeypatch.setattr(langsmith, "tracing_context", _fake_tracing_context)

    with observability.maybe_trace_orchestration(
        logger=observability.logging.getLogger(__name__),
        tags=["hirewise", "langgraph"],
        metadata={
            "trace_id": "trace-123",
            "candidate_id_hash": "abcd",
            "resume_text": "should-not-pass",
            "stage": "orchestration",
            "status": "started",
            "policy_key": "audit_logs.default",
            "artifact_class": "audit_logs",
            "action": "purge",
            "affected_count": 2,
        },
    ):
        pass

    metadata = captured.get("metadata")
    assert isinstance(metadata, dict)
    assert metadata["trace_id"] == "trace-123"
    assert metadata["candidate_id_hash"] == "abcd"
    assert metadata["stage"] == "orchestration"
    assert metadata["status"] == "started"
    assert metadata["policy_key"] == "audit_logs.default"
    assert metadata["artifact_class"] == "audit_logs"
    assert metadata["action"] == "purge"
    assert metadata["affected_count"] == 2
    assert "resume_text" not in metadata


def test_hash_identifier_is_stable() -> None:
    one = observability.hash_identifier("cand_001")
    two = observability.hash_identifier("cand_001")
    assert one == two
    assert len(one) == 16
