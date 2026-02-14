from __future__ import annotations

from pathlib import Path


def test_service_dockerfiles_run_as_non_root() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    dockerfiles = sorted((repo_root / "services").glob("*/Dockerfile"))
    assert dockerfiles, "Expected service Dockerfiles to exist."

    for dockerfile in dockerfiles:
        content = dockerfile.read_text(encoding="utf-8")
        user_lines = [
            line.strip()
            for line in content.splitlines()
            if line.strip() and line.strip().upper().startswith("USER ")
        ]
        assert user_lines, f"{dockerfile} must declare USER."

        effective_user = user_lines[-1].split(None, 1)[1].strip().lower()
        assert effective_user not in {"root", "0", "root:root", "0:0"}, (
            f"{dockerfile} must not run as root."
        )
