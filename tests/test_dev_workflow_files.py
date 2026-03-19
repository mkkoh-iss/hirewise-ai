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
        pattern = rf"(?m)^{re.escape(target)}:(?:\s.*)?$"
        assert re.search(pattern, makefile), f"Missing Makefile target: {target}"
    assert "preflight-compose-env:" in makefile
    assert "./scripts/validate_compose_env.py --env-file $(ENV_FILE)" in makefile
    assert re.search(r"(?m)^up: preflight-compose-env$", makefile)
    assert re.search(r"(?m)^up-dev: preflight-compose-env$", makefile)
    assert "docker network create $(SHARED_NETWORK_NAME)" not in makefile
    assert "urllib.request.urlopen('$(ORCHESTRATOR_READY_URL)', timeout=3).read()" in makefile
    assert "SSE_INTERNAL_READY_URL ?= http://sse:8102/health" in makefile
    assert "logs --tail=120 sse" in makefile
    assert "logs --tail=120 orchestrator" in makefile
    assert "ps -q sse" in makefile
    assert "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}" in makefile
    assert "exec -T orchestrator python -c" in makefile
    assert "http://sse:8102/health" in makefile
    assert "Orchestrator cannot reach SSE on the Docker network." in makefile
    assert "curl -fsS --max-time 3" not in makefile
    assert "SSE_READY_URL ?= http://127.0.0.1:8102/health" not in makefile


def test_env_local_example_uses_safe_local_defaults() -> None:
    env_path = _repo_root() / ".env.local.example"
    env = _parse_env_file(env_path)

    assert "OPENAI_API_KEY" in env
    assert env["OPENAI_API_KEY"] == ""
    assert env.get("OPENAI_MODEL") == "gpt-5.4-2026-03-05"
    assert env.get("OPENAI_EXACT_MODEL_REQUIRED") == "true"
    assert env.get("OPENAI_REASONING_EFFORT") == "xhigh"
    assert env.get("OPENAI_ANALYSIS_STRICT") == "true"
    assert env.get("OPENAI_GENERATION_TIMEOUT_SECS") == "90"
    assert env.get("OPENAI_GENERATION_REASONING_EFFORT") == "low"
    assert env.get("OPENAI_JOB_GENERATION_MAX_OUTPUT_TOKENS") == "2200"
    assert "OPENAI_GPT52_REQUIRED" not in env

    assert env.get("SECURITY_STRICT_MODE") == "false"
    assert env.get("BREAK_GLASS_API_AUTH_ENABLED") == "false"
    assert env.get("CSRF_COOKIE_SECURE") == "false"
    assert env.get("SCREENING_COMPACT_RESULT_MODE") == "true"

    api_auth_key = env.get("BREAK_GLASS_API_AUTH_KEY", "")
    assert len(api_auth_key) >= 24
    assert not api_auth_key.lower().startswith("sk-")

    internal_token = env.get("INTERNAL_SERVICE_AUTH_TOKEN", "")
    assert len(internal_token) >= 24


def test_env_example_uses_exact_gpt54_contract() -> None:
    env_path = _repo_root() / ".env.example"
    env = _parse_env_file(env_path)

    assert env.get("OPENAI_MODEL") == "gpt-5.4-2026-03-05"
    assert env.get("OPENAI_EXACT_MODEL_REQUIRED") == "true"
    assert env.get("OPENAI_REASONING_EFFORT") == "xhigh"
    assert env.get("OPENAI_ANALYSIS_STRICT") == "true"
    assert env.get("OPENAI_GENERATION_TIMEOUT_SECS") == "90"
    assert env.get("OPENAI_GENERATION_REASONING_EFFORT") == "low"
    assert env.get("OPENAI_JOB_GENERATION_MAX_OUTPUT_TOKENS") == "2200"
    assert "OPENAI_GPT52_REQUIRED" not in env


def test_compose_dev_override_disables_strict_security_for_local_dev() -> None:
    compose_dev = (_repo_root() / "infra" / "docker-compose.dev.yml").read_text(encoding="utf-8")
    assert "SECURITY_STRICT_MODE=false" in compose_dev
    assert "CSRF_COOKIE_SECURE=false" in compose_dev


def test_compose_binds_orchestrator_to_localhost() -> None:
    compose = (_repo_root() / "infra" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:8000:8000" in compose
    assert "127.0.0.1:8102:8102" not in compose
    assert re.search(r"(?ms)^  sse:\n.*?^\s{4}expose:\n\s+- \"8102\"", compose)


def test_docs_describe_sse_as_internal_docker_service() -> None:
    readme = (_repo_root() / "README.md").read_text(encoding="utf-8")
    getting_started = (_repo_root() / "GETTING_STARTED.md").read_text(encoding="utf-8")

    assert "localhost:8102" not in readme
    assert "curl http://localhost:8102/health" not in getting_started
    assert "http://sse:8102/health" in getting_started
    assert "SSE is an internal service" in getting_started
    assert "SSE remains an internal Docker service" in readme


def test_run_e2e_uses_compose_dev_override() -> None:
    run_e2e = (_repo_root() / "scripts" / "run_e2e.sh").read_text(encoding="utf-8")
    assert "docker-compose.dev.yml" in run_e2e
    assert "BREAK_GLASS_API_AUTH_ENABLED=" in run_e2e
    assert "BREAK_GLASS_API_AUTH_KEY=" in run_e2e
    assert "local-e2e-break-glass-api-key-0123456789abcdef" in run_e2e
    assert "docker compose -f \"$COMPOSE_FILE\" -f \"$COMPOSE_DEV_FILE\" up -d --build" in run_e2e
    assert "docker compose -f \"$COMPOSE_FILE\" -f \"$COMPOSE_DEV_FILE\" down -v" in run_e2e


def test_gitleaks_config_allows_only_env_placeholder_tokens() -> None:
    config = (_repo_root() / ".gitleaks.toml").read_text(encoding="utf-8")
    assert "[allowlist]" in config
    assert "^\\.env(\\.local)?\\.example$" in config
    assert "BREAK_GLASS_API_AUTH_KEY=replace-with-32-char-break-glass-api-key" in config
    assert "BREAK_GLASS_UI_BASIC_AUTH_PASSWORD=replace-with-32-char-break-glass-ui-password" in config
    assert "AUTH_TOKEN_PEPPER=replace-with-32-char-secret-token-pepper" in config
    assert "INTERNAL_SERVICE_AUTH_TOKEN=replace-with-32-char-internal-service-token" in config


def test_secret_scan_workflow_uses_repo_gitleaks_config() -> None:
    workflow = (_repo_root() / ".github" / "workflows" / "secret-scan.yml").read_text(
        encoding="utf-8"
    )
    assert "--config /repo/.gitleaks.toml" in workflow


def test_ci_workflow_is_verification_only_and_builds_every_service() -> None:
    workflow = (_repo_root() / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "name: Test Suite" in workflow
    assert "Compile Python sources" in workflow
    assert "uv run --frozen python -m compileall services shared tests scripts" in workflow
    assert "docker-build-verification:" in workflow
    assert "Validate Compose configuration" in workflow
    assert "docker compose -f infra/docker-compose.yml config >/dev/null" in workflow
    assert "push: false" in workflow
    assert "DOCKERHUB_USERNAME" not in workflow
    assert "DOCKERHUB_TOKEN" not in workflow
    assert "KUBE_CONFIG" not in workflow
    assert "Deploy step placeholder" not in workflow
    for service in (
        "orchestrator",
        "job_requirement",
        "resume_analysis",
        "matching",
        "fairness",
        "explanation",
        "escalation",
        "sse",
    ):
        assert f"          - {service}" in workflow


def test_cd_workflow_publishes_all_services_to_ghcr() -> None:
    workflow = (_repo_root() / ".github" / "workflows" / "cd.yml").read_text(encoding="utf-8")

    assert "workflow_dispatch:" in workflow
    assert "packages: write" in workflow
    assert "Publish GHCR Images" in workflow
    assert "registry: ghcr.io" in workflow
    assert "ghcr.io/${{ github.repository }}-${{ matrix.service }}" in workflow
    assert "type=raw,value=latest,enable={{is_default_branch}}" in workflow
    assert "type=ref,event=tag" in workflow
    assert "DOCKERHUB_USERNAME" not in workflow
    assert "DOCKERHUB_TOKEN" not in workflow
    for service in (
        "orchestrator",
        "job_requirement",
        "resume_analysis",
        "matching",
        "fairness",
        "explanation",
        "escalation",
        "sse",
    ):
        assert f"          - {service}" in workflow


def test_readme_ci_cd_section_matches_github_actions_contract() -> None:
    readme = (_repo_root() / "README.md").read_text(encoding="utf-8")

    assert "`CI` runs on pull requests and `main` pushes." in readme
    assert "verifies that every service Dockerfile builds successfully" in readme
    assert "`CD` builds and pushes Docker images for every service to GHCR" in readme
    assert "`CI / Test Suite`" in readme
    assert "`CI / Docker Build Verification`" in readme
    assert "DOCKERHUB_USERNAME" not in readme
    assert "DOCKERHUB_TOKEN" not in readme
    assert "KUBE_CONFIG" not in readme
