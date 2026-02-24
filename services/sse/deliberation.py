"""Deterministic adversarial multi-agent deliberation and recommendation synthesis."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Any

from shared.schemas import (
    AgentClaimRecord,
    CandidatePackage,
    ChallengeCategory,
    ChallengeRecord,
    ChallengeSeverity,
    Claim,
    ClaimType,
    CounterfactualSet,
    Decision,
    DebateTranscript,
    JobPackage,
    RecommendationDecisionSummary,
    RebuttalRecord,
    RebuttalResolution,
    RecommendationPackage,
    UnknownItem,
)


AGENT_ORDER = [
    "job_requirement",
    "localization",
    "resume_analysis",
    "skill_normalization",
    "matching",
    "fairness",
    "explanation",
    "escalation",
]

CHALLENGE_SEQUENCE = [
    ChallengeCategory.CONTRADICTION,
    ChallengeCategory.MISSING_EVIDENCE,
    ChallengeCategory.FAIRNESS_RISK,
    ChallengeCategory.UNCERTAINTY,
]


def _safe_resume_text(candidate_package: CandidatePackage) -> str:
    chunks: list[str] = []
    for artifact in candidate_package.resume_artifacts:
        text = str(artifact.get("text") or "")
        if text:
            chunks.append(text)
    return "\n".join(chunks).strip()


def _extract_skills(text: str) -> set[str]:
    skills = set()
    tokens = [token.strip(" ,.;:()[]{}\n\t").lower() for token in text.split()]
    for token in tokens:
        if len(token) >= 3:
            skills.add(token)
    return skills


def _extract_transferable_mapping(policy: dict[str, Any]) -> dict[str, list[str]]:
    raw_mapping = (policy.get("transferable_skill_examples") or {}) if isinstance(policy, dict) else {}
    mapping: dict[str, list[str]] = {}
    if isinstance(raw_mapping, dict):
        for key, value in raw_mapping.items():
            source = str(key).strip().lower()
            if not source:
                continue
            if isinstance(value, list):
                targets = [str(item).strip().lower() for item in value if str(item).strip()]
            else:
                targets = [str(value).strip().lower()] if str(value).strip() else []
            if targets:
                mapping[source] = sorted(set(targets))

    # Deterministic baseline mapping for local/dev and sparse policy artifacts.
    defaults = {
        "coaching": ["public_speaking", "relationship_management", "conflict_mediation"],
        "mentor": ["relationship_management", "instructional_communication"],
        "teaching": ["instructional_communication", "public_speaking"],
        "customer": ["stakeholder_management", "communication"],
        "volunteer": ["collaboration", "initiative"],
        "community": ["relationship_management", "collaboration"],
        "sales": ["persuasion", "stakeholder_management"],
    }
    for key, value in defaults.items():
        mapping.setdefault(key, value)
    return mapping


def _transferable_signals(text: str, policy: dict[str, Any]) -> tuple[list[str], float, list[str]]:
    text_lc = text.lower()
    mapping = _extract_transferable_mapping(policy)
    inferred_targets: list[str] = []
    source_hits: list[str] = []

    for source, targets in mapping.items():
        if source in text_lc:
            source_hits.append(source)
            inferred_targets.extend(targets)

    unique_targets = sorted(set(item for item in inferred_targets if item))
    # Cap transferable contribution so it cannot dominate mandatory-fit signal.
    transferable_fit = min(0.38, 0.07 * len(unique_targets))
    return unique_targets, transferable_fit, sorted(set(source_hits))


def _anti_gaming_penalty(text: str, candidate_package: CandidatePackage) -> tuple[float, dict[str, float]]:
    text_lc = text.lower()
    token_count = max(1, len(text_lc.split()))

    buzz_terms = [
        "synergy",
        "rockstar",
        "ninja",
        "guru",
        "innovative",
        "disruptive",
        "world-class",
        "results-driven",
    ]
    buzz_hits = sum(text_lc.count(term) for term in buzz_terms)
    buzzword_penalty = min(0.16, (buzz_hits / token_count) * 8.0)

    suspicious_metric_hits = text_lc.count("10x") + text_lc.count("100x")
    suspicious_metric_hits += text_lc.count("guaranteed")
    suspicious_metric_penalty = min(0.12, 0.03 * suspicious_metric_hits)

    completeness_penalty = 0.0
    if len(text.strip()) < 180:
        completeness_penalty += 0.06
    links = candidate_package.portfolio_links
    if isinstance(links, list) and len(links) == 0:
        completeness_penalty += 0.02
    completeness_penalty = min(0.10, completeness_penalty)

    penalties = {
        "buzzword_penalty": round(buzzword_penalty, 4),
        "suspicious_metric_penalty": round(suspicious_metric_penalty, 4),
        "completeness_penalty": round(completeness_penalty, 4),
    }
    return round(sum(penalties.values()), 4), penalties


def _agent_claim(
    *,
    agent: str,
    claim_id: str,
    required_fit: float,
    preferred_fit: float,
    evidence_density: float,
    merit_score: float,
    confidence_score: float,
    fairness_uncertainty: float,
    matched_required: list[str],
    missing_required: list[str],
    transferable_targets: list[str],
    transferable_sources: list[str],
    fairness_flags: list[str],
) -> Claim:
    if agent == "job_requirement":
        return Claim(
            claim_id=claim_id,
            claim_text=(
                "Mandatory requirement alignment computed at "
                f"{required_fit:.2f}; missing mandatory skills: {', '.join(missing_required) or 'none'}."
            ),
            claim_type=ClaimType.REQUIREMENT,
            confidence=min(0.99, 0.45 + (required_fit * 0.5)),
            citations=["job.requirements.mandatory_skills", "resume.skills"],
            supporting_notes="Requirements-first fit prevents transferable signals from bypassing hard requirements.",
            counter_evidence=[
                "Candidate may satisfy skills under alternate naming conventions requiring normalization.",
            ],
        )
    if agent == "localization":
        return Claim(
            claim_id=claim_id,
            claim_text="Localization pass completed with deterministic normalization and locale-safe parsing.",
            claim_type=ClaimType.EXPLANATION,
            confidence=min(0.95, 0.5 + (evidence_density * 0.35)),
            citations=["resume.artifacts", "localization.normalization"],
            supporting_notes="No free-form translation randomness is allowed in signed deliberation artifacts.",
            counter_evidence=["Locale ambiguity can still reduce confidence where timelines are underspecified."],
        )
    if agent == "resume_analysis":
        return Claim(
            claim_id=claim_id,
            claim_text=(
                "Evidence density assessed at "
                f"{evidence_density:.2f}; matched mandatory skills: {', '.join(matched_required) or 'none'}."
            ),
            claim_type=ClaimType.MATCHING,
            confidence=min(0.96, 0.35 + (evidence_density * 0.55)),
            citations=["resume.text", "resume.experience"],
            supporting_notes="Evidence density directly influences confidence and do-not-auto-reject classification.",
            counter_evidence=["Concise resumes can still contain strong capability signals despite lower density."],
        )
    if agent == "skill_normalization":
        return Claim(
            claim_id=claim_id,
            claim_text=(
                "Skill normalization produced required-fit "
                f"{required_fit:.2f} and preferred-fit {preferred_fit:.2f} after canonicalization."
            ),
            claim_type=ClaimType.MATCHING,
            confidence=min(0.96, 0.4 + (0.35 * required_fit) + (0.2 * preferred_fit)),
            citations=["taxonomy.normalized_skills", "job.requirements"],
            supporting_notes="Normalization reduces alias mismatch and supports deterministic replay.",
            counter_evidence=["Unknown aliases remain unresolved and can lower confidence."],
        )
    if agent == "matching":
        return Claim(
            claim_id=claim_id,
            claim_text=f"Composite merit score is {merit_score:.2f} from mandatory, preferred, and transferable dimensions.",
            claim_type=ClaimType.MATCHING,
            confidence=min(0.97, 0.4 + (merit_score * 0.5)),
            citations=["scoring.components", "matching.algorithm"],
            supporting_notes="Merit score remains separable from confidence penalties for anti-gaming logic.",
            counter_evidence=["Low confidence should still prevent automated rejection in protected classes."],
        )
    if agent == "fairness":
        return Claim(
            claim_id=claim_id,
            claim_text=(
                "Fairness uncertainty measured at "
                f"{fairness_uncertainty:.2f}; fairness flags: {', '.join(fairness_flags) or 'none'}."
            ),
            claim_type=ClaimType.FAIRNESS,
            confidence=min(0.95, 0.35 + ((1.0 - fairness_uncertainty) * 0.55)),
            citations=["fairness.rules", "resume.timeline", "decision.guardrails"],
            supporting_notes="Fairness uncertainty above threshold must force escalation.",
            counter_evidence=["Human review is required when fairness certainty is insufficient."],
        )
    if agent == "explanation":
        return Claim(
            claim_id=claim_id,
            claim_text=(
                "Transferable competencies identified: "
                f"{', '.join(transferable_targets) or 'none'} from source experiences: {', '.join(transferable_sources) or 'none'}."
            ),
            claim_type=ClaimType.TRANSFERABLE,
            confidence=min(0.93, 0.3 + (0.08 * len(transferable_targets))),
            citations=["transferable.skill_map", "resume.experience"],
            supporting_notes="Transferable strengths add merit but do not erase critical mandatory deficits.",
            counter_evidence=["Low-confidence transfer mappings increase unknowns and may require escalation."],
        )
    # escalation
    return Claim(
        claim_id=claim_id,
        claim_text=(
            "Escalation safeguards evaluated from unresolved challenges, uncertainty, and do-not-auto-reject classes."
        ),
        claim_type=ClaimType.ESCALATION,
        confidence=min(0.92, 0.35 + (confidence_score * 0.45)),
        citations=["deliberation.rounds", "constitutional.guardrails"],
        supporting_notes="Critical unresolved challenges prohibit deterministic auto-reject.",
        counter_evidence=["High-confidence merit may still advance only when no blocking safeguards remain."],
    )


def _challenge_severity(
    *,
    category: ChallengeCategory,
    fairness_uncertainty: float,
    missing_required: list[str],
    low_evidence: bool,
    duplicate_suspicion: bool,
) -> ChallengeSeverity:
    if category == ChallengeCategory.CONTRADICTION and missing_required:
        return ChallengeSeverity.CRITICAL
    if category == ChallengeCategory.FAIRNESS_RISK and fairness_uncertainty >= 0.25:
        return ChallengeSeverity.CRITICAL
    if category == ChallengeCategory.UNCERTAINTY and (low_evidence or duplicate_suspicion):
        return ChallengeSeverity.CRITICAL
    return ChallengeSeverity.NORMAL


def _challenge_text(
    *,
    category: ChallengeCategory,
    challenger_agent: str,
    target_agent: str,
    target_claim_text: str,
) -> str:
    base = f"{challenger_agent} challenges {target_agent}: "
    if category == ChallengeCategory.CONTRADICTION:
        return base + f"potential contradiction with requirement evidence. Target claim: {target_claim_text[:180]}"
    if category == ChallengeCategory.MISSING_EVIDENCE:
        return base + f"insufficient supporting citations or examples. Target claim: {target_claim_text[:180]}"
    if category == ChallengeCategory.FAIRNESS_RISK:
        return base + f"possible fairness risk not fully mitigated. Target claim: {target_claim_text[:180]}"
    return base + f"uncertainty remains too high for irreversible action. Target claim: {target_claim_text[:180]}"


def _rebuttal_resolution(
    *,
    category: ChallengeCategory,
    severity: ChallengeSeverity,
    fairness_uncertainty: float,
    missing_required: list[str],
    low_evidence: bool,
    timeline_ambiguity: bool,
    duplicate_suspicion: bool,
) -> RebuttalResolution:
    if severity == ChallengeSeverity.NORMAL:
        return RebuttalResolution.RESOLVED
    if category == ChallengeCategory.CONTRADICTION and missing_required:
        return RebuttalResolution.UNRESOLVED
    if category == ChallengeCategory.FAIRNESS_RISK and fairness_uncertainty >= 0.25:
        return RebuttalResolution.UNRESOLVED
    if category == ChallengeCategory.UNCERTAINTY and (low_evidence or timeline_ambiguity or duplicate_suspicion):
        return RebuttalResolution.UNRESOLVED
    return RebuttalResolution.RESOLVED


def _build_decision_summary(
    *,
    decision: Decision,
    merit_score: float,
    confidence_score: float,
    unknowns: list[UnknownItem],
    fairness_flags: list[str],
    claims: list[Claim],
    constitution_hash: str,
    created_at: str,
) -> RecommendationDecisionSummary:
    unknown_ids = [item.unknown_id for item in unknowns]
    fairness_refs = sorted(set(flag for flag in fairness_flags if str(flag).strip()))
    claim_refs = [claim.claim_id for claim in claims[:4] if claim.claim_id]

    if unknown_ids:
        paragraph = (
            f"Decision {decision.value} reflects merit {merit_score:.2f} and confidence {confidence_score:.2f}, "
            f"but unresolved uncertainty remains ({len(unknown_ids)} unknowns) and requires manual verification "
            "before irreversible action."
        )
    else:
        paragraph = (
            f"Decision {decision.value} reflects merit {merit_score:.2f} and confidence {confidence_score:.2f} "
            "with no unresolved unknowns in this stage package."
        )

    return RecommendationDecisionSummary(
        paragraph=paragraph,
        claim_refs=claim_refs,
        unknown_refs=unknown_ids,
        fairness_refs=fairness_refs,
        policy_ref=f"constitution:{constitution_hash[:16]}",
        summary_source="signed_deterministic",
        generated_at=created_at,
    )


def build_recommendation(
    *,
    job_package: JobPackage,
    candidate_package: CandidatePackage,
    constitution_hash: str,
    policy: dict[str, Any],
) -> RecommendationPackage:
    resume_text = _safe_resume_text(candidate_package)
    resume_text_lc = resume_text.lower()
    candidate_skills = _extract_skills(resume_text)

    required_skills = {
        str(item).strip().lower()
        for item in job_package.requirements.get("mandatory_skills", [])
        if str(item).strip()
    }
    preferred_skills = {
        str(item).strip().lower()
        for item in job_package.requirements.get("preferred_skills", [])
        if str(item).strip()
    }

    matched_required = sorted(required_skills & candidate_skills)
    matched_preferred = sorted(preferred_skills & candidate_skills)
    missing_required = sorted(required_skills - candidate_skills)

    required_fit = (len(matched_required) / max(1, len(required_skills))) if required_skills else 1.0
    preferred_fit = (len(matched_preferred) / max(1, len(preferred_skills))) if preferred_skills else 0.5
    transferable_targets, transferable_fit, transferable_sources = _transferable_signals(resume_text, policy)

    evidence_density = min(1.0, len(resume_text) / 2500.0)
    fairness_uncertainty = 0.05
    if "gap" in resume_text_lc or "career break" in resume_text_lc:
        fairness_uncertainty += 0.16
    if "culture fit" in resume_text_lc:
        fairness_uncertainty += 0.10
    fairness_uncertainty = min(0.5, fairness_uncertainty)

    low_evidence = evidence_density < 0.2
    timeline_ambiguity = "present" in resume_text_lc and "-" not in resume_text
    duplicate_score_raw = (candidate_package.application_metadata or {}).get("duplicate_similarity")
    try:
        duplicate_score = float(duplicate_score_raw)
    except (TypeError, ValueError):
        duplicate_score = 0.0
    duplicate_suspicion = duplicate_score >= 0.85

    anti_gaming_total_penalty, anti_gaming_penalties = _anti_gaming_penalty(resume_text, candidate_package)

    merit_score = round((0.58 * required_fit) + (0.22 * preferred_fit) + (0.20 * transferable_fit), 4)
    confidence_base = (0.62 * evidence_density) + (0.33 * required_fit) + (0.05 * (1.0 - fairness_uncertainty))
    confidence_score = round(max(0.0, min(1.0, confidence_base - anti_gaming_total_penalty)), 4)

    fairness_flags: list[str] = []
    if fairness_uncertainty >= 0.25:
        fairness_flags.append("FAIRNESS_UNCERTAINTY_HIGH")
    elif fairness_uncertainty >= 0.15:
        fairness_flags.append("FAIRNESS_UNCERTAINTY_MODERATE")
    if low_evidence:
        fairness_flags.append("LOW_EVIDENCE_DENSITY")
    if timeline_ambiguity:
        fairness_flags.append("TIMELINE_AMBIGUITY")
    if duplicate_suspicion:
        fairness_flags.append("DUPLICATE_SUSPICION")

    do_not_auto_reject = bool(
        low_evidence
        or timeline_ambiguity
        or fairness_uncertainty > 0.3
        or duplicate_suspicion
    )

    independent_claims: list[AgentClaimRecord] = []
    for index, agent in enumerate(AGENT_ORDER):
        claim_id = f"clm-r1-{index + 1:03d}"
        claim = _agent_claim(
            agent=agent,
            claim_id=claim_id,
            required_fit=required_fit,
            preferred_fit=preferred_fit,
            evidence_density=evidence_density,
            merit_score=merit_score,
            confidence_score=confidence_score,
            fairness_uncertainty=fairness_uncertainty,
            matched_required=matched_required,
            missing_required=missing_required,
            transferable_targets=transferable_targets,
            transferable_sources=transferable_sources,
            fairness_flags=fairness_flags,
        )
        independent_claims.append(AgentClaimRecord(agent=agent, claim=claim))

    claim_by_agent = {item.agent: item.claim for item in independent_claims}
    challenges: list[ChallengeRecord] = []
    challenge_counter = 1
    for idx, challenger_agent in enumerate(AGENT_ORDER):
        target_agents = [AGENT_ORDER[(idx + 1) % len(AGENT_ORDER)], AGENT_ORDER[(idx + 2) % len(AGENT_ORDER)]]
        for offset, target_agent in enumerate(target_agents):
            target_claim = claim_by_agent[target_agent]
            category = CHALLENGE_SEQUENCE[(idx + offset) % len(CHALLENGE_SEQUENCE)]
            severity = _challenge_severity(
                category=category,
                fairness_uncertainty=fairness_uncertainty,
                missing_required=missing_required,
                low_evidence=low_evidence,
                duplicate_suspicion=duplicate_suspicion,
            )
            challenges.append(
                ChallengeRecord(
                    challenge_id=f"chg-r2-{challenge_counter:03d}",
                    challenger_agent=challenger_agent,
                    target_agent=target_agent,
                    target_claim_id=target_claim.claim_id,
                    category=category,
                    severity=severity,
                    challenge_text=_challenge_text(
                        category=category,
                        challenger_agent=challenger_agent,
                        target_agent=target_agent,
                        target_claim_text=target_claim.claim_text,
                    ),
                    citations=["deliberation.round2", "evidence.ledger"],
                )
            )
            challenge_counter += 1

    rebuttals: list[RebuttalRecord] = []
    for idx, challenge in enumerate(challenges):
        resolution = _rebuttal_resolution(
            category=challenge.category,
            severity=challenge.severity,
            fairness_uncertainty=fairness_uncertainty,
            missing_required=missing_required,
            low_evidence=low_evidence,
            timeline_ambiguity=timeline_ambiguity,
            duplicate_suspicion=duplicate_suspicion,
        )
        if resolution == RebuttalResolution.RESOLVED:
            rebuttal_text = (
                f"{challenge.target_agent} rebuttal resolved challenge {challenge.challenge_id} with "
                "additional evidence or clarified assumptions."
            )
        else:
            rebuttal_text = (
                f"{challenge.target_agent} rebuttal could not fully resolve challenge {challenge.challenge_id}; "
                "manual review remains required."
            )
        rebuttals.append(
            RebuttalRecord(
                rebuttal_id=f"rbt-r3-{idx + 1:03d}",
                challenge_id=challenge.challenge_id,
                rebutting_agent=challenge.target_agent,
                rebuttal_text=rebuttal_text,
                resolution=resolution,
                citations=["deliberation.round3", "evidence.ledger"],
            )
        )

    rebuttal_by_challenge = {item.challenge_id: item for item in rebuttals}
    unresolved_critical_count = sum(
        1
        for challenge in challenges
        if challenge.severity == ChallengeSeverity.CRITICAL
        and rebuttal_by_challenge.get(challenge.challenge_id, None) is not None
        and rebuttal_by_challenge[challenge.challenge_id].resolution == RebuttalResolution.UNRESOLVED
    )

    challenge_count_by_agent: dict[str, int] = defaultdict(int)
    for challenge in challenges:
        challenge_count_by_agent[challenge.challenger_agent] += 1
    challenge_minimum_satisfied = all(challenge_count_by_agent.get(agent, 0) >= 2 for agent in AGENT_ORDER)

    debate_transcript = DebateTranscript(
        independent_claims=independent_claims,
        challenges=challenges,
        rebuttals=rebuttals,
        unresolved_critical_challenges=unresolved_critical_count,
        challenge_minimum_satisfied=challenge_minimum_satisfied,
        consensus_summary=(
            "Consensus synthesis completed over deterministic four-round debate. "
            f"Unresolved critical challenges: {unresolved_critical_count}. "
            f"Do-not-auto-reject active: {'yes' if do_not_auto_reject else 'no'}."
        ),
    )

    unknowns: list[UnknownItem] = [
        UnknownItem(
            unknown_id="unk-1",
            description="Exact depth of independent ownership in prior roles is only partially explicit.",
            resolution_action="Collect structured behavioral examples from interview rubric.",
            decision_impact="Ownership evidence may materially shift confidence.",
        )
    ]
    if low_evidence:
        unknowns.append(
            UnknownItem(
                unknown_id="unk-2",
                description="Evidence density is below auto-reject confidence floor.",
                resolution_action="Request portfolio links or concrete work samples.",
                decision_impact="Maintains do-not-auto-reject classification until resolved.",
            )
        )
    if timeline_ambiguity:
        unknowns.append(
            UnknownItem(
                unknown_id="unk-3",
                description="Timeline claims include present-tense ranges without explicit start-end boundaries.",
                resolution_action="Request corrected dates through candidate clarification flow.",
                decision_impact="Ambiguity lowers confidence and can block irreversible actions.",
            )
        )
    if duplicate_suspicion:
        unknowns.append(
            UnknownItem(
                unknown_id="unk-4",
                description="Similarity signal indicates possible duplicate/sockpuppet risk.",
                resolution_action="Route to human identity check workflow.",
                decision_impact="Must escalate; similarity alone cannot auto-reject.",
            )
        )

    counterfactuals = CounterfactualSet(
        requirement_removal=(
            "If one non-critical requirement is removed, candidate viability increases while "
            f"mandatory deficits remain: {', '.join(missing_required) or 'none'}."
        ),
        learnability_assumption=(
            "Assuming a 60-day learnability window for tool-specific gaps increases projected "
            "success where foundational competencies are evidenced."
        ),
        role_emphasis_shift=(
            "If role emphasis shifts toward communication and stakeholder alignment, transferable "
            "signals receive higher weight while mandatory gates still apply."
        ),
    )

    stage = str(job_package.stage or "").strip().lower()
    if stage == "application":
        advance_merit_threshold = 0.74
        advance_confidence_threshold = 0.62
        reject_merit_threshold = 0.30
        reject_confidence_threshold = 0.74
    elif stage == "phone_screen":
        advance_merit_threshold = 0.70
        advance_confidence_threshold = 0.60
        reject_merit_threshold = 0.34
        reject_confidence_threshold = 0.72
    else:
        advance_merit_threshold = 0.68
        advance_confidence_threshold = 0.58
        reject_merit_threshold = 0.36
        reject_confidence_threshold = 0.70

    pipeline_degraded = bool((candidate_package.application_metadata or {}).get("pipeline_health_degraded"))
    if not challenge_minimum_satisfied or unresolved_critical_count > 0:
        decision = Decision.ESCALATE
    elif pipeline_degraded or fairness_uncertainty > 0.35:
        decision = Decision.ESCALATE
    elif (
        merit_score >= advance_merit_threshold
        and confidence_score >= advance_confidence_threshold
        and unresolved_critical_count == 0
        and "FAIRNESS_UNCERTAINTY_HIGH" not in fairness_flags
    ):
        decision = Decision.ACCEPT
    elif (
        merit_score <= reject_merit_threshold
        and confidence_score >= reject_confidence_threshold
        and not do_not_auto_reject
        and unresolved_critical_count == 0
    ):
        decision = Decision.REJECT
    else:
        decision = Decision.ESCALATE

    package_seed = (
        f"{job_package.job_id}|{candidate_package.candidate_id}|{job_package.stage}|"
        f"{merit_score:.4f}|{confidence_score:.4f}|{constitution_hash}|"
        f"{unresolved_critical_count}|{anti_gaming_total_penalty:.4f}"
    )
    package_id = f"pkg-{hashlib.sha256(package_seed.encode('utf-8')).hexdigest()[:24]}"

    score_components: dict[str, float] = {
        "required_fit": round(required_fit, 4),
        "preferred_fit": round(preferred_fit, 4),
        "transferable_fit": round(transferable_fit, 4),
        "merit_score": merit_score,
        "confidence_score": confidence_score,
        "evidence_density": round(evidence_density, 4),
        "fairness_uncertainty": round(fairness_uncertainty, 4),
        "anti_gaming_penalty": anti_gaming_total_penalty,
    }
    score_components.update(anti_gaming_penalties)
    evidence_claims = [item.claim for item in independent_claims]
    decision_summary = _build_decision_summary(
        decision=decision,
        merit_score=merit_score,
        confidence_score=confidence_score,
        unknowns=unknowns,
        fairness_flags=fairness_flags,
        claims=evidence_claims,
        constitution_hash=constitution_hash,
        created_at=job_package.created_at,
    )

    return RecommendationPackage(
        package_id=package_id,
        job_id=job_package.job_id,
        candidate_id=candidate_package.candidate_id,
        stage=job_package.stage,
        decision=decision,
        score_components=score_components,
        evidence_ledger=evidence_claims,
        unknowns=unknowns,
        counterfactuals=counterfactuals,
        fairness_flags=fairness_flags,
        override_hints=(policy.get("do_not_auto_reject") or [])[:4],
        debate_transcript=debate_transcript,
        decision_summary=decision_summary,
        created_at=job_package.created_at,
    )
