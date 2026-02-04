from pathlib import Path


def test_ci_workflow_generates_semgrep_sarif() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    workflow = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "semgrep scan" in workflow
    assert "--sarif" in workflow
    assert "--sarif-output=semgrep.sarif" in workflow
    assert "sarif_file: semgrep.sarif" in workflow
