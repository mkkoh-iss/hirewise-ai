"""Repository hygiene policy checks for cleanup-governance artifacts."""
from __future__ import annotations

from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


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
