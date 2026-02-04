from pathlib import Path


def test_ci_workflow_generates_semgrep_sarif() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    workflow = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "returntocorp/semgrep-action@713efdd345f3035192eaa63f56867b88e63e4e5d" in workflow
    assert "config: p/ci" in workflow
    assert "generateSarif: true" in workflow
    assert "sarif_output: semgrep.sarif" in workflow
    assert "sarif_file: semgrep.sarif" in workflow
