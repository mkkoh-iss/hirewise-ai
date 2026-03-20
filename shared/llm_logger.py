"""Logger for LLM inputs/outputs to support thesis reproducibility.

Set ``LLM_LOGGING_ENABLED=true`` (or ``1`` / ``yes``) to activate.
Log files are written as JSONL to the directory pointed to by ``LLM_LOG_DIR``
(default: ``evaluation/llm_logs``).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

def _logging_enabled() -> bool:
    return os.getenv("LLM_LOGGING_ENABLED", "false").lower() in ("1", "true", "yes")


def _log_dir() -> Path:
    return Path(os.getenv("LLM_LOG_DIR", "evaluation/llm_logs"))


def log_llm_call(
    *,
    agent_name: str,
    system_prompt: str,
    user_text: str,
    response_text: Optional[str],
    model: str,
    temperature: float,
    trace_id: str = "",
) -> None:
    """Append a single LLM call record to a JSONL log file.

    Does nothing when ``LLM_LOGGING_ENABLED`` is falsy (the default).  Each
    call is persisted as a single JSON line in
    ``{LLM_LOG_DIR}/{agent_name}_{YYYYMMDD}.jsonl``.

    Args:
        agent_name: Identifier of the calling agent (e.g. ``"ExplanationAgent"``).
        system_prompt: The system prompt sent to the model.
        user_text: The user message sent to the model (truncated to 5 000 chars).
        response_text: The raw text returned by the model (truncated to 5 000 chars).
        model: The model name / version used for this call.
        temperature: The temperature parameter used for this call.
        trace_id: Optional trace/run identifier for correlation.
    """
    if not _logging_enabled():
        return
    log_dir = _log_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    entry = {
        "timestamp": now.isoformat(),
        "agent_name": agent_name,
        # Preserve the legacy field for downstream readers while standardizing
        # on agent_name for new code and tests.
        "agent": agent_name,
        "model": model,
        "temperature": temperature,
        "trace_id": trace_id,
        "system_prompt": system_prompt[:5000],
        "user_text": user_text[:5000],
        "response_text": response_text[:5000] if response_text else None,
    }
    log_file = log_dir / f"{agent_name}_{now.strftime('%Y%m%d')}.jsonl"
    with open(log_file, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=True) + "\n")
