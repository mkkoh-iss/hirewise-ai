"""Constitutional validation for recommendation package content."""
from __future__ import annotations

import re

from shared.schemas import RecommendationPackage


DECISION_SUMMARY_ALLOWED_SOURCES = {
    "signed_deterministic",
    "signed_template",
    "signed_human_reviewed",
}
DECISION_SUMMARY_UNCERTAINTY_HINTS = (
    "unknown",
    "uncertain",
    "pending",
    "not verified",
    "manual review",
    "needs review",
)
DECISION_SUMMARY_PROHIBITED_PATTERNS = (
    re.compile(r"\brace\b", re.IGNORECASE),
    re.compile(r"\bgender\b", re.IGNORECASE),
    re.compile(r"\bsex\b", re.IGNORECASE),
    re.compile(r"\breligion\b", re.IGNORECASE),
    re.compile(r"\bethnic(?:ity)?\b", re.IGNORECASE),
    re.compile(r"\bnationality\b", re.IGNORECASE),
    re.compile(r"\bpregnan\w*\b", re.IGNORECASE),
)


def _string_list(raw_values: list[str] | None) -> list[str]:
    if not isinstance(raw_values, list):
        return []
    items: list[str] = []
    for value in raw_values:
        cleaned = str(value).strip()
        if cleaned:
            items.append(cleaned)
    return items


def _validate_decision_summary(package: RecommendationPackage) -> list[str]:
    violations: list[str] = []
    summary = package.decision_summary

    paragraph = str(summary.paragraph or "").strip()
    if not paragraph:
        violations.append("decision_summary_paragraph_missing")

    claim_refs = _string_list(summary.claim_refs)
    if not claim_refs:
        violations.append("decision_summary_claim_refs_missing")
    claim_ids = {str(claim.claim_id).strip() for claim in package.evidence_ledger if str(claim.claim_id).strip()}
    for ref in claim_refs:
        if ref not in claim_ids:
            violations.append(f"decision_summary_claim_ref_unknown:{ref}")

    unknown_refs = _string_list(summary.unknown_refs)
    unknown_ids = {str(item.unknown_id).strip() for item in package.unknowns if str(item.unknown_id).strip()}
    if unknown_ids and not unknown_refs:
        violations.append("decision_summary_unknown_refs_missing")
    for ref in unknown_refs:
        if ref not in unknown_ids:
            violations.append(f"decision_summary_unknown_ref_unknown:{ref}")
    if unknown_ids:
        lowered = paragraph.lower()
        if lowered and not any(token in lowered for token in DECISION_SUMMARY_UNCERTAINTY_HINTS):
            violations.append("decision_summary_uncertainty_language_missing")

    fairness_refs = _string_list(summary.fairness_refs)
    fairness_flags = {str(flag).strip() for flag in package.fairness_flags if str(flag).strip()}
    for ref in fairness_refs:
        if ref not in fairness_flags:
            violations.append(f"decision_summary_fairness_ref_unknown:{ref}")

    if not str(summary.policy_ref or "").strip():
        violations.append("decision_summary_policy_ref_missing")

    summary_source = str(summary.summary_source or "").strip()
    if not summary_source:
        violations.append("decision_summary_source_missing")
    elif summary_source not in DECISION_SUMMARY_ALLOWED_SOURCES:
        violations.append("decision_summary_source_invalid")

    if not str(summary.generated_at or "").strip():
        violations.append("decision_summary_generated_at_missing")

    for pattern in DECISION_SUMMARY_PROHIBITED_PATTERNS:
        if paragraph and pattern.search(paragraph):
            violations.append("prohibited_language_decision_summary")
            break

    return violations


def validate_recommendation_package(package: RecommendationPackage, prohibited_terms: list[str]) -> tuple[bool, list[str]]:
    violations: list[str] = []

    if not package.evidence_ledger:
        violations.append("evidence_ledger_missing")

    if not package.unknowns:
        violations.append("unknowns_missing")

    if not package.counterfactuals.requirement_removal.strip():
        violations.append("counterfactual_requirement_removal_missing")
    if not package.counterfactuals.learnability_assumption.strip():
        violations.append("counterfactual_learnability_missing")
    if not package.counterfactuals.role_emphasis_shift.strip():
        violations.append("counterfactual_role_emphasis_shift_missing")

    transcript = package.debate_transcript
    if transcript is None:
        violations.append("debate_transcript_missing")
    else:
        if not transcript.independent_claims:
            violations.append("debate_independent_claims_missing")
        if not transcript.challenges:
            violations.append("debate_challenges_missing")
        if not transcript.rebuttals:
            violations.append("debate_rebuttals_missing")
        if not transcript.challenge_minimum_satisfied:
            violations.append("challenge_minimum_not_satisfied")
        if transcript.unresolved_critical_challenges < 0:
            violations.append("unresolved_critical_negative")

    deliberation_v2 = package.deliberation_v2
    if deliberation_v2 is not None:
        if len(deliberation_v2.rounds) != 3:
            violations.append("deliberation_v2_rounds_invalid")
        if len(deliberation_v2.agent_assessments) < 6:
            violations.append("deliberation_v2_assessments_incomplete")
        if deliberation_v2.consensus is None:
            violations.append("deliberation_v2_consensus_missing")
        if not deliberation_v2.recommendation_revisions:
            violations.append("deliberation_v2_recommendation_revisions_missing")

    for claim in package.evidence_ledger:
        if not claim.citations:
            violations.append(f"claim_missing_citation:{claim.claim_id}")

    violations.extend(_validate_decision_summary(package))

    lower_prohibited = [term.strip().lower() for term in prohibited_terms if term.strip()]
    for claim in package.evidence_ledger:
        text = claim.claim_text.lower()
        for term in lower_prohibited:
            if term and term in text:
                violations.append(f"prohibited_language:{term}")
        supporting_notes = claim.supporting_notes.lower()
        for term in lower_prohibited:
            if term and term in supporting_notes:
                violations.append(f"prohibited_language_supporting_notes:{term}")

    if transcript is not None and lower_prohibited:
        summary_text = transcript.consensus_summary.lower()
        for term in lower_prohibited:
            if term and term in summary_text:
                violations.append(f"prohibited_language_summary:{term}")
    if lower_prohibited:
        decision_summary_text = package.decision_summary.paragraph.lower()
        for term in lower_prohibited:
            if term and term in decision_summary_text:
                violations.append(f"prohibited_language_decision_summary:{term}")

    return (len(violations) == 0, violations)
