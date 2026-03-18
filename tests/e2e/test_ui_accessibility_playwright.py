"""Accessibility quality gates for core UI surfaces using axe-core."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.ui_playwright_utils import base_url, require_playwright, require_playwright_gate_enabled, run_axe_audit


ROUTES = [
    "/ui/admin/jobs",
    "/ui/admin/candidates",
    "/ui/admin/screenings",
    "/ui/admin/reviews",
    "/ui/admin/ux",
    "/ui/candidate/jobs",
    "/ui/candidate/applications",
]

VARIANTS = ["control", "redesign"]

VIEWPORTS = [
    {"name": "desktop", "width": 1366, "height": 900},
    {"name": "tablet", "width": 1024, "height": 768},
    {"name": "mobile", "width": 390, "height": 844},
]
EXCEPTIONS_PATH = Path(__file__).resolve().parent / "axe_exceptions.json"


def _load_axe_exceptions() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    payload = json.loads(EXCEPTIONS_PATH.read_text(encoding="utf-8"))
    exceptions_raw = payload.get("exceptions") or []
    exceptions: list[dict[str, str]] = []
    expired: list[dict[str, str]] = []
    today = date.today()

    for item in exceptions_raw:
        if not isinstance(item, dict):
            continue
        route = str(item.get("route") or "").strip()
        rule_id = str(item.get("rule_id") or "").strip()
        owner = str(item.get("owner") or "").strip()
        reason = str(item.get("reason") or "").strip()
        expires_on = str(item.get("expires_on") or "").strip()
        target = str(item.get("target") or "").strip()
        if not (route and rule_id and owner and reason and expires_on):
            continue
        normalized = {
            "route": route,
            "rule_id": rule_id,
            "owner": owner,
            "reason": reason,
            "expires_on": expires_on,
            "target": target,
        }
        try:
            expiry = date.fromisoformat(expires_on)
        except ValueError:
            expired.append(normalized)
            continue
        if expiry < today:
            expired.append(normalized)
            continue
        exceptions.append(normalized)
    return exceptions, expired


def _violation_target(violation: dict[str, Any]) -> str:
    nodes = violation.get("nodes") or []
    if nodes and isinstance(nodes[0], dict):
        node_targets = nodes[0].get("target") or []
        if isinstance(node_targets, list) and node_targets:
            return str(node_targets[0])
    return ""


def _is_exception_match(*, route: str, violation: dict[str, Any], active_exceptions: list[dict[str, str]]) -> bool:
    rule_id = str(violation.get("id") or "")
    target = _violation_target(violation)
    for item in active_exceptions:
        if item["route"] != route:
            continue
        if item["rule_id"] != rule_id:
            continue
        expected_target = item.get("target") or ""
        if expected_target and expected_target != target:
            continue
        return True
    return False


def _format_violations(violations: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for violation in violations:
        target = _violation_target(violation)
        lines.append(
            f"{violation.get('id')} ({violation.get('impact')}): "
            f"{violation.get('help')} target={target}"
        )
    return "\n".join(lines)


def test_axe_exceptions_are_not_expired():
    _active, expired = _load_axe_exceptions()
    assert not expired, f"Expired/invalid axe exceptions detected: {expired}"


@pytest.mark.e2e
@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("viewport", VIEWPORTS, ids=[item["name"] for item in VIEWPORTS])
def test_ui_pages_have_no_serious_or_critical_axe_violations(route: str, viewport: dict[str, int | str], variant: str):
    require_playwright_gate_enabled()
    active_exceptions, expired_exceptions = _load_axe_exceptions()
    assert not expired_exceptions, f"Expired/invalid axe exceptions detected: {expired_exceptions}"
    sync_playwright = require_playwright()
    app_base_url = base_url()

    full_url = f"{app_base_url}{route}?ui_variant={variant}"

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": int(viewport["width"]), "height": int(viewport["height"])})
        page = context.new_page()
        page.goto(full_url, wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        violations = run_axe_audit(page)
        exception_route = f"{route}?ui_variant={variant}"
        blocking = [
            violation
            for violation in violations
            if str(violation.get("impact") or "").lower() in {"serious", "critical"}
            and not _is_exception_match(route=exception_route, violation=violation, active_exceptions=active_exceptions)
        ]

        context.close()
        browser.close()

    assert not blocking, _format_violations(blocking)
