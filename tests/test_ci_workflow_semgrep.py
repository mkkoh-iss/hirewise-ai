from pathlib import Path


def test_ci_workflow_declares_blocking_security_gates() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    workflow = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "security-gates:" in workflow
    assert "uv sync --frozen --all-extras --group dev" in workflow
    assert "uv run --frozen bandit -r services shared" in workflow
    assert "uv export --frozen --no-dev --format requirements-txt -o /tmp/runtime-base-requirements.txt" in workflow
    assert "uv run --frozen pip-audit -r /tmp/runtime-base-requirements.txt" in workflow
    assert (
        "uv export --frozen --no-dev --extra matching --format requirements-txt -o "
        "/tmp/runtime-matching-requirements.txt"
    ) in workflow
    assert "uv run --frozen pip-audit -r /tmp/runtime-matching-requirements.txt" in workflow
