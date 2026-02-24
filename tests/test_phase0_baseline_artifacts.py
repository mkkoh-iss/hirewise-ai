"""Regression checks for repository baseline and environment hardening artifacts."""
from __future__ import annotations

from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def test_baseline_docs_exist_with_expected_sections() -> None:
    services_doc = (_repo_root() / "docs" / "services.md").read_text(encoding="utf-8")
    architecture_doc = (_repo_root() / "docs" / "architecture.md").read_text(encoding="utf-8")

    assert "Service Map" in services_doc
    assert "Source-Of-Truth Ownership" in services_doc
    assert "Boundary Checks" in services_doc
    assert "orchestrator" in services_doc
    assert "constitution-api" in services_doc

    assert "Trust Boundaries" in architecture_doc
    assert "Core Data Flows" in architecture_doc
    assert "Invariants" in architecture_doc
    assert "UI must not treat unverified recommendation output as trusted decision state." in architecture_doc


def test_makefile_exposes_phase0_targets_and_python_guard() -> None:
    makefile = (_repo_root() / "Makefile").read_text(encoding="utf-8")
    for target in (
        "check-python",
        "reset-orchestrator-db",
        "reset-constitution-db",
        "seed-dev-data",
        "bootstrap-dev-data",
    ):
        assert f"{target}:" in makefile
    assert "PYTHON_REQUIRED_MAJOR" in makefile
    assert "PYTHON_REQUIRED_MINOR" in makefile


def test_compose_adds_healthchecks_and_service_ready_dependencies() -> None:
    compose = (_repo_root() / "infra" / "docker-compose.yml").read_text(encoding="utf-8")

    for health_url in (
        "http://127.0.0.1:8000/health",
        "http://127.0.0.1:8001/health",
        "http://127.0.0.1:8002/health",
        "http://127.0.0.1:8003/health",
        "http://127.0.0.1:8004/health",
        "http://127.0.0.1:8005/health",
        "http://127.0.0.1:8006/health",
        "http://127.0.0.1:8007/health",
        "http://127.0.0.1:8008/health",
    ):
        assert health_url in compose

    assert "redis-cli\", \"ping" in compose
    assert compose.count("condition: service_healthy") >= 10


def test_python_runtime_pins_are_aligned() -> None:
    python_version = (_repo_root() / ".python-version").read_text(encoding="utf-8").strip()
    pyproject = (_repo_root() / "pyproject.toml").read_text(encoding="utf-8")
    ci = (_repo_root() / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    ci_e2e = (_repo_root() / ".github" / "workflows" / "ci-e2e.yml").read_text(encoding="utf-8")

    assert python_version == "3.11.12"
    assert 'requires-python = ">=3.11,<3.12"' in pyproject
    assert ci.count('python-version: "3.11.12"') >= 3
    assert 'python-version: "3.11.12"' in ci_e2e


def test_reset_and_seed_scripts_exist_and_use_safe_shell_flags() -> None:
    orchestrator_reset = (_repo_root() / "scripts" / "reset_orchestrator_db.sh").read_text(encoding="utf-8")
    constitution_reset = (_repo_root() / "scripts" / "reset_constitution_db.sh").read_text(encoding="utf-8")
    seed_script = (_repo_root() / "scripts" / "seed_dev_data.py").read_text(encoding="utf-8")

    assert orchestrator_reset.startswith("#!/usr/bin/env bash")
    assert constitution_reset.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in orchestrator_reset
    assert "set -euo pipefail" in constitution_reset
    assert "orchestrator_db.init_db()" in seed_script
    assert "Seed complete." in seed_script


def test_each_service_directory_has_readme() -> None:
    service_dirs = (
        "services/orchestrator",
        "services/job_requirement",
        "services/resume_analysis",
        "services/localization",
        "services/skill_normalization",
        "services/matching",
        "services/fairness",
        "services/explanation",
        "services/escalation",
    )
    for relative in service_dirs:
        path = _repo_root() / relative / "README.md"
        assert path.exists(), f"Missing service README: {path}"

