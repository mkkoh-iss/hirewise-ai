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
    expected_targets = ("up", "up-dev", "test", "e2e", "down")
    for target in expected_targets:
        pattern = rf"(?m)^{re.escape(target)}:\s*$"
        assert re.search(pattern, makefile), f"Missing Makefile target: {target}"


def test_env_local_example_uses_safe_local_defaults() -> None:
    env_path = _repo_root() / ".env.local.example"
    env = _parse_env_file(env_path)

    assert "OPENAI_API_KEY" in env
    assert env["OPENAI_API_KEY"] == ""

    assert env.get("SECURITY_STRICT_MODE") == "false"
    assert env.get("API_AUTH_ENABLED") == "false"
    assert env.get("CSRF_COOKIE_SECURE") == "false"
    assert env.get("SCREENING_COMPACT_RESULT_MODE") == "true"

    api_auth_key = env.get("API_AUTH_KEY", "")
    assert len(api_auth_key) >= 24
    assert not api_auth_key.lower().startswith("sk-")

    internal_token = env.get("INTERNAL_SERVICE_AUTH_TOKEN", "")
    assert len(internal_token) >= 24


def test_compose_dev_override_disables_strict_security_for_local_dev() -> None:
    compose_dev = (_repo_root() / "infra" / "docker-compose.dev.yml").read_text(encoding="utf-8")
    assert "SECURITY_STRICT_MODE=false" in compose_dev
    assert "API_AUTH_ENABLED=false" in compose_dev
    assert "UI_ACCOUNT_AUTH_ENABLED=false" in compose_dev
    assert "CSRF_COOKIE_SECURE=false" in compose_dev
