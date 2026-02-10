"""Tests for agentic feature flags."""
from services.orchestrator import agentic


def test_agentic_order_flags_disabled(monkeypatch):
    monkeypatch.setenv("ENABLE_LOCALIZATION", "false")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "false")

    order = agentic.build_agent_order()

    assert "localization" not in order
    assert "skill_normalization" not in order
    assert order == [
        "job_requirement",
        "resume_analysis",
        "matching",
        "fairness",
        "explanation",
        "escalation",
    ]


def test_agentic_order_flags_enabled(monkeypatch):
    monkeypatch.setenv("ENABLE_LOCALIZATION", "true")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "true")

    order = agentic.build_agent_order()

    assert order == [
        "job_requirement",
        "localization",
        "resume_analysis",
        "skill_normalization",
        "matching",
        "fairness",
        "explanation",
        "escalation",
    ]


def test_agentic_order_partial_flags(monkeypatch):
    monkeypatch.setenv("ENABLE_LOCALIZATION", "false")
    monkeypatch.setenv("ENABLE_SKILL_NORMALIZATION", "true")

    order = agentic.build_agent_order()

    assert "localization" not in order
    assert "skill_normalization" in order
    assert order == [
        "job_requirement",
        "resume_analysis",
        "skill_normalization",
        "matching",
        "fairness",
        "explanation",
        "escalation",
    ]
