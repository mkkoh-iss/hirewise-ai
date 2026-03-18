"""Telemetry action-to-step mapping parity tests."""
from __future__ import annotations

import json
import re
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "docs" / "UI_CONTRACT_MANIFEST.json"
TELEMETRY_JS_PATH = REPO_ROOT / "services" / "orchestrator" / "static" / "ui_telemetry.js"
STEP_REGISTRY_PATH = REPO_ROOT / "docs" / "UI_STEP_ID_REGISTRY.md"


def _manifest_mutating_actions() -> list[str]:
    payload = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return list(payload.get("mutating_form_actions") or [])


def _telemetry_action_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    pattern = re.compile(r'^\s*"(?P<path>/ui/[^"]+)":\s*"(?P<step>[a-z0-9_]+)",?\s*$')
    for line in TELEMETRY_JS_PATH.read_text(encoding="utf-8").splitlines():
        match = pattern.match(line)
        if not match:
            continue
        mapping[match.group("path")] = match.group("step")
    return mapping


def _step_registry_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    row_pattern = re.compile(r"^\|\s*`(?P<path>/ui/[^`]+)`\s*\|\s*`(?P<step>[a-z0-9_]+)`\s*\|\s*$")
    for line in STEP_REGISTRY_PATH.read_text(encoding="utf-8").splitlines():
        match = row_pattern.match(line.strip())
        if not match:
            continue
        mapping[match.group("path")] = match.group("step")
    return mapping


def test_manifest_actions_are_covered_by_explicit_telemetry_step_ids():
    actions = _manifest_mutating_actions()
    mapping = _telemetry_action_map()

    missing = sorted(action for action in actions if action not in mapping)
    assert not missing, f"Missing telemetry action-step mappings for: {missing}"


def test_step_registry_matches_telemetry_action_map_for_manifest_actions():
    actions = _manifest_mutating_actions()
    telemetry_map = _telemetry_action_map()
    registry_map = _step_registry_map()

    mismatches: list[str] = []
    for action in actions:
        telemetry_step = telemetry_map.get(action)
        registry_step = registry_map.get(action)
        if telemetry_step != registry_step:
            mismatches.append(
                f"{action}: telemetry={telemetry_step!r}, registry={registry_step!r}"
            )

    assert not mismatches, "Step registry mismatches detected: " + "; ".join(mismatches)
