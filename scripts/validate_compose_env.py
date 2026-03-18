#!/usr/bin/env python3
"""Preflight validation for Docker Compose runtime env."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.openai_runtime_contract import (  # noqa: E402
    REMEDIATION_HINT,
    build_openai_runtime_settings,
    validate_openai_runtime_settings,
)


def _parse_env_file(path: Path) -> dict[str, str]:
    parsed: dict[str, str] = {}
    if not path.exists():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        parsed[key.strip()] = value.strip()
    return parsed


def _effective_env(env_file: Path) -> dict[str, str]:
    effective = _parse_env_file(env_file)
    for key, value in os.environ.items():
        effective[str(key)] = str(value)
    return effective


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate effective Docker Compose OpenAI env.")
    parser.add_argument(
        "--env-file",
        default=".env",
        help="Path to the env file that Docker Compose will load.",
    )
    return parser


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()
    env_file = Path(args.env_file).expanduser()
    if not env_file.is_absolute():
        env_file = (REPO_ROOT / env_file).resolve()

    settings = build_openai_runtime_settings(_effective_env(env_file))
    issues = validate_openai_runtime_settings(settings)
    if not issues:
        return 0

    print("OpenAI compose preflight failed.", file=sys.stderr)
    if env_file.exists():
        print(f"Checked env file: {env_file}", file=sys.stderr)
    else:
        print(f"Env file not found: {env_file}", file=sys.stderr)
    for issue in issues:
        print(f"- {issue.message}", file=sys.stderr)
    print(REMEDIATION_HINT, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
