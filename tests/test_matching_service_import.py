"""Regression test for matching service module import dependencies."""
from __future__ import annotations

import importlib


def test_matching_service_imports_successfully():
    module = importlib.import_module("services.matching.app")
    assert hasattr(module, "app")
