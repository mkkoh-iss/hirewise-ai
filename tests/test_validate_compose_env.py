"""Tests for Docker Compose OpenAI env preflight."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _run_preflight(env_path: Path, *, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    base_env = {
        "HOME": os.environ.get("HOME", ""),
        "PATH": os.environ.get("PATH", ""),
    }
    if extra_env:
        base_env.update(extra_env)
    return subprocess.run(
        [
            sys.executable,
            "scripts/validate_compose_env.py",
            "--env-file",
            str(env_path),
        ],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        env=base_env,
        check=False,
    )


def test_preflight_rejects_stale_gpt52_model(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "OPENAI_API_KEY=test-key",
                "OPENAI_MODEL=gpt-5.2-2025-12-11",
                "OPENAI_EXACT_MODEL_REQUIRED=true",
                "OPENAI_REASONING_EFFORT=xhigh",
                "OPENAI_ANALYSIS_STRICT=true",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = _run_preflight(env_path)

    assert result.returncode == 1
    assert "OpenAI compose preflight failed." in result.stderr
    assert "OPENAI_MODEL must be gpt-5.4-2026-03-05" in result.stderr


def test_preflight_rejects_removed_gpt52_flag(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "OPENAI_API_KEY=test-key",
                "OPENAI_MODEL=gpt-5.4-2026-03-05",
                "OPENAI_EXACT_MODEL_REQUIRED=true",
                "OPENAI_REASONING_EFFORT=xhigh",
                "OPENAI_ANALYSIS_STRICT=true",
                "OPENAI_GPT52_REQUIRED=true",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = _run_preflight(env_path)

    assert result.returncode == 1
    assert "OPENAI_GPT52_REQUIRED is removed." in result.stderr


def test_preflight_rejects_missing_api_key_in_strict_mode(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "OPENAI_MODEL=gpt-5.4-2026-03-05",
                "OPENAI_EXACT_MODEL_REQUIRED=true",
                "OPENAI_REASONING_EFFORT=xhigh",
                "OPENAI_ANALYSIS_STRICT=true",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = _run_preflight(env_path)

    assert result.returncode == 1
    assert "OPENAI_ANALYSIS_STRICT=true requires OPENAI_API_KEY" in result.stderr


def test_preflight_accepts_valid_gpt54_contract(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "OPENAI_API_KEY=test-key",
                "OPENAI_MODEL=gpt-5.4-2026-03-05",
                "OPENAI_EXACT_MODEL_REQUIRED=true",
                "OPENAI_REASONING_EFFORT=xhigh",
                "OPENAI_ANALYSIS_STRICT=true",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = _run_preflight(env_path)

    assert result.returncode == 0
    assert result.stderr == ""


def test_preflight_prefers_shell_env_over_env_file(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "OPENAI_API_KEY=test-key",
                "OPENAI_MODEL=gpt-5.2-2025-12-11",
                "OPENAI_EXACT_MODEL_REQUIRED=true",
                "OPENAI_REASONING_EFFORT=xhigh",
                "OPENAI_ANALYSIS_STRICT=true",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = _run_preflight(
        env_path,
        extra_env={"OPENAI_MODEL": "gpt-5.4-2026-03-05"},
    )

    assert result.returncode == 0
    assert result.stderr == ""
