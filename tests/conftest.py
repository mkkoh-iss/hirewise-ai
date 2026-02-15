"""Shared pytest fixtures for repository tests."""
from __future__ import annotations

import pytest

import services.orchestrator.app as orchestrator_app


@pytest.fixture(autouse=True)
def _default_security_for_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests deterministic while runtime defaults are security-strict."""
    monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "")
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "UI_ACCOUNT_AUTH_ENABLED", False)
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_USERNAME", "admin")
    monkeypatch.setattr(orchestrator_app, "UI_AUTH_PASSWORD", "")
    monkeypatch.setattr(orchestrator_app, "ALLOW_LOOPBACK_SENSITIVE_ACCESS", True)
