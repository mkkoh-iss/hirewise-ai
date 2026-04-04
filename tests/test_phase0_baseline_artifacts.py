"""Regression checks for repository baseline and environment hardening artifacts."""
from __future__ import annotations

from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def test_baseline_docs_exist_with_expected_sections() -> None:
    services_doc = (_repo_root() / "docs" / "services.md").read_text(encoding="utf-8")
    architecture_doc = (_repo_root() / "docs" / "architecture.md").read_text(encoding="utf-8")

    assert "Service Map" in services_doc
    assert "Human Ownership Map" in services_doc
    assert "Source-Of-Truth Ownership" in services_doc
    assert "Boundary Checks" in services_doc
    assert "orchestrator" in services_doc

    assert "Trust Boundaries" in architecture_doc
    assert "Authentication Notes" in architecture_doc
    assert "Core Data Flows" in architecture_doc
    assert "Invariants" in architecture_doc
    assert "UI must not treat unverified recommendation output as trusted decision state." in architecture_doc


def test_makefile_exposes_phase0_targets_and_python_guard() -> None:
    makefile = (_repo_root() / "Makefile").read_text(encoding="utf-8")
    for target in (
        "sync",
        "check-python",
        "ui-screening-regression",
        "reset-orchestrator-db",
        "seed-dev-data",
        "bootstrap-dev-data",
    ):
        assert f"{target}:" in makefile
    assert "PYTHON_REQUIRED_MAJOR" in makefile
    assert "PYTHON_REQUIRED_MINOR" in makefile


def test_makefile_down_uses_env_file_for_both_compose_projects() -> None:
    makefile = (_repo_root() / "Makefile").read_text(encoding="utf-8")

    assert "docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(AI_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down" in makefile
    assert (
        "@docker compose $(COMPOSE_ENV_FILE_FLAG) -p $(LEGACY_COMPOSE_PROJECT) -f $(COMPOSE_FILE) down >/dev/null 2>&1 || true"
        in makefile
    )


def test_ui_screening_regression_target_uses_narrow_playwright_spec() -> None:
    makefile = (_repo_root() / "Makefile").read_text(encoding="utf-8")
    run_e2e_script = (_repo_root() / "scripts" / "run_e2e.sh").read_text(encoding="utf-8")

    assert (
        'RUN_E2E_UI_PLAYWRIGHT=1 PYTHON_BIN="$(PYTHON_BIN)" ./scripts/run_e2e.sh '
        "tests/e2e/test_ui_screening_workflow_playwright.py" in makefile
    )
    assert 'pytest_targets=("$@")' in run_e2e_script
    assert 'pytest_targets=(tests/e2e)' in run_e2e_script
    assert 'ENV_FILE="${ENV_FILE:-$ROOT_DIR/.env}"' in run_e2e_script
    assert 'compose_env_file_args=(--env-file "$ENV_FILE")' in run_e2e_script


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
    ):
        assert health_url in compose

    assert "redis-cli\", \"ping" in compose
    assert compose.count("condition: service_healthy") >= 8


def test_compose_uses_project_scoped_networks_for_service_discovery() -> None:
    compose = (_repo_root() / "infra" / "docker-compose.yml").read_text(encoding="utf-8")

    assert compose.startswith("name: hirewise_ai\n")
    assert "name: hirewise_frontend" not in compose
    assert "name: hirewise_backend" not in compose
    assert "name: hirewise_data" not in compose


def test_python_runtime_pins_are_aligned() -> None:
    python_version = (_repo_root() / ".python-version").read_text(encoding="utf-8").strip()
    pyproject = (_repo_root() / "pyproject.toml").read_text(encoding="utf-8")
    requirements = (_repo_root() / "requirements.txt").read_text(encoding="utf-8")
    uv_lock = _repo_root() / "uv.lock"
    ci = (_repo_root() / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    ci_e2e = (_repo_root() / ".github" / "workflows" / "ci-e2e.yml").read_text(encoding="utf-8")

    assert python_version == "3.11.12"
    assert uv_lock.exists()
    assert 'requires-python = ">=3.11,<3.12"' in pyproject
    assert "[tool.uv]" in pyproject
    assert "default-groups = [\"dev\"]" in pyproject
    assert '"requests==2.33.0"' in pyproject
    assert "requests==2.33.0" in requirements
    assert ci.count('python-version: "3.11.12"') >= 3
    assert 'python-version: "3.11.12"' in ci_e2e


def test_service_dockerfiles_sync_from_uv_lock() -> None:
    repo_root = _repo_root()
    matching_dockerfile = (repo_root / "services" / "matching" / "Dockerfile").read_text(encoding="utf-8")
    orchestrator_dockerfile = (repo_root / "services" / "orchestrator" / "Dockerfile").read_text(encoding="utf-8")

    assert "COPY pyproject.toml uv.lock /app/" in matching_dockerfile
    assert "uv sync --frozen --no-dev --extra matching --no-install-project" in matching_dockerfile
    assert "uv sync --frozen --no-dev --extra matching" in matching_dockerfile
    assert "requirements.txt" not in matching_dockerfile
    assert "COPY pyproject.toml uv.lock /app/" in orchestrator_dockerfile


def test_reset_and_seed_scripts_exist_and_use_safe_shell_flags() -> None:
    orchestrator_reset = (_repo_root() / "scripts" / "reset_orchestrator_db.sh").read_text(encoding="utf-8")
    seed_script = (_repo_root() / "scripts" / "seed_dev_data.py").read_text(encoding="utf-8")

    assert orchestrator_reset.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in orchestrator_reset
    assert "orchestrator_db.init_db()" in seed_script
    assert "Seed complete." in seed_script


def test_cleanup_governance_docs_exist() -> None:
    repo_root = _repo_root()
    required_docs = (
        repo_root / "docs" / "repository_cleanup_matrix.md",
        repo_root / "docs" / "deprecation_ledger.md",
        repo_root / "docs" / "security_backlog.md",
        repo_root / "docs" / "archive" / "README.md",
    )
    for path in required_docs:
        assert path.exists(), f"Missing cleanup governance doc: {path}"


def test_low_value_root_artifacts_are_archived_out_of_repo_root() -> None:
    repo_root = _repo_root()

    assert not (repo_root / "security_best_practices_report.md").exists()
    assert not (repo_root / "agent_persona.docx").exists()

    assert (repo_root / "docs" / "archive" / "security_best_practices_report_2026-02-18.md").exists()
    assert (repo_root / "docs" / "archive" / "agent_persona.docx").exists()


def test_cleanup_removed_unused_job_requirement_client_stub() -> None:
    repo_root = _repo_root()
    assert not (repo_root / "services" / "job_requirement" / "client.py").exists()


def test_contract_gate_renames_are_canonical_in_ci() -> None:
    repo_root = _repo_root()
    ci = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "contract-gates:" in ci
    assert "Milestone Parity Gates" not in ci
    assert "tests/test_milestone" not in ci


def test_each_service_directory_has_readme() -> None:
    service_dirs = (
        "services/orchestrator",
        "services/job_requirement",
        "services/resume_analysis",
        "services/matching",
        "services/fairness",
        "services/explanation",
        "services/escalation",
    )
    for relative in service_dirs:
        path = _repo_root() / relative / "README.md"
        assert path.exists(), f"Missing service README: {path}"
