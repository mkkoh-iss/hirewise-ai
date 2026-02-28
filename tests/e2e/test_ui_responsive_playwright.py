"""Responsive layout quality gates for major UI surfaces."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.ui_playwright_utils import base_url, require_playwright, require_playwright_gate_enabled


ROUTES = [
    "/ui/admin/jobs?ui_variant=redesign",
    "/ui/admin/candidates?ui_variant=redesign",
    "/ui/admin/screenings?ui_variant=redesign",
    "/ui/admin/constitution?ui_variant=redesign",
    "/ui/admin/ux?ui_variant=redesign",
    "/ui/candidate/jobs?ui_variant=redesign",
    "/ui/candidate/applications?ui_variant=redesign",
]

VIEWPORTS = [
    {"name": "desktop", "width": 1366, "height": 900},
    {"name": "laptop", "width": 1280, "height": 800},
    {"name": "tablet", "width": 1024, "height": 768},
    {"name": "mobile", "width": 390, "height": 844},
]


def _slugify_route(route: str) -> str:
    route_path = route.split("?", 1)[0].strip("/")
    if not route_path:
        return "root"
    return route_path.replace("/", "-")


@pytest.mark.e2e
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("viewport", VIEWPORTS, ids=[item["name"] for item in VIEWPORTS])
def test_ui_surfaces_avoid_horizontal_overflow(route: str, viewport: dict[str, int | str]):
    require_playwright_gate_enabled()
    sync_playwright = require_playwright()
    app_base_url = base_url()
    artifact_dir = Path(__file__).resolve().parent / "artifacts" / "ui-responsive"
    artifact_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": int(viewport["width"]), "height": int(viewport["height"])})
        page = context.new_page()
        page.goto(f"{app_base_url}{route}", wait_until="domcontentloaded")
        page.wait_for_timeout(400)

        overflow = page.evaluate(
            """
            () => ({
              scrollWidth: Math.max(
                document.documentElement.scrollWidth,
                document.body ? document.body.scrollWidth : 0
              ),
              clientWidth: document.documentElement.clientWidth
            })
            """
        )
        screenshot_path = artifact_dir / (
            f"{_slugify_route(route)}-{viewport['name']}-{viewport['width']}x{viewport['height']}.png"
        )
        page.screenshot(path=str(screenshot_path), full_page=True)

        context.close()
        browser.close()

    scroll_width = int(overflow["scrollWidth"])
    client_width = int(overflow["clientWidth"])
    assert scroll_width <= client_width + 2
