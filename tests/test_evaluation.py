"""Evaluation tests against the benchmark dataset.

Loads a 10-entry subset of the benchmark and asserts minimum quality
thresholds to prevent regression.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

import pytest

DATASET_PATH = Path(__file__).parent.parent / "evaluation" / "dataset" / "benchmark.json"

if os.getenv("RUN_LIVE_OPENAI") != "1" or not os.getenv("OPENAI_API_KEY"):
    pytest.skip("RUN_LIVE_OPENAI=1 and OPENAI_API_KEY are required for evaluation benchmarks", allow_module_level=True)

pytestmark = pytest.mark.live


def _load_subset(n: int = 10) -> List[Dict[str, Any]]:
    """Return the first *n* entries from the benchmark."""
    entries = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    return entries[:n]


def _normalise(skill: str) -> str:
    try:
        from shared.skill_taxonomy import normalize_skill
        return normalize_skill(skill)
    except Exception:
        return skill.strip().lower()


def _compute_skill_f1(results: List[Dict[str, Any]]) -> float:
    """Compute aggregate F1 for skill extraction across results."""
    total_tp = total_fp = total_fn = 0
    for r in results:
        gt = r["ground_truth"]
        expected = {_normalise(s) for s in gt.get("expected_skills", [])}
        trace = r.get("trace", {})
        profile = trace.get("resume_analysis", {}).get("candidate_profile", {})
        extracted = {_normalise(s) for s in profile.get("skills", [])}
        total_tp += len(extracted & expected)
        total_fp += len(extracted - expected)
        total_fn += len(expected - extracted)
    precision = total_tp / (total_tp + total_fp) if (total_tp + total_fp) > 0 else 0.0
    recall = total_tp / (total_tp + total_fn) if (total_tp + total_fn) > 0 else 0.0
    return 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0


def _spearman(xs: List[float], ys: List[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0

    def _rank(lst: List[float]) -> List[float]:
        sorted_lst = sorted(enumerate(lst), key=lambda t: t[1])
        ranks = [0.0] * n
        for ri, (oi, _) in enumerate(sorted_lst):
            ranks[oi] = float(ri + 1)
        return ranks

    rx, ry = _rank(xs), _rank(ys)
    d_sq = sum((a - b) ** 2 for a, b in zip(rx, ry))
    return 1.0 - (6.0 * d_sq) / (n * (n * n - 1))


def _compute_score_spearman(results: List[Dict[str, Any]]) -> float:
    system_scores: List[float] = []
    expert_scores: List[float] = []
    for r in results:
        gt = r["ground_truth"]
        expert = gt.get("expert_fit_score")
        trace = r.get("trace", {})
        system = (
            trace.get("candidate_matching", {})
            .get("matching_score", {})
            .get("score")
        )
        if expert is not None and system is not None:
            expert_scores.append(float(expert))
            system_scores.append(float(system))
    return _spearman(system_scores, expert_scores)


def _compute_action_accuracy(results: List[Dict[str, Any]]) -> float:
    correct = total = 0
    for r in results:
        gt = r["ground_truth"]
        expected = gt.get("expected_action", "")
        trace = r.get("trace", {})
        action = (
            trace.get("escalation_decision", {})
            .get("escalation_decision", {})
            .get("action", "")
        )
        if not action:
            action = r.get("screening_result", {}).get("action", "")
        total += 1
        if action.upper() == expected.upper():
            correct += 1
    return correct / total if total > 0 else 0.0


@pytest.mark.asyncio
async def test_skill_extraction_f1_threshold():
    """Skill extraction F1 must be at least 0.6 on benchmark subset."""
    if not DATASET_PATH.exists():
        pytest.skip("Benchmark dataset not found")

    from evaluation.run_evaluation import _run_single

    entries = _load_subset(10)
    results = []
    for entry in entries:
        try:
            result = await _run_single(entry)
            results.append(result)
        except Exception:
            results.append(
                {"ground_truth": entry["ground_truth"], "trace": {}, "error": True}
            )

    f1 = _compute_skill_f1(results)
    assert f1 >= 0.6, f"Skill extraction F1 {f1:.4f} is below threshold 0.6"


@pytest.mark.asyncio
async def test_action_accuracy_threshold():
    """Action accuracy must be at least 0.7 on benchmark subset."""
    if not DATASET_PATH.exists():
        pytest.skip("Benchmark dataset not found")

    from evaluation.run_evaluation import _run_single

    entries = _load_subset(10)
    results = []
    for entry in entries:
        try:
            result = await _run_single(entry)
            results.append(result)
        except Exception:
            results.append(
                {
                    "ground_truth": entry["ground_truth"],
                    "trace": {},
                    "screening_result": {},
                    "error": True,
                }
            )

    acc = _compute_action_accuracy(results)
    assert acc >= 0.7, f"Action accuracy {acc:.4f} is below threshold 0.7"


@pytest.mark.asyncio
async def test_score_spearman_threshold():
    """Spearman correlation between system and expert score must be >= 0.5."""
    if not DATASET_PATH.exists():
        pytest.skip("Benchmark dataset not found")

    from evaluation.run_evaluation import _run_single

    entries = _load_subset(10)
    results = []
    for entry in entries:
        try:
            result = await _run_single(entry)
            results.append(result)
        except Exception:
            results.append({"ground_truth": entry["ground_truth"], "trace": {}})

    rho = _compute_score_spearman(results)
    assert rho >= 0.5, f"Spearman correlation {rho:.4f} is below threshold 0.5"
