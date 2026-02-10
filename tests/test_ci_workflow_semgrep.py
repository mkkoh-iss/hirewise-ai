from pathlib import Path


def test_ci_workflow_removes_semgrep() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    workflow = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "semgrep" not in workflow
    assert "upload-sarif" not in workflow
