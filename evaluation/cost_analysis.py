"""Latency and token cost analysis for HireWise-AI evaluation runs.

Provides two public functions:

- ``analyze_screening_latency``: computes percentile latency stats from a list
  of evaluation result dicts that each contain a ``latency_ms`` field.
- ``estimate_token_costs``: reads JSONL log files produced by
  ``shared.llm_logger`` and estimates OpenAI API costs.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


# GPT-4o pricing (as of mid-2024 reference); update if pricing changes.
_INPUT_COST_PER_MILLION_TOKENS = 2.50
_OUTPUT_COST_PER_MILLION_TOKENS = 10.0
_CHARS_PER_TOKEN = 4.0  # rough approximation


def analyze_screening_latency(evaluation_results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute latency statistics from a list of evaluation results.

    Each result dict must contain a ``latency_ms`` key with a numeric value.

    Args:
        evaluation_results: Output list from ``evaluation.run_evaluation``.

    Returns:
        Dict with ``count``, ``mean_ms``, ``median_ms``, ``p95_ms``,
        ``p99_ms``, ``min_ms``, ``max_ms``.
    """
    latencies = [
        float(r["latency_ms"])
        for r in evaluation_results
        if "latency_ms" in r and r["latency_ms"]
    ]
    if not latencies:
        return {"error": "no latency data"}

    latencies.sort()
    n = len(latencies)
    return {
        "count": n,
        "mean_ms": round(sum(latencies) / n, 2),
        "median_ms": round(latencies[n // 2], 2),
        "p95_ms": round(latencies[int(n * 0.95)], 2),
        "p99_ms": round(latencies[int(n * 0.99)] if n >= 100 else latencies[-1], 2),
        "min_ms": round(latencies[0], 2),
        "max_ms": round(latencies[-1], 2),
    }


def estimate_token_costs(llm_log_dir: str = "evaluation/llm_logs") -> Dict[str, Any]:
    """Estimate API costs from logged LLM calls.

    Reads all ``*.jsonl`` files in *llm_log_dir* (written by
    ``shared.llm_logger``) and estimates token counts / costs using a rough
    4-chars-per-token conversion and the GPT-4o price schedule.

    Args:
        llm_log_dir: Path to the directory containing JSONL log files.

    Returns:
        Dict with ``total_calls``, ``estimated_input_tokens``,
        ``estimated_output_tokens``, ``estimated_cost_usd``,
        ``cost_per_screening_usd``.
    """
    input_chars = 0
    output_chars = 0
    call_count = 0

    log_path = Path(llm_log_dir)
    if not log_path.exists():
        return {"error": "no LLM logs found"}

    for log_file in log_path.glob("*.jsonl"):
        for line in log_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            input_chars += len(entry.get("system_prompt", "")) + len(
                entry.get("user_text", "")
            )
            output_chars += len(entry.get("response_text", "") or "")
            call_count += 1

    input_tokens = input_chars / _CHARS_PER_TOKEN
    output_tokens = output_chars / _CHARS_PER_TOKEN
    total_cost = (
        input_tokens * _INPUT_COST_PER_MILLION_TOKENS
        + output_tokens * _OUTPUT_COST_PER_MILLION_TOKENS
    ) / 1_000_000

    return {
        "total_calls": call_count,
        "estimated_input_tokens": int(input_tokens),
        "estimated_output_tokens": int(output_tokens),
        "estimated_cost_usd": round(total_cost, 4),
        "cost_per_screening_usd": round(
            total_cost / max(call_count, 1), 6
        ),
    }
