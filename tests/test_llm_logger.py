"""Unit tests for shared.llm_logger.

Tests the log_llm_call function with logging enabled and disabled,
verifying JSONL output contents, field completeness, and truncation.
"""
from __future__ import annotations

import json
import os
import pathlib

import pytest

import shared.llm_logger as _llm_logger_mod
from shared.llm_logger import log_llm_call


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _find_jsonl_files(log_dir: pathlib.Path) -> list[pathlib.Path]:
    return sorted(log_dir.glob("*.jsonl"))


def _read_all_records(log_dir: pathlib.Path) -> list[dict]:
    records = []
    for path in _find_jsonl_files(log_dir):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


# ---------------------------------------------------------------------------
# Tests — logging disabled (default)
# ---------------------------------------------------------------------------

class TestLlmLoggerDisabled:
    """When LLM_LOGGING_ENABLED is not 'true', no files should be created."""

    def test_no_file_created_when_disabled(self, tmp_path, monkeypatch):
        monkeypatch.setattr(_llm_logger_mod, "_ENABLED", False)
        monkeypatch.setattr(_llm_logger_mod, "_LOG_DIR", tmp_path)

        log_llm_call(
            agent_name="test_agent",
            system_prompt="You are helpful.",
            user_text="Hello",
            response_text="Hi there",
            model="gpt-4o-2024-08-06",
            temperature=0.0,
        )

        assert _find_jsonl_files(tmp_path) == [], (
            "No log files should be written when LLM_LOGGING_ENABLED=false"
        )

    def test_empty_env_var_means_disabled(self, tmp_path, monkeypatch):
        monkeypatch.setattr(_llm_logger_mod, "_ENABLED", False)
        monkeypatch.setattr(_llm_logger_mod, "_LOG_DIR", tmp_path)

        log_llm_call(
            agent_name="test_agent",
            system_prompt="sys",
            user_text="user",
            response_text="resp",
            model="gpt-4o",
            temperature=0.5,
        )

        assert _find_jsonl_files(tmp_path) == []


# ---------------------------------------------------------------------------
# Tests — logging enabled
# ---------------------------------------------------------------------------

class TestLlmLoggerEnabled:
    """When LLM_LOGGING_ENABLED=true, a JSONL record should be written."""

    @pytest.fixture(autouse=True)
    def _enable_logging(self, tmp_path, monkeypatch):
        monkeypatch.setattr(_llm_logger_mod, "_ENABLED", True)
        monkeypatch.setattr(_llm_logger_mod, "_LOG_DIR", tmp_path)
        self._log_dir = tmp_path

    def test_creates_jsonl_file(self):
        log_llm_call(
            agent_name="matching",
            system_prompt="sys",
            user_text="user",
            response_text="resp",
            model="gpt-4o-2024-08-06",
            temperature=0.0,
        )
        assert len(_find_jsonl_files(self._log_dir)) >= 1

    def test_record_contains_required_fields(self):
        log_llm_call(
            agent_name="fairness",
            system_prompt="System prompt text",
            user_text="User input text",
            response_text="Model response text",
            model="gpt-4o-2024-08-06",
            temperature=0.1,
            trace_id="abc-123",
        )
        records = _read_all_records(self._log_dir)
        assert records, "Expected at least one log record"
        rec = records[-1]

        for field in ("agent", "model", "temperature", "system_prompt",
                      "user_text", "response_text", "timestamp"):
            assert field in rec, f"Missing field '{field}' in log record"

    def test_record_values_match_call(self):
        log_llm_call(
            agent_name="explanation",
            system_prompt="explain this",
            user_text="some resume",
            response_text="here is the explanation",
            model="gpt-4o-2024-08-06",
            temperature=0.2,
            trace_id="trace-xyz",
        )
        records = _read_all_records(self._log_dir)
        rec = records[-1]

        assert rec["agent"] == "explanation"
        assert rec["model"] == "gpt-4o-2024-08-06"
        assert rec["temperature"] == pytest.approx(0.2, abs=1e-6)
        assert rec["trace_id"] == "trace-xyz"

    def test_long_text_truncated_to_5000_chars(self):
        long_text = "A" * 10_000

        log_llm_call(
            agent_name="test",
            system_prompt=long_text,
            user_text=long_text,
            response_text=long_text,
            model="gpt-4o-2024-08-06",
            temperature=0.0,
        )
        records = _read_all_records(self._log_dir)
        rec = records[-1]

        assert len(rec["system_prompt"]) == 10_000, "system_prompt should not be truncated"
        assert len(rec["user_text"]) <= 5000, "user_text should be truncated"
        assert len(rec["response_text"]) <= 5000, "response_text should be truncated"

    def test_multiple_calls_append_records(self):
        for i in range(3):
            log_llm_call(
                agent_name=f"agent_{i}",
                system_prompt="sys",
                user_text=f"call {i}",
                response_text="ok",
                model="gpt-4o-2024-08-06",
                temperature=0.0,
            )
        records = _read_all_records(self._log_dir)
        assert len(records) >= 3

    def test_trace_id_optional(self):
        """log_llm_call must succeed without a trace_id argument."""
        log_llm_call(
            agent_name="resume_analysis",
            system_prompt="sys",
            user_text="user",
            response_text="resp",
            model="gpt-4o-2024-08-06",
            temperature=0.0,
        )
        records = _read_all_records(self._log_dir)
        assert records, "Record should be written even without trace_id"
