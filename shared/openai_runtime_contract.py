"""Stdlib-only OpenAI runtime contract helpers for startup validation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

DEFAULT_OPENAI_MODEL = "gpt-5.4-2026-03-05"
DEFAULT_OPENAI_REASONING_EFFORT = "xhigh"
ALLOWED_OPENAI_REASONING_EFFORTS = frozenset({"none", "low", "medium", "high", "xhigh"})
OPENAI_ANALYSIS_STRICT_DEFAULT = True
OPENAI_EXACT_MODEL_REQUIRED_DEFAULT = True
DEPRECATED_EXACT_MODEL_ENV = "OPENAI_GPT52_REQUIRED"
REMEDIATION_HINT = (
    "Update .env to match the repo contract or recopy from .env.local.example."
)


@dataclass(frozen=True, slots=True)
class RuntimeValidationIssue:
    code: str
    message: str


def env_bool_from_mapping(env: Mapping[str, Any], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def build_openai_runtime_settings(env: Mapping[str, Any]) -> dict[str, Any]:
    api_key = str(env.get("OPENAI_API_KEY") or "").strip()
    model = str(env.get("OPENAI_MODEL") or DEFAULT_OPENAI_MODEL).strip() or DEFAULT_OPENAI_MODEL
    reasoning_effort = (
        str(env.get("OPENAI_REASONING_EFFORT") or DEFAULT_OPENAI_REASONING_EFFORT).strip().lower()
        or DEFAULT_OPENAI_REASONING_EFFORT
    )
    analysis_strict = env_bool_from_mapping(
        env,
        "OPENAI_ANALYSIS_STRICT",
        OPENAI_ANALYSIS_STRICT_DEFAULT,
    )
    exact_model_required = env_bool_from_mapping(
        env,
        "OPENAI_EXACT_MODEL_REQUIRED",
        OPENAI_EXACT_MODEL_REQUIRED_DEFAULT,
    )
    required_model = (
        str(env.get("OPENAI_REQUIRED_MODEL") or DEFAULT_OPENAI_MODEL).strip()
        or DEFAULT_OPENAI_MODEL
    )
    deprecated_exact_model_env_present = DEPRECATED_EXACT_MODEL_ENV in env
    return {
        "api_key": api_key,
        "model": model,
        "reasoning_effort": reasoning_effort,
        "analysis_strict": analysis_strict,
        "exact_model_required": exact_model_required,
        "required_model": required_model,
        "deprecated_exact_model_env_present": deprecated_exact_model_env_present,
    }


def validate_openai_runtime_settings(settings: Mapping[str, Any]) -> list[RuntimeValidationIssue]:
    model = str(settings.get("model") or "").strip() or DEFAULT_OPENAI_MODEL
    reasoning_effort = (
        str(settings.get("reasoning_effort") or "").strip().lower()
        or DEFAULT_OPENAI_REASONING_EFFORT
    )
    analysis_strict = bool(settings.get("analysis_strict"))
    exact_model_required = bool(settings.get("exact_model_required"))
    required_model = (
        str(settings.get("required_model") or DEFAULT_OPENAI_MODEL).strip()
        or DEFAULT_OPENAI_MODEL
    )
    api_key = str(settings.get("api_key") or "").strip()

    issues: list[RuntimeValidationIssue] = []
    if bool(settings.get("deprecated_exact_model_env_present")):
        issues.append(
            RuntimeValidationIssue(
                code="MODEL_RUNTIME_MISCONFIG",
                message=(
                    f"{DEPRECATED_EXACT_MODEL_ENV} is removed. "
                    f"Delete it and use OPENAI_EXACT_MODEL_REQUIRED=true with OPENAI_MODEL={DEFAULT_OPENAI_MODEL}."
                ),
            )
        )
    if reasoning_effort not in ALLOWED_OPENAI_REASONING_EFFORTS:
        allowed = ", ".join(sorted(ALLOWED_OPENAI_REASONING_EFFORTS))
        issues.append(
            RuntimeValidationIssue(
                code="MODEL_RUNTIME_MISCONFIG",
                message=f"OPENAI_REASONING_EFFORT must be one of: {allowed}",
            )
        )
    if exact_model_required and required_model != DEFAULT_OPENAI_MODEL:
        issues.append(
            RuntimeValidationIssue(
                code="MODEL_RUNTIME_MISCONFIG",
                message=(
                    f"OPENAI_REQUIRED_MODEL must be {DEFAULT_OPENAI_MODEL} when exact model enforcement is enabled"
                ),
            )
        )
    if exact_model_required and model != required_model:
        issues.append(
            RuntimeValidationIssue(
                code="MODEL_RUNTIME_MISCONFIG",
                message=f"OPENAI_MODEL must be {required_model} when exact model enforcement is enabled",
            )
        )
    if analysis_strict and reasoning_effort != DEFAULT_OPENAI_REASONING_EFFORT:
        issues.append(
            RuntimeValidationIssue(
                code="MODEL_RUNTIME_MISCONFIG",
                message=(
                    f"OPENAI_ANALYSIS_STRICT=true requires OPENAI_REASONING_EFFORT={DEFAULT_OPENAI_REASONING_EFFORT}"
                ),
            )
        )
    if analysis_strict and not api_key:
        issues.append(
            RuntimeValidationIssue(
                code="MODEL_UNAVAILABLE",
                message="OPENAI_ANALYSIS_STRICT=true requires OPENAI_API_KEY",
            )
        )
    return issues
