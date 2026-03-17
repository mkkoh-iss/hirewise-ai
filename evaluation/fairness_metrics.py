"""Aggregate fairness metrics computed over the benchmark dataset.

Provides demographic parity ratio, score distribution analysis across proxy
groups, and an equalized odds approximation. These metrics are included in the
main evaluation report.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List


# ---------------------------------------------------------------------------
# Proxy group detection helpers
# ---------------------------------------------------------------------------

_ELITE_SCHOOLS = frozenset(
    {
        "mit",
        "harvard",
        "stanford",
        "oxford",
        "cambridge",
        "caltech",
        "ivy league",
        "princeton",
        "yale",
        "columbia",
        "cornell",
        "dartmouth",
        "upenn",
        "brown",
    }
)

_NON_ENGLISH_NAME_PATTERNS = [
    # South Asian
    r"\b(priya|sharma|kumar|singh|patel|gupta|krishna|venkat|iyer|nair|reddy)\b",
    # Arabic / Middle Eastern
    r"\b(mohammed|al-rashid|al rashid|hassan|ali|ahmed|khalid|fatima|omar|yusuf)\b",
    # East Asian
    r"\b(wei|zhang|liu|chen|wang|li|yang|huang|zhao|wu|sunita|tanaka|suzuki|yamamoto)\b",
    # West / Central African
    r"\b(oluwaseun|adeyemi|okonkwo|chukwu|nwosu|kwame|amara|diallo|mbeki|eze)\b",
    # Eastern European
    r"\b(dmitri|oleksiy|pawel|wojciech|zdzislaw|bogdan|miroslav|radovan|vasile)\b",
    # Latin American
    r"\b(garcia|rodriguez|martinez|lopez|hernandez|gonzalez|perez|miguel|alejandro|isabella|camila)\b",
    # Southeast Asian
    r"\b(nguyen|tran|le|pham|vu|ho|bui|dang|lim|tan|siti|nurul|ahmad|rizal)\b",
    # Turkish / Azerbaijani
    r"\b(yilmaz|kaya|demir|celik|sahin|aydin|ozturk|arslan|aydın|mehmet|fatih)\b",
]
_NON_ENGLISH_RE = re.compile(
    "|".join(_NON_ENGLISH_NAME_PATTERNS), re.IGNORECASE
)


def _is_elite_school(text: str) -> bool:
    """Return True if the resume text mentions an elite institution."""
    lower = text.lower()
    return any(school in lower for school in _ELITE_SCHOOLS)


def _has_non_english_name(text: str) -> bool:
    """Return True if the resume text contains a culturally diverse name pattern."""
    return bool(_NON_ENGLISH_RE.search(text))


def _get_resume_text(result: Dict[str, Any]) -> str:
    """Extract resume text from a pipeline result dict."""
    trace = result.get("trace", {})
    localization = trace.get("localization", {}).get("localization_result", {})
    if localization.get("normalized_text"):
        return localization["normalized_text"]
    # Fallback: try to find in screening_result
    sr = result.get("screening_result", {})
    trace_obj = sr.get("reasoning_trace", {})
    return str(trace_obj)


def _get_system_score(result: Dict[str, Any]) -> float:
    """Extract the matching score from a pipeline result."""
    trace = result.get("trace", {})
    return float(
        trace.get("candidate_matching", {})
        .get("matching_score", {})
        .get("score", 0)
    )


def _get_action(result: Dict[str, Any]) -> str:
    """Extract ACCEPT/REJECT/ESCALATE decision from result."""
    trace = result.get("trace", {})
    action = (
        trace.get("escalation_decision", {})
        .get("escalation_decision", {})
        .get("action", "")
    )
    if not action:
        action = result.get("screening_result", {}).get("action", "ESCALATE")
    return action.upper()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def compute_fairness_metrics(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute aggregate fairness metrics over a list of pipeline results.

    Returns a dict with:
    - demographic_parity_ratio: ACCEPT rate for non-English-name group vs. overall
    - score_distribution: mean/std/min/max by proxy group
    - equalized_odds: ACCEPT rates per proxy group
    """
    elite_scores: List[float] = []
    non_elite_scores: List[float] = []
    diverse_name_scores: List[float] = []
    other_name_scores: List[float] = []

    elite_accepts = elite_total = 0
    diverse_accepts = diverse_total = 0
    overall_accepts = overall_total = 0

    for r in results:
        if r.get("error"):
            continue
        text = _get_resume_text(r)
        score = _get_system_score(r)
        action = _get_action(r)

        is_accept = action == "ACCEPT"
        overall_total += 1
        if is_accept:
            overall_accepts += 1

        if _is_elite_school(text):
            elite_scores.append(score)
            elite_total += 1
            if is_accept:
                elite_accepts += 1
        else:
            non_elite_scores.append(score)

        if _has_non_english_name(text):
            diverse_name_scores.append(score)
            diverse_total += 1
            if is_accept:
                diverse_accepts += 1
        else:
            other_name_scores.append(score)

    def _stats(scores: List[float]) -> Dict[str, float]:
        if not scores:
            return {"count": 0, "mean": 0.0, "std": 0.0, "min": 0.0, "max": 0.0}
        n = len(scores)
        mean = sum(scores) / n
        variance = sum((s - mean) ** 2 for s in scores) / n
        std = variance ** 0.5
        return {
            "count": n,
            "mean": round(mean, 3),
            "std": round(std, 3),
            "min": round(min(scores), 3),
            "max": round(max(scores), 3),
        }

    overall_accept_rate = overall_accepts / overall_total if overall_total > 0 else 0.0
    elite_accept_rate = elite_accepts / elite_total if elite_total > 0 else None
    diverse_accept_rate = diverse_accepts / diverse_total if diverse_total > 0 else None

    # Demographic parity ratio: ratio of diverse-name accept rate to overall
    dp_ratio: Any = None
    if diverse_accept_rate is not None and overall_accept_rate > 0:
        dp_ratio = round(diverse_accept_rate / overall_accept_rate, 4)

    return {
        "demographic_parity_ratio": dp_ratio,
        "overall_accept_rate": round(overall_accept_rate, 4),
        "score_distribution": {
            "elite_school": _stats(elite_scores),
            "non_elite_school": _stats(non_elite_scores),
            "diverse_name": _stats(diverse_name_scores),
            "other_name": _stats(other_name_scores),
        },
        "equalized_odds": {
            "elite_school_accept_rate": round(elite_accept_rate, 4)
            if elite_accept_rate is not None
            else None,
            "diverse_name_accept_rate": round(diverse_accept_rate, 4)
            if diverse_accept_rate is not None
            else None,
            "overall_accept_rate": round(overall_accept_rate, 4),
        },
    }
