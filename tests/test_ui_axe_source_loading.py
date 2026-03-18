"""Deterministic axe-core source loading tests."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e import ui_playwright_utils as pw_utils


def _reset_axe_cache() -> None:
    pw_utils._AXE_SOURCE_CACHE = None  # type: ignore[attr-defined]


def test_load_axe_source_uses_vendored_file_by_default(monkeypatch):
    monkeypatch.delenv("AXE_CORE_SOURCE_PATH", raising=False)
    _reset_axe_cache()

    source = pw_utils._load_axe_source()

    vendor_path = Path(__file__).resolve().parents[1] / "tests" / "e2e" / "vendor" / "axe.min.js"
    assert vendor_path.is_file()
    assert len(source) > 100000


def test_load_axe_source_honors_local_override(monkeypatch, tmp_path):
    custom_source = tmp_path / "axe.min.js"
    custom_source.write_text("window.axe={run:async()=>({violations:[]})};", encoding="utf-8")
    monkeypatch.setenv("AXE_CORE_SOURCE_PATH", str(custom_source))
    _reset_axe_cache()

    source = pw_utils._load_axe_source()

    assert source == "window.axe={run:async()=>({violations:[]})};"


def test_load_axe_source_raises_when_source_file_missing(monkeypatch):
    monkeypatch.setenv("AXE_CORE_SOURCE_PATH", "/tmp/does-not-exist/axe.min.js")
    _reset_axe_cache()

    with pytest.raises(AssertionError, match="axe-core source not found"):
        pw_utils._load_axe_source()
