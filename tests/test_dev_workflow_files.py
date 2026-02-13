"""Regression checks for local developer workflow files."""
from __future__ import annotations

import re
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _parse_env_file(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip()
    return env


def test_makefile_exposes_one_command_workflow_targets() -> None:
    makefile = (_repo_root() / "Makefile").read_text(encoding="utf-8")
    expected_targets = ("up", "test", "e2e", "down")
    for target in expected_targets:
        pattern = rf"(?m)^{re.escape(target)}:\s*$"
        assert re.search(pattern, makefile), f"Missing Makefile target: {target}"


def test_env_local_example_uses_safe_local_defaults() -> None:
    env_path = _repo_root() / ".env.local.example"
    env = _parse_env_file(env_path)

    assert "OPENAI_API_KEY" in env
    assert env["OPENAI_API_KEY"] == ""

    assert env.get("SECURITY_STRICT_MODE") == "true"
    assert env.get("API_AUTH_ENABLED") == "true"
    assert env.get("CSRF_COOKIE_SECURE") == "false"

    api_auth_key = env.get("API_AUTH_KEY", "")
    assert len(api_auth_key) >= 24
    assert not api_auth_key.lower().startswith("sk-")
