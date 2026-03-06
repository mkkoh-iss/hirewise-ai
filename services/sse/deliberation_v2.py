"""GPT-backed deliberation v2 with fixed three-round structure."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    get_openai_client_with_timeout,
    get_openai_settings,
    safe_json_loads,
)

logger = logging.getLogger(__name__)

_RETRY_MAX_ATTEMPTS = int(os.getenv("DELIBERATION_V2_RETRY_MAX_ATTEMPTS", "2"))
_RETRY_BASE_DELAY = float(os.getenv("DELIBERATION_V2_RETRY_BASE_DELAY", "1.0"))
_DELIBERATION_TIMEOUT_SECS = float(os.getenv("DELIBERATION_V2_TIMEOUT_SECS", "120"))


def _is_transient_error(exc: BaseException) -> bool:
    """Return True for errors that are worth retrying (includes parse failures)."""
    if isinstance(exc, (ValueError, TypeError)):
        return True
    if isinstance(exc, OpenAIError):
        msg = str(exc).lower()
        return any(kw in msg for kw in ("rate", "timeout", "overloaded", "connection", "502", "503", "529", "truncated"))
    return False
from shared.schemas import (
    AgentAssessmentV2,
    CandidatePackage,
    ChallengeRecordV2,
    Claim,
    ClaimType,
    ConsensusRecordV2,
    CounterfactualSet,
    Decision,
    DeliberationRoundMeta,
    DeliberationTraceV2,
    DisagreementRecordV2,
    JobPackage,
    RecommendationDecisionSummary,
    UnknownItem,
    RebuttalRecordV2,
    RecommendationPackage,
    RecommendationRevisionRecordV2,
)
from services.sse.agent_prompts import (
    CHALLENGE_PAIRS,
    get_assessment_prompt,
    get_challenge_prompt,
    get_consensus_prompt,
    get_rebuttal_prompt,
    get_score_revision_prompt,
)

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]

_MAX_INPUT_CHARS = int(os.getenv("DELIBERATION_V2_MAX_INPUT_CHARS", "10000"))
_MAX_OUTPUT_TOKENS = int(os.getenv("DELIBERATION_V2_MAX_OUTPUT_TOKENS", "6000"))
_MAX_ASSESSMENT_TOKENS = int(os.getenv("DELIBERATION_V2_ASSESSMENT_MAX_TOKENS", "2400"))
_MAX_PARALLEL_CALLS = int(os.getenv("DELIBERATION_V2_MAX_PARALLEL_CALLS", "8"))
_CHALLENGE_MODE = os.getenv("DELIBERATION_V2_CHALLENGE_MODE", "cross_domain").strip().lower()
_TIME_BUDGET_SECS = float(os.getenv("DELIBERATION_V2_TIME_BUDGET_SECS", "0"))
_AGENT_ORDER = (
    ("job_requirement", "Requirements Analyst"),
    ("resume_analysis", "Resume Analyst"),
    ("matching", "Matching Specialist"),
    ("fairness", "Fairness Reviewer"),
    ("explanation", "Explanation Writer"),
    ("escalation", "Escalation Arbiter"),
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resume_text(candidate_package: CandidatePackage) -> str:
    chunks: list[str] = []
    for artifact in candidate_package.resume_artifacts:
        value = str(artifact.get("text") or "").strip()
        if value:
            chunks.append(value)
    return "\n".join(chunks)[:_MAX_INPUT_CHARS]


async def _emit(event_callback: EventCallback | None, event: dict[str, Any]) -> None:
    if event_callback is None:
        return
    await event_callback(event)


def _fallback_assessment(
    *,
    agent: str,
    role: str,
    assessment_id: str,
    base: RecommendationPackage,
) -> AgentAssessmentV2:
    merit = float(base.score_components.get("merit_score", 0.0) or 0.0)
    confidence = float(base.score_components.get("confidence_score", 0.0) or 0.0)
    required_fit = float(base.score_components.get("required_fit", 0.0) or 0.0)
    transferable_fit = float(base.score_components.get("transferable_fit", 0.0) or 0.0)
    fairness_uncertainty = float(base.score_components.get("fairness_uncertainty", 0.0) or 0.0)
    fairness_flags = [str(flag).strip() for flag in base.fairness_flags if str(flag).strip()]
    unknown_descriptions = [str(item.description).strip() for item in base.unknowns[:3]]

    strengths = [
        f"Merit score currently {merit:.2f}.",
        f"Required-fit component at {required_fit:.2f}.",
    ]
    weaknesses = [f"Transferable-fit component at {transferable_fit:.2f} may be under-evidenced."]
    risks = [f"Fairness uncertainty at {fairness_uncertainty:.2f}."] + fairness_flags[:2]
    tradeoffs = ["Higher strictness reduces false positives but can miss unconventional candidates."]
    ambiguities = unknown_descriptions or ["Insufficient explicit ambiguity entries from candidate artifacts."]
    rationale = (
        f"{role} assessment synthesized from signed package components. "
        f"Current decision is {base.decision.value} with confidence {confidence:.2f}."
    )

    return AgentAssessmentV2(
        assessment_id=assessment_id,
        agent=agent,
        role=role,
        strengths=strengths,
        weaknesses=weaknesses,
        risks=risks,
        tradeoffs=tradeoffs,
        ambiguities=ambiguities,
        evidence_refs=[claim.claim_id for claim in base.evidence_ledger[:6]],
        recommendation=base.decision.value,
        remarks_summary=rationale,
        rationale=rationale,
        unresolved_concerns=unknown_descriptions[:4] or ["Fallback assessment — GPT unavailable for deep analysis."],
    )


async def _gpt_assessment(
    *,
    agent: str,
    role: str,
    assessment_id: str,
    job_package: JobPackage,
    candidate_package: CandidatePackage,
    baseline: RecommendationPackage,
) -> AgentAssessmentV2:
    client = get_openai_client_with_timeout(_DELIBERATION_TIMEOUT_SECS)
    if client is None:
        logger.warning(
            "Assessment %s: OpenAI client unavailable (OPENAI_API_KEY not set); returning fallback",
            assessment_id,
        )
        return _fallback_assessment(agent=agent, role=role, assessment_id=assessment_id, base=baseline)

    settings = get_openai_settings()
    reasoning_effort = str(settings.get("reasoning_effort") or "xhigh")
    user_payload = {
        "agent": agent,
        "role": role,
        "job": {
            "job_id": job_package.job_id,
            "job_family": job_package.job_family,
            "stage": job_package.stage,
            "requirements": job_package.requirements,
        },
        "candidate": {
            "candidate_id": candidate_package.candidate_id,
            "resume_excerpt": _resume_text(candidate_package),
            "portfolio_links": candidate_package.portfolio_links,
            "application_metadata": candidate_package.application_metadata,
        },
        "baseline": {
            "decision": baseline.decision.value,
            "score_components": baseline.score_components,
            "fairness_flags": baseline.fairness_flags,
            "unknowns": [item.model_dump(mode="json") for item in baseline.unknowns[:4]],
            "claims": [claim.model_dump(mode="json") for claim in baseline.evidence_ledger[:8]],
        },
    }
    input_chars = len(json.dumps(user_payload, ensure_ascii=True, separators=(",", ":")))
    logger.info(
        "Assessment %s [%s/%s]: starting GPT call (model=%s, reasoning=%s, "
        "timeout=%.0fs, max_tokens=%d, input_chars=%d)",
        assessment_id, agent, role,
        settings.get("model"), reasoning_effort,
        _DELIBERATION_TIMEOUT_SECS, _MAX_ASSESSMENT_TOKENS, input_chars,
    )
    schema = {
        "type": "object",
        "properties": {
            "strengths": {"type": "array", "items": {"type": "string"}},
            "weaknesses": {"type": "array", "items": {"type": "string"}},
            "risks": {"type": "array", "items": {"type": "string"}},
            "tradeoffs": {"type": "array", "items": {"type": "string"}},
            "ambiguities": {"type": "array", "items": {"type": "string"}},
            "evidence_refs": {"type": "array", "items": {"type": "string"}},
            "unresolved_concerns": {"type": "array", "items": {"type": "string"}},
            "recommendation": {"type": "string", "enum": ["ACCEPT", "REJECT", "ESCALATE"]},
            "remarks_summary": {"type": "string"},
            "rationale": {"type": "string"},
        },
        "required": [
            "strengths",
            "weaknesses",
            "risks",
            "tradeoffs",
            "ambiguities",
            "evidence_refs",
            "unresolved_concerns",
            "recommendation",
            "remarks_summary",
            "rationale",
        ],
        "additionalProperties": False,
    }
    system_prompt = get_assessment_prompt(agent, role)
    raw_text = ""
    t0 = time.monotonic()
    try:
        response = await create_model_response(
            client=client,
            model=str(settings.get("model") or "gpt-5.4-2026-03-05"),
            system_prompt=system_prompt,
            user_text=json.dumps(user_payload, ensure_ascii=True, separators=(",", ":"))[:_MAX_INPUT_CHARS],
            temperature=0.2,
            max_output_tokens=_MAX_ASSESSMENT_TOKENS,
            reasoning_effort=reasoning_effort,
            schema_name=f"deliberation_assessment_{agent}",
            schema=schema,
        )
        elapsed = time.monotonic() - t0
        raw_text = extract_response_text(response) or ""
        parsed = safe_json_loads(raw_text)
        if not parsed:
            logger.error(
                "Assessment %s [%s]: GPT returned unparseable response after %.1fs "
                "(raw_length=%d, status=%s, first_200=%r)",
                assessment_id, agent, elapsed, len(raw_text),
                getattr(response, "status", "unknown"), raw_text[:200],
            )
            return _fallback_assessment(agent=agent, role=role, assessment_id=assessment_id, base=baseline)
        logger.info("Assessment %s [%s]: GPT completed in %.1fs (recommendation=%s)", assessment_id, agent, elapsed, parsed.get("recommendation", "ESCALATE"))
        return AgentAssessmentV2(
            assessment_id=assessment_id,
            agent=agent,
            role=role,
            strengths=[str(item) for item in parsed.get("strengths", [])][:16],
            weaknesses=[str(item) for item in parsed.get("weaknesses", [])][:16],
            risks=[str(item) for item in parsed.get("risks", [])][:16],
            tradeoffs=[str(item) for item in parsed.get("tradeoffs", [])][:12],
            ambiguities=[str(item) for item in parsed.get("ambiguities", [])][:12],
            evidence_refs=[str(item) for item in parsed.get("evidence_refs", [])][:24],
            recommendation=str(parsed.get("recommendation", "ESCALATE")).upper(),
            remarks_summary=str(parsed.get("remarks_summary", "")),
            rationale=str(parsed.get("rationale", "")),
            unresolved_concerns=[str(item) for item in parsed.get("unresolved_concerns", [])][:12],
        )
    except (OpenAIError, ValueError, TypeError) as exc:
        elapsed = time.monotonic() - t0
        logger.error(
            "Assessment %s [%s]: GPT call failed after %.1fs — %s: %s",
            assessment_id, agent, elapsed, type(exc).__name__, exc,
            exc_info=True,
        )
        return _fallback_assessment(agent=agent, role=role, assessment_id=assessment_id, base=baseline)
    except Exception as exc:
        elapsed = time.monotonic() - t0
        logger.error(
            "Assessment %s [%s]: unexpected error after %.1fs — %s: %s",
            assessment_id, agent, elapsed, type(exc).__name__, exc,
            exc_info=True,
        )
        return _fallback_assessment(agent=agent, role=role, assessment_id=assessment_id, base=baseline)


async def _gpt_challenge(
    *,
    challenger_agent: str,
    target_agent: str,
    target_assessment: AgentAssessmentV2,
    challenge_id: str,
    job_package: JobPackage,
    candidate_package: CandidatePackage,
    reasoning_effort_override: str | None = None,
) -> ChallengeRecordV2:
    client = get_openai_client_with_timeout(_DELIBERATION_TIMEOUT_SECS)
    if client is None:
        logger.warning(
            "Challenge %s: OpenAI client unavailable (OPENAI_API_KEY not set); "
            "returning static fallback for %s→%s",
            challenge_id, challenger_agent, target_agent,
        )
        return ChallengeRecordV2(
            challenge_id=challenge_id,
            round_index=2,
            challenger_agent=challenger_agent,
            target_agent=target_agent,
            target_assessment_id=target_assessment.assessment_id,
            challenge_type="EVIDENCE_GAP",
            severity="NORMAL",
            challenge_text=f"{challenger_agent} challenges {target_agent} on evidence sufficiency.",
            evidence_refs=target_assessment.evidence_refs[:4],
        )

    settings = get_openai_settings()
    reasoning_effort = reasoning_effort_override or str(settings.get("reasoning_effort") or "xhigh")
    user_payload = {
        "challenger": challenger_agent,
        "target_agent": target_agent,
        "target_assessment": target_assessment.model_dump(mode="json"),
        "job": {"requirements": job_package.requirements},
        "candidate": {
            "resume_excerpt": _resume_text(candidate_package),
        },
    }
    schema = {
        "type": "object",
        "properties": {
            "challenge_type": {"type": "string"},
            "severity": {"type": "string", "enum": ["NORMAL", "CRITICAL"]},
            "challenge_text": {"type": "string"},
            "evidence_refs": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["challenge_type", "severity", "challenge_text", "evidence_refs"],
        "additionalProperties": False,
    }
    system_prompt = get_challenge_prompt(challenger_agent, target_agent)
    input_chars = len(json.dumps(user_payload, ensure_ascii=True, separators=(",", ":")))
    logger.info(
        "Challenge %s [%s→%s]: starting GPT call (model=%s, reasoning=%s, "
        "timeout=%.0fs, max_tokens=%d, input_chars=%d, max_attempts=%d)",
        challenge_id, challenger_agent, target_agent,
        settings.get("model"), reasoning_effort,
        _DELIBERATION_TIMEOUT_SECS, _MAX_OUTPUT_TOKENS, input_chars,
        _RETRY_MAX_ATTEMPTS + 1,
    )
    last_exc: BaseException | None = None
    for attempt in range(_RETRY_MAX_ATTEMPTS + 1):
        t0 = time.monotonic()
        try:
            response = await create_model_response(
                client=client,
                model=str(settings.get("model") or "gpt-5.4-2026-03-05"),
                system_prompt=system_prompt,
                user_text=json.dumps(user_payload, ensure_ascii=True, separators=(",", ":"))[:_MAX_INPUT_CHARS],
                temperature=0.3,
                max_output_tokens=_MAX_OUTPUT_TOKENS,
                reasoning_effort=reasoning_effort,
                schema_name=f"deliberation_challenge_{challenger_agent}",
                schema=schema,
            )
            elapsed = time.monotonic() - t0
            raw = extract_response_text(response) or ""
            parsed = safe_json_loads(raw)
            if not parsed:
                status = getattr(response, "status", "unknown")
                logger.error(
                    "Challenge %s [%s→%s] attempt %d/%d: GPT returned unparseable "
                    "response after %.1fs (raw_length=%d, status=%s, first_200=%r)",
                    challenge_id, challenger_agent, target_agent,
                    attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                    elapsed, len(raw), status, raw[:200],
                )
                if status == "incomplete":
                    raise OpenAIError("Response truncated: max_output_tokens reached")
                raise ValueError("Parse failed")

            logger.info(
                "Challenge %s [%s→%s]: GPT completed in %.1fs on attempt %d/%d",
                challenge_id, challenger_agent, target_agent,
                elapsed, attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
            )
            return ChallengeRecordV2(
                challenge_id=challenge_id,
                round_index=2,
                challenger_agent=challenger_agent,
                target_agent=target_agent,
                target_assessment_id=target_assessment.assessment_id,
                challenge_type=str(parsed.get("challenge_type", "EVIDENCE_GAP"))[:64],
                severity=str(parsed.get("severity", "NORMAL"))[:32],
                challenge_text=str(parsed.get("challenge_text", "Challenge failed"))[:2000],
                evidence_refs=[str(e) for e in parsed.get("evidence_refs", [])][:20],
            )
        except Exception as exc:
            elapsed = time.monotonic() - t0
            last_exc = exc
            if _is_transient_error(exc) and attempt < _RETRY_MAX_ATTEMPTS:
                delay = _RETRY_BASE_DELAY * (2 ** attempt)
                logger.warning(
                    "Challenge %s [%s→%s] attempt %d/%d failed after %.1fs "
                    "(transient: %s: %s), retrying in %.1fs",
                    challenge_id, challenger_agent, target_agent,
                    attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                    elapsed, type(exc).__name__, exc, delay,
                )
                await asyncio.sleep(delay)
                continue
            logger.error(
                "Challenge %s [%s→%s] attempt %d/%d failed after %.1fs — "
                "%s: %s (non-retryable or final attempt)",
                challenge_id, challenger_agent, target_agent,
                attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                elapsed, type(exc).__name__, exc,
                exc_info=True,
            )
            break

    fallback_text = (
        f"{challenger_agent} challenges {target_agent} assessment "
        f"(id={target_assessment.assessment_id}): automated challenge generation "
        f"failed after {_RETRY_MAX_ATTEMPTS + 1} attempts"
    )
    if last_exc:
        fallback_text += f" ({type(last_exc).__name__}: {str(last_exc)[:120]})"
    fallback_text += (
        ". Manual review required to verify evidence sufficiency and "
        "score justification in the target assessment."
    )
    return ChallengeRecordV2(
        challenge_id=challenge_id,
        round_index=2,
        challenger_agent=challenger_agent,
        target_agent=target_agent,
        target_assessment_id=target_assessment.assessment_id,
        challenge_type="EVIDENCE_GAP",
        severity="NORMAL",
        challenge_text=fallback_text[:2000],
        evidence_refs=target_assessment.evidence_refs[:4],
    )


async def _gpt_rebuttal(
    *,
    target_agent: str,
    challenge: ChallengeRecordV2,
    target_assessment: AgentAssessmentV2,
    rebuttal_id: str,
    reasoning_effort_override: str | None = None,
) -> RebuttalRecordV2:
    client = get_openai_client_with_timeout(_DELIBERATION_TIMEOUT_SECS)
    if client is None:
        logger.warning(
            "Rebuttal %s: OpenAI client unavailable (OPENAI_API_KEY not set); "
            "returning static fallback for %s",
            rebuttal_id, target_agent,
        )
        return RebuttalRecordV2(
            rebuttal_id=rebuttal_id,
            round_index=2,
            challenge_id=challenge.challenge_id,
            rebutting_agent=target_agent,
            rebuttal_text="Rebuttal unavailable.",
            resolution="UNRESOLVED",
            evidence_refs=target_assessment.evidence_refs[:4],
        )

    settings = get_openai_settings()
    reasoning_effort = reasoning_effort_override or str(settings.get("reasoning_effort") or "xhigh")
    user_payload = {
        "agent": target_agent,
        "original_assessment": target_assessment.model_dump(mode="json"),
        "incoming_challenge": challenge.model_dump(mode="json"),
    }
    input_chars = len(json.dumps(user_payload, ensure_ascii=True, separators=(",", ":")))
    logger.info(
        "Rebuttal %s [%s]: starting GPT call (model=%s, reasoning=%s, "
        "timeout=%.0fs, max_tokens=%d, input_chars=%d, max_attempts=%d)",
        rebuttal_id, target_agent,
        settings.get("model"), reasoning_effort,
        _DELIBERATION_TIMEOUT_SECS, _MAX_OUTPUT_TOKENS, input_chars,
        _RETRY_MAX_ATTEMPTS + 1,
    )
    schema = {
        "type": "object",
        "properties": {
            "rebuttal_text": {"type": "string"},
            "resolution": {"type": "string", "enum": ["RESOLVED", "UNRESOLVED"]},
            "evidence_refs": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["rebuttal_text", "resolution", "evidence_refs"],
        "additionalProperties": False,
    }
    system_prompt = get_rebuttal_prompt()
    last_exc: BaseException | None = None
    for attempt in range(_RETRY_MAX_ATTEMPTS + 1):
        t0 = time.monotonic()
        try:
            response = await create_model_response(
                client=client,
                model=str(settings.get("model") or "gpt-5.4-2026-03-05"),
                system_prompt=system_prompt,
                user_text=json.dumps(user_payload, ensure_ascii=True, separators=(",", ":"))[:_MAX_INPUT_CHARS],
                temperature=0.3,
                max_output_tokens=_MAX_OUTPUT_TOKENS,
                reasoning_effort=reasoning_effort,
                schema_name=f"deliberation_rebuttal_{target_agent}",
                schema=schema,
            )
            elapsed = time.monotonic() - t0
            raw = extract_response_text(response) or ""
            parsed = safe_json_loads(raw)
            if not parsed:
                status = getattr(response, "status", "unknown")
                logger.error(
                    "Rebuttal %s [%s] attempt %d/%d: GPT returned unparseable "
                    "response after %.1fs (raw_length=%d, status=%s, first_200=%r)",
                    rebuttal_id, target_agent,
                    attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                    elapsed, len(raw), status, raw[:200],
                )
                if status == "incomplete":
                    raise OpenAIError("Response truncated: max_output_tokens reached")
                raise ValueError("Parse failed")

            logger.info(
                "Rebuttal %s [%s]: GPT completed in %.1fs on attempt %d/%d",
                rebuttal_id, target_agent, elapsed,
                attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
            )
            return RebuttalRecordV2(
                rebuttal_id=rebuttal_id,
                round_index=2,
                challenge_id=challenge.challenge_id,
                rebutting_agent=target_agent,
                rebuttal_text=str(parsed.get("rebuttal_text", "Rebuttal failed"))[:2000],
                resolution=str(parsed.get("resolution", "UNRESOLVED"))[:32],
                evidence_refs=[str(e) for e in parsed.get("evidence_refs", [])][:20],
            )
        except Exception as exc:
            elapsed = time.monotonic() - t0
            last_exc = exc
            if _is_transient_error(exc) and attempt < _RETRY_MAX_ATTEMPTS:
                delay = _RETRY_BASE_DELAY * (2 ** attempt)
                logger.warning(
                    "Rebuttal %s [%s] attempt %d/%d failed after %.1fs "
                    "(transient: %s: %s), retrying in %.1fs",
                    rebuttal_id, target_agent,
                    attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                    elapsed, type(exc).__name__, exc, delay,
                )
                await asyncio.sleep(delay)
                continue
            logger.error(
                "Rebuttal %s [%s] attempt %d/%d failed after %.1fs — "
                "%s: %s (non-retryable or final attempt)",
                rebuttal_id, target_agent,
                attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                elapsed, type(exc).__name__, exc,
                exc_info=True,
            )
            break

    rebuttal_fallback = (
        f"{target_agent} rebuttal to challenge {challenge.challenge_id}: "
        f"automated rebuttal generation failed after {_RETRY_MAX_ATTEMPTS + 1} attempts"
    )
    if last_exc:
        rebuttal_fallback += f" ({type(last_exc).__name__}: {str(last_exc)[:120]})"
    rebuttal_fallback += ". Manual review required."
    return RebuttalRecordV2(
        rebuttal_id=rebuttal_id,
        round_index=2,
        challenge_id=challenge.challenge_id,
        rebutting_agent=target_agent,
        rebuttal_text=rebuttal_fallback[:2000],
        resolution="UNRESOLVED",
        evidence_refs=target_assessment.evidence_refs[:4],
    )


async def _gpt_score_revision(
    *,
    agent: str,
    original_assessment: AgentAssessmentV2,
    relevant_challenges: list[ChallengeRecordV2],
    relevant_rebuttals: list[RebuttalRecordV2],
    revision_id: str,
    idx: int,
) -> RecommendationRevisionRecordV2:
    client = get_openai_client_with_timeout(_DELIBERATION_TIMEOUT_SECS)
    if client is None:
        logger.warning(
            "Revision %s: OpenAI client unavailable (OPENAI_API_KEY not set); "
            "returning static fallback for %s",
            revision_id, agent,
        )
        return RecommendationRevisionRecordV2(
            revision_id=revision_id,
            round_index=3,
            agent=agent,
            previous_recommendation=original_assessment.recommendation,
            new_recommendation=original_assessment.recommendation,
            revision_reason="Revision unavailable.",
            evidence_refs=original_assessment.evidence_refs[:5],
        )

    settings = get_openai_settings()
    reasoning_effort = str(settings.get("reasoning_effort") or "xhigh")
    user_payload = {
        "agent": agent,
        "original_assessment": original_assessment.model_dump(mode="json"),
        "incoming_challenges": [c.model_dump(mode="json") for c in relevant_challenges],
        "outgoing_rebuttals": [r.model_dump(mode="json") for r in relevant_rebuttals],
    }
    input_chars = len(json.dumps(user_payload, ensure_ascii=True, separators=(",", ":")))
    logger.info(
        "Revision %s [%s]: starting GPT call (model=%s, reasoning=%s, "
        "timeout=%.0fs, max_tokens=%d, input_chars=%d, max_attempts=%d)",
        revision_id, agent,
        settings.get("model"), reasoning_effort,
        _DELIBERATION_TIMEOUT_SECS, _MAX_OUTPUT_TOKENS, input_chars,
        _RETRY_MAX_ATTEMPTS + 1,
    )
    schema = {
        "type": "object",
        "properties": {
            "new_recommendation": {"type": "string", "enum": ["ACCEPT", "REJECT", "ESCALATE"]},
            "revision_reason": {"type": "string"},
            "evidence_refs": {"type": "array", "items": {"type": "string"}},
            "key_factors": {"type": "array", "items": {"type": "string"}},
            "challenges_accepted": {"type": "array", "items": {"type": "string"}},
            "challenges_rejected": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["new_recommendation", "revision_reason", "evidence_refs", "key_factors", "challenges_accepted", "challenges_rejected"],
        "additionalProperties": False,
    }
    system_prompt = get_score_revision_prompt()
    last_exc: BaseException | None = None
    for attempt in range(_RETRY_MAX_ATTEMPTS + 1):
        t0 = time.monotonic()
        try:
            response = await create_model_response(
                client=client,
                model=str(settings.get("model") or "gpt-5.4-2026-03-05"),
                system_prompt=system_prompt,
                user_text=json.dumps(user_payload, ensure_ascii=True, separators=(",", ":"))[:_MAX_INPUT_CHARS],
                temperature=0.2,
                max_output_tokens=_MAX_OUTPUT_TOKENS,
                reasoning_effort=reasoning_effort,
                schema_name=f"deliberation_revision_{agent}",
                schema=schema,
            )
            elapsed = time.monotonic() - t0
            raw = extract_response_text(response) or ""
            parsed = safe_json_loads(raw)
            if not parsed:
                logger.error(
                    "Revision %s [%s] attempt %d/%d: GPT returned unparseable "
                    "response after %.1fs (raw_length=%d, first_200=%r)",
                    revision_id, agent,
                    attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                    elapsed, len(raw), raw[:200],
                )
                raise ValueError("Parse failed")

            logger.info(
                "Revision %s [%s]: GPT completed in %.1fs on attempt %d/%d "
                "(recommendation %s→%s)",
                revision_id, agent, elapsed,
                attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                original_assessment.recommendation, parsed.get("new_recommendation", "ESCALATE"),
            )
            return RecommendationRevisionRecordV2(
                revision_id=revision_id,
                round_index=3,
                agent=agent,
                previous_recommendation=original_assessment.recommendation,
                new_recommendation=str(parsed.get("new_recommendation", original_assessment.recommendation)).upper(),
                revision_reason=str(parsed.get("revision_reason", "No specific reason provided"))[:2000],
                evidence_refs=[str(e) for e in parsed.get("evidence_refs", [])][:20],
                key_factors=[str(f) for f in parsed.get("key_factors", [])][:12],
                challenges_accepted=[str(c) for c in parsed.get("challenges_accepted", [])][:12],
                challenges_rejected=[str(c) for c in parsed.get("challenges_rejected", [])][:12],
            )
        except Exception as exc:
            elapsed = time.monotonic() - t0
            last_exc = exc
            if _is_transient_error(exc) and attempt < _RETRY_MAX_ATTEMPTS:
                delay = _RETRY_BASE_DELAY * (2 ** attempt)
                logger.warning(
                    "Revision %s [%s] attempt %d/%d failed after %.1fs "
                    "(transient: %s: %s), retrying in %.1fs",
                    revision_id, agent,
                    attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                    elapsed, type(exc).__name__, exc, delay,
                )
                await asyncio.sleep(delay)
                continue
            logger.error(
                "Revision %s [%s] attempt %d/%d failed after %.1fs — "
                "%s: %s (non-retryable or final attempt)",
                revision_id, agent,
                attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                elapsed, type(exc).__name__, exc,
                exc_info=True,
            )
            break

    revision_fallback = (
        f"{agent} recommendation revision (id={revision_id}): automated revision generation "
        f"failed after {_RETRY_MAX_ATTEMPTS + 1} attempts"
    )
    if last_exc:
        revision_fallback += f" ({type(last_exc).__name__}: {str(last_exc)[:120]})"
    revision_fallback += ". Retaining original recommendation pending manual review."
    return RecommendationRevisionRecordV2(
        revision_id=revision_id,
        round_index=3,
        agent=agent,
        previous_recommendation=original_assessment.recommendation,
        new_recommendation=original_assessment.recommendation,
        revision_reason=revision_fallback[:2000],
        evidence_refs=original_assessment.evidence_refs[:5],
    )


async def _gpt_consensus(
    *,
    revisions: list[RecommendationRevisionRecordV2],
    disagreements: list[DisagreementRecordV2],
    baseline: RecommendationPackage,
) -> dict[str, Any]:
    """Return a dict with decision, confidence, consensus_summary, and justification fields."""
    client = get_openai_client_with_timeout(_DELIBERATION_TIMEOUT_SECS)

    unresolved_critical = sum(1 for item in disagreements if item.unresolved and item.severity.upper() == "CRITICAL")

    fallback_decision = _decision_from_revisions(
        revisions=revisions,
        unresolved_critical=unresolved_critical,
    )
    recommendation_tally = {"ACCEPT": 0, "REJECT": 0, "ESCALATE": 0}
    for rev in revisions:
        recommendation_tally[rev.new_recommendation] = recommendation_tally.get(rev.new_recommendation, 0) + 1
    fallback_summary = (
        "Consensus formed after three rounds with explicit disagreement capture. "
        f"Recommendation tally: ACCEPT={recommendation_tally['ACCEPT']}, REJECT={recommendation_tally['REJECT']}, "
        f"ESCALATE={recommendation_tally['ESCALATE']}, unresolved critical disagreements={unresolved_critical}."
    )
    fallback_result: dict[str, Any] = {
        "decision": fallback_decision,
        "confidence": 0.7,
        "consensus_summary": fallback_summary,
        "accept_justification": None,
        "reject_justification": None,
        "escalate_justification": None,
        "resolved_disagreements": [],
        "persistent_tensions": [d.summary for d in disagreements if d.unresolved][:12],
    }
    
    if client is None:
        logger.warning("Consensus: OpenAI client unavailable (OPENAI_API_KEY not set); using algorithmic fallback")
        return fallback_result

    settings = get_openai_settings()
    reasoning_effort = str(settings.get("reasoning_effort") or "xhigh")
    user_payload = {
        "revisions": [r.model_dump(mode="json") for r in revisions],
        "disagreements": [d.model_dump(mode="json") for d in disagreements],
        "baseline_decision": baseline.decision.value,
        "recommendation_tally": recommendation_tally,
        "unresolved_critical": unresolved_critical
    }
    input_chars = len(json.dumps(user_payload, ensure_ascii=True, separators=(",", ":")))
    logger.info(
        "Consensus: starting GPT call (model=%s, reasoning=%s, "
        "timeout=%.0fs, max_tokens=%d, input_chars=%d, revisions=%d, disagreements=%d)",
        settings.get("model"), reasoning_effort,
        _DELIBERATION_TIMEOUT_SECS, _MAX_ASSESSMENT_TOKENS, input_chars,
        len(revisions), len(disagreements),
    )
    schema = {
        "type": "object",
        "properties": {
            "decision": {"type": "string", "enum": ["ACCEPT", "REJECT", "ESCALATE"]},
            "confidence": {"type": "number"},
            "consensus_summary": {"type": "string"},
            "accept_justification": {"type": ["string", "null"]},
            "reject_justification": {"type": ["string", "null"]},
            "escalate_justification": {"type": ["string", "null"]},
            "resolved_disagreements": {"type": "array", "items": {"type": "string"}},
            "persistent_tensions": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["decision", "confidence", "consensus_summary", "resolved_disagreements", "persistent_tensions"],
        "additionalProperties": False,
    }
    system_prompt = get_consensus_prompt()
    t0 = time.monotonic()
    try:
        response = await create_model_response(
            client=client,
            model=str(settings.get("model") or "gpt-5.4-2026-03-05"),
            system_prompt=system_prompt,
            user_text=json.dumps(user_payload, ensure_ascii=True, separators=(",", ":"))[:_MAX_INPUT_CHARS],
            temperature=0.2,
            max_output_tokens=_MAX_ASSESSMENT_TOKENS,
            reasoning_effort=reasoning_effort,
            schema_name="deliberation_consensus",
            schema=schema,
        )
        elapsed = time.monotonic() - t0
        raw = extract_response_text(response) or ""
        parsed = safe_json_loads(raw)
        if not parsed:
            logger.error(
                "Consensus: GPT returned unparseable response after %.1fs "
                "(raw_length=%d, first_200=%r)",
                elapsed, len(raw), raw[:200],
            )
            raise ValueError("Parse failed")
            
        decision_str = str(parsed.get("decision", fallback_decision.value)).strip().upper()
        if decision_str not in ("ACCEPT", "REJECT", "ESCALATE"):
            decision_str = fallback_decision.value

        logger.info("Consensus: GPT completed in %.1fs (decision=%s)", elapsed, decision_str)
        return {
            "decision": Decision(decision_str),
            "confidence": float(parsed.get("confidence", 0.7)),
            "consensus_summary": str(parsed.get("consensus_summary", fallback_summary))[:3000],
            "accept_justification": str(parsed["accept_justification"])[:3000] if parsed.get("accept_justification") else None,
            "reject_justification": str(parsed["reject_justification"])[:3000] if parsed.get("reject_justification") else None,
            "escalate_justification": str(parsed["escalate_justification"])[:3000] if parsed.get("escalate_justification") else None,
            "resolved_disagreements": [str(r) for r in parsed.get("resolved_disagreements", [])][:12],
            "persistent_tensions": [str(t) for t in parsed.get("persistent_tensions", [])][:12],
        }
    except Exception as exc:
        elapsed = time.monotonic() - t0
        logger.error(
            "Consensus: GPT call failed after %.1fs — %s: %s; using algorithmic fallback",
            elapsed, type(exc).__name__, exc,
            exc_info=True,
        )
        return fallback_result


def _decision_from_revisions(
    *,
    revisions: list[RecommendationRevisionRecordV2],
    unresolved_critical: int,
) -> Decision:
    if unresolved_critical > 0:
        return Decision.ESCALATE
    tally = {"ACCEPT": 0, "REJECT": 0, "ESCALATE": 0}
    for rev in revisions:
        tally[rev.new_recommendation] = tally.get(rev.new_recommendation, 0) + 1
    # Majority vote; ties go to ESCALATE
    if tally["ACCEPT"] > tally["REJECT"] and tally["ACCEPT"] > tally["ESCALATE"]:
        return Decision.ACCEPT
    if tally["REJECT"] > tally["ACCEPT"] and tally["REJECT"] > tally["ESCALATE"]:
        return Decision.REJECT
    return Decision.ESCALATE


def _remaining(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


async def build_recommendation_v2(
    *,
    job_package: JobPackage,
    candidate_package: CandidatePackage,
    deliberation_inputs: dict[str, Any] | None = None,
    event_callback: EventCallback | None = None,
) -> RecommendationPackage:
    settings = get_openai_settings()
    model_version = str(settings.get("model") or "gpt-5.4-2026-03-05")
    reasoning_effort = str(settings.get("reasoning_effort") or "xhigh")
    started = time.monotonic()
    stage_bundle = dict(deliberation_inputs or {})
    stage_reviews = stage_bundle.get("stage_reviews") if isinstance(stage_bundle.get("stage_reviews"), dict) else {}
    matching_score = stage_bundle.get("matching_score") if isinstance(stage_bundle.get("matching_score"), dict) else {}
    fairness_audit = stage_bundle.get("fairness_audit") if isinstance(stage_bundle.get("fairness_audit"), dict) else {}
    explanation = stage_bundle.get("explanation") if isinstance(stage_bundle.get("explanation"), dict) else {}
    merit_score = float(matching_score.get("merit_score", matching_score.get("score", 0.0)) or 0.0)
    fairness_penalty_points = int(fairness_audit.get("fairness_penalty_points", 0) or 0)
    adjusted_score = max(0.0, min(100.0, merit_score - fairness_penalty_points))
    confidence_score = float(matching_score.get("confidence", 0.0) or 0.0)
    package_id = f"pkg-{job_package.job_id}-{candidate_package.candidate_id}-{int(time.time())}"
    agent_order = (
        ("job_requirement", "Requirements Analyst"),
        ("resume_analysis", "Resume Analyst"),
        ("matching", "Matching Specialist"),
        ("fairness", "Fairness Reviewer"),
        ("explanation", "Explanation Writer"),
    )

    async def _call_json(*, system_prompt: str, user_payload: dict[str, Any], schema_name: str, schema: dict[str, Any], max_tokens: int) -> dict[str, Any]:
        client = get_openai_client_with_timeout(_DELIBERATION_TIMEOUT_SECS)
        if client is None:
            raise RuntimeError("MODEL_UNAVAILABLE")
        response = await create_model_response(
            client=client,
            model=model_version,
            system_prompt=system_prompt,
            user_text=json.dumps(user_payload, ensure_ascii=True, separators=(",", ":"))[:_MAX_INPUT_CHARS],
            temperature=0.0,
            max_output_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            schema_name=schema_name,
            schema=schema,
        )
        raw_text = extract_response_text(response)
        parsed = safe_json_loads(raw_text or "") if raw_text else None
        if not isinstance(parsed, dict):
            raise ValueError("MODEL_SCHEMA_INVALID")
        return parsed

    def _baseline_package(
        *,
        decision: Decision,
        deliberation_trace: DeliberationTraceV2,
        consensus_summary: str,
    ) -> RecommendationPackage:
        evidence_ledger: list[Claim] = []
        unknowns: list[UnknownItem] = []
        for index, (stage_name, review_payload) in enumerate(stage_reviews.items(), start=1):
            if not isinstance(review_payload, dict):
                continue
            summary = str(review_payload.get("summary") or "").strip()
            remarks = str(review_payload.get("detailed_remarks") or summary).strip()
            evidence_ledger.append(
                Claim(
                    claim_id=f"{stage_name}-claim-{index}",
                    claim_text=summary or f"{stage_name} review available",
                    claim_type=ClaimType.EXPLANATION if stage_name == "explanation" else ClaimType.MATCHING,
                    confidence=max(0.0, min(1.0, float(review_payload.get("confidence", 0.0) or 0.0))),
                    citations=[stage_name],
                    supporting_notes=remarks[:2000],
                    counter_evidence=[],
                )
            )
            for ambiguity_index, ambiguity in enumerate(review_payload.get("ambiguities", [])[:3], start=1):
                text = str(ambiguity).strip()
                if not text:
                    continue
                unknowns.append(
                    UnknownItem(
                        unknown_id=f"{stage_name}-unknown-{ambiguity_index}",
                        description=text,
                        resolution_action="Review during human audit if outcome is borderline.",
                        decision_impact="May reduce confidence or require escalation.",
                    )
                )
        return RecommendationPackage(
            package_id=package_id,
            job_id=job_package.job_id,
            candidate_id=candidate_package.candidate_id,
            stage=job_package.stage,
            decision=decision,
            council_recommendation=decision,
            council_confidence=deliberation_trace.consensus.confidence if deliberation_trace.consensus else 0.0,
            score_components={
                "merit_score": merit_score,
                "fairness_penalty_points": float(fairness_penalty_points),
                "adjusted_score": adjusted_score,
                "confidence_score": confidence_score,
            },
            evidence_ledger=evidence_ledger,
            unknowns=unknowns,
            counterfactuals=CounterfactualSet(
                requirement_removal="If low-signal requirements were softened, the decision may improve.",
                learnability_assumption="Candidate learnability remains bounded by evidence in the stage reviews.",
                role_emphasis_shift="Different role emphasis may change the candidate's comparative standing.",
            ),
            fairness_flags=[str(item).strip() for item in fairness_audit.get("flags", []) if str(item).strip()],
            override_hints=["manual_review_required"] if decision == Decision.ESCALATE else [],
            deliberation_v2=deliberation_trace,
            decision_summary=RecommendationDecisionSummary(
                paragraph=consensus_summary[:480] or "Deliberation completed.",
                claim_refs=[claim.claim_id for claim in evidence_ledger[:8]],
                unknown_refs=[item.unknown_id for item in unknowns[:8]],
                fairness_refs=[str(item).strip() for item in fairness_audit.get("flags", []) if str(item).strip()][:8],
                policy_ref="verifier_audit_only",
                summary_source="derived_model",
                generated_at=_utc_now_iso(),
            ),
            verifier_refs=[],
            timeline_events=[],
            created_at=_utc_now_iso(),
        )

    try:
        assessments: list[AgentAssessmentV2] = []
        challenges: list[ChallengeRecordV2] = []
        rebuttals: list[RebuttalRecordV2] = []
        revisions: list[RecommendationRevisionRecordV2] = []
        disagreements: list[DisagreementRecordV2] = []
        rounds: list[DeliberationRoundMeta] = []

        await _emit(event_callback, {
            "phase": "initial_analysis",
            "event_type": "round_started",
            "round_index": 1,
            "created_at": _utc_now_iso(),
            "model_version": model_version,
            "reasoning_effort": reasoning_effort,
        })
        round_started = _utc_now_iso()
        assessment_schema = {
            "type": "object",
            "properties": {
                "strengths": {"type": "array", "items": {"type": "string"}},
                "weaknesses": {"type": "array", "items": {"type": "string"}},
                "risks": {"type": "array", "items": {"type": "string"}},
                "tradeoffs": {"type": "array", "items": {"type": "string"}},
                "ambiguities": {"type": "array", "items": {"type": "string"}},
                "evidence_refs": {"type": "array", "items": {"type": "string"}},
                "unresolved_concerns": {"type": "array", "items": {"type": "string"}},
                "recommendation": {"type": "string", "enum": ["ACCEPT", "REJECT", "ESCALATE"]},
                "remarks_summary": {"type": "string"},
                "rationale": {"type": "string"},
            },
            "required": [
                "strengths",
                "weaknesses",
                "risks",
                "tradeoffs",
                "ambiguities",
                "evidence_refs",
                "unresolved_concerns",
                "recommendation",
                "remarks_summary",
                "rationale",
            ],
            "additionalProperties": False,
        }
        for idx, (agent, role) in enumerate(agent_order, start=1):
            review_payload = stage_reviews.get(agent) if isinstance(stage_reviews.get(agent), dict) else {}
            parsed = await _call_json(
                system_prompt=get_assessment_prompt(agent, role),
                user_payload={
                    "agent": agent,
                    "role": role,
                    "job_package": job_package.model_dump(mode="json"),
                    "candidate_package": candidate_package.model_dump(mode="json"),
                    "stage_review": review_payload,
                    "matching_score": matching_score,
                    "fairness_audit": fairness_audit,
                    "explanation": explanation,
                    "adjusted_score": adjusted_score,
                },
                schema_name=f"deliberation_assessment_{agent}",
                schema=assessment_schema,
                max_tokens=_MAX_ASSESSMENT_TOKENS,
            )
            assessment = AgentAssessmentV2(
                assessment_id=f"asm-r1-{idx:03d}",
                agent=agent,
                role=role,
                strengths=[str(item).strip() for item in parsed.get("strengths", []) if str(item).strip()][:16],
                weaknesses=[str(item).strip() for item in parsed.get("weaknesses", []) if str(item).strip()][:16],
                risks=[str(item).strip() for item in parsed.get("risks", []) if str(item).strip()][:16],
                tradeoffs=[str(item).strip() for item in parsed.get("tradeoffs", []) if str(item).strip()][:12],
                ambiguities=[str(item).strip() for item in parsed.get("ambiguities", []) if str(item).strip()][:12],
                evidence_refs=[str(item).strip() for item in parsed.get("evidence_refs", []) if str(item).strip()][:24],
                recommendation=str(parsed.get("recommendation") or "ESCALATE").upper(),
                remarks_summary=str(parsed.get("remarks_summary") or "").strip()[:3000],
                rationale=str(parsed.get("rationale") or "").strip()[:3000],
                unresolved_concerns=[str(item).strip() for item in parsed.get("unresolved_concerns", []) if str(item).strip()][:12],
            )
            assessments.append(assessment)
            await _emit(event_callback, {
                "phase": "initial_analysis",
                "event_type": "agent_assessment",
                "round_index": 1,
                "agent_id": agent,
                "payload": assessment.model_dump(mode="json"),
                "created_at": _utc_now_iso(),
            })
        rounds.append(DeliberationRoundMeta(round_index=1, phase="initial_analysis", started_at=round_started, ended_at=_utc_now_iso(), status="COMPLETED"))

        await _emit(event_callback, {
            "phase": "challenge_rebuttal",
            "event_type": "round_started",
            "round_index": 2,
            "created_at": _utc_now_iso(),
            "model_version": model_version,
            "reasoning_effort": reasoning_effort,
        })
        round_started = _utc_now_iso()
        challenge_schema = {
            "type": "object",
            "properties": {
                "challenge_type": {"type": "string"},
                "severity": {"type": "string"},
                "challenge_text": {"type": "string"},
                "evidence_refs": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["challenge_type", "severity", "challenge_text", "evidence_refs"],
            "additionalProperties": False,
        }
        rebuttal_schema = {
            "type": "object",
            "properties": {
                "rebuttal_text": {"type": "string"},
                "resolution": {"type": "string"},
                "evidence_refs": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["rebuttal_text", "resolution", "evidence_refs"],
            "additionalProperties": False,
        }
        challenge_plan = [
            (challenger, target)
            for target, challengers in CHALLENGE_PAIRS.items()
            for challenger in challengers
            if target in {item.agent for item in assessments} and challenger in {item.agent for item in assessments}
        ]
        for idx, (challenger, target) in enumerate(challenge_plan, start=1):
            target_assessment = next(item for item in assessments if item.agent == target)
            parsed = await _call_json(
                system_prompt=get_challenge_prompt(challenger, target),
                user_payload={
                    "challenger_agent": challenger,
                    "target_agent": target,
                    "target_assessment": target_assessment.model_dump(mode="json"),
                    "stage_reviews": stage_reviews,
                    "matching_score": matching_score,
                    "fairness_audit": fairness_audit,
                },
                schema_name=f"deliberation_challenge_{challenger}_{target}",
                schema=challenge_schema,
                max_tokens=800,
            )
            challenge = ChallengeRecordV2(
                challenge_id=f"chg-r2-{idx:03d}",
                round_index=2,
                challenger_agent=challenger,
                target_agent=target,
                target_assessment_id=target_assessment.assessment_id,
                challenge_type=str(parsed.get("challenge_type") or "UNCERTAINTY")[:64],
                severity=str(parsed.get("severity") or "NORMAL")[:32],
                challenge_text=str(parsed.get("challenge_text") or "").strip()[:2000],
                evidence_refs=[str(item).strip() for item in parsed.get("evidence_refs", []) if str(item).strip()][:20],
            )
            challenges.append(challenge)
            await _emit(event_callback, {
                "phase": "challenge_rebuttal",
                "event_type": "challenge",
                "round_index": 2,
                "agent_id": challenger,
                "target_agent": target,
                "payload": challenge.model_dump(mode="json"),
                "created_at": _utc_now_iso(),
            })
            rebuttal_payload = await _call_json(
                system_prompt=get_rebuttal_prompt(),
                user_payload={
                    "challenge": challenge.model_dump(mode="json"),
                    "target_assessment": target_assessment.model_dump(mode="json"),
                    "stage_reviews": stage_reviews,
                },
                schema_name=f"deliberation_rebuttal_{target}_{idx}",
                schema=rebuttal_schema,
                max_tokens=800,
            )
            rebuttal = RebuttalRecordV2(
                rebuttal_id=f"rbt-r2-{idx:03d}",
                round_index=2,
                challenge_id=challenge.challenge_id,
                rebutting_agent=target,
                rebuttal_text=str(rebuttal_payload.get("rebuttal_text") or "").strip()[:2000],
                resolution=str(rebuttal_payload.get("resolution") or "UNRESOLVED")[:32],
                evidence_refs=[str(item).strip() for item in rebuttal_payload.get("evidence_refs", []) if str(item).strip()][:20],
            )
            rebuttals.append(rebuttal)
            if rebuttal.resolution.upper() != "RESOLVED":
                disagreements.append(
                    DisagreementRecordV2(
                        disagreement_id=f"dsg-r2-{idx:03d}",
                        summary=challenge.challenge_text,
                        agents=[challenger, target],
                        severity=challenge.severity,
                        unresolved=True,
                    )
                )
            await _emit(event_callback, {
                "phase": "challenge_rebuttal",
                "event_type": "rebuttal",
                "round_index": 2,
                "agent_id": target,
                "payload": rebuttal.model_dump(mode="json"),
                "created_at": _utc_now_iso(),
            })
        rounds.append(DeliberationRoundMeta(round_index=2, phase="challenge_rebuttal", started_at=round_started, ended_at=_utc_now_iso(), status="COMPLETED"))

        await _emit(event_callback, {
            "phase": "recommendation_revision",
            "event_type": "round_started",
            "round_index": 3,
            "created_at": _utc_now_iso(),
            "model_version": model_version,
            "reasoning_effort": reasoning_effort,
        })
        round_started = _utc_now_iso()
        revision_schema = {
            "type": "object",
            "properties": {
                "new_recommendation": {"type": "string", "enum": ["ACCEPT", "REJECT", "ESCALATE"]},
                "revision_reason": {"type": "string"},
                "evidence_refs": {"type": "array", "items": {"type": "string"}},
                "key_factors": {"type": "array", "items": {"type": "string"}},
                "challenges_accepted": {"type": "array", "items": {"type": "string"}},
                "challenges_rejected": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "new_recommendation",
                "revision_reason",
                "evidence_refs",
                "key_factors",
                "challenges_accepted",
                "challenges_rejected",
            ],
            "additionalProperties": False,
        }
        for idx, assessment in enumerate(assessments, start=1):
            relevant_challenges = [item.model_dump(mode="json") for item in challenges if item.target_agent == assessment.agent]
            relevant_rebuttals = [item.model_dump(mode="json") for item in rebuttals if item.rebutting_agent == assessment.agent]
            parsed = await _call_json(
                system_prompt=get_score_revision_prompt(),
                user_payload={
                    "assessment": assessment.model_dump(mode="json"),
                    "relevant_challenges": relevant_challenges,
                    "relevant_rebuttals": relevant_rebuttals,
                    "adjusted_score": adjusted_score,
                    "fairness_risk": fairness_audit.get("fairness_risk"),
                },
                schema_name=f"deliberation_revision_{assessment.agent}",
                schema=revision_schema,
                max_tokens=1000,
            )
            revision = RecommendationRevisionRecordV2(
                revision_id=f"rev-r3-{idx:03d}",
                round_index=3,
                agent=assessment.agent,
                previous_recommendation=assessment.recommendation,
                new_recommendation=str(parsed.get("new_recommendation") or assessment.recommendation).upper(),
                revision_reason=str(parsed.get("revision_reason") or "").strip()[:2000],
                evidence_refs=[str(item).strip() for item in parsed.get("evidence_refs", []) if str(item).strip()][:20],
                key_factors=[str(item).strip() for item in parsed.get("key_factors", []) if str(item).strip()][:12],
                challenges_accepted=[str(item).strip() for item in parsed.get("challenges_accepted", []) if str(item).strip()][:12],
                challenges_rejected=[str(item).strip() for item in parsed.get("challenges_rejected", []) if str(item).strip()][:12],
            )
            revisions.append(revision)
            await _emit(event_callback, {
                "phase": "recommendation_revision",
                "event_type": "recommendation_revision",
                "round_index": 3,
                "agent_id": assessment.agent,
                "payload": revision.model_dump(mode="json"),
                "created_at": _utc_now_iso(),
            })
        rounds.append(DeliberationRoundMeta(round_index=3, phase="recommendation_revision", started_at=round_started, ended_at=_utc_now_iso(), status="COMPLETED"))

        consensus_schema = {
            "type": "object",
            "properties": {
                "decision": {"type": "string", "enum": ["ACCEPT", "REJECT", "ESCALATE"]},
                "confidence": {"type": "number"},
                "consensus_summary": {"type": "string"},
                "accept_justification": {"type": "string"},
                "reject_justification": {"type": "string"},
                "escalate_justification": {"type": "string"},
                "resolved_disagreements": {"type": "array", "items": {"type": "string"}},
                "persistent_tensions": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "decision",
                "confidence",
                "consensus_summary",
                "accept_justification",
                "reject_justification",
                "escalate_justification",
                "resolved_disagreements",
                "persistent_tensions",
            ],
            "additionalProperties": False,
        }
        consensus_payload = await _call_json(
            system_prompt=get_consensus_prompt(),
            user_payload={
                "revisions": [item.model_dump(mode="json") for item in revisions],
                "disagreements": [item.model_dump(mode="json") for item in disagreements],
                "matching_score": matching_score,
                "fairness_audit": fairness_audit,
                "adjusted_score": adjusted_score,
                "explanation": explanation,
            },
            schema_name="deliberation_consensus",
            schema=consensus_schema,
            max_tokens=1400,
        )
        consensus_decision = Decision(str(consensus_payload.get("decision") or "ESCALATE").upper())
        consensus = ConsensusRecordV2(
            decision=consensus_decision,
            confidence=max(0.0, min(1.0, float(consensus_payload.get("confidence", 0.0) or 0.0))),
            consensus_summary=str(consensus_payload.get("consensus_summary") or "").strip()[:3000],
            supporting_assessment_ids=[item.assessment_id for item in assessments[:5]],
            unresolved_disagreement_ids=[item.disagreement_id for item in disagreements if item.unresolved][:12],
            justification_refs=[f"{item.agent}:review" for item in assessments[:8]],
            accept_justification=str(consensus_payload.get("accept_justification") or "").strip()[:3000] or None,
            reject_justification=str(consensus_payload.get("reject_justification") or "").strip()[:3000] or None,
            escalate_justification=str(consensus_payload.get("escalate_justification") or "").strip()[:3000] or None,
            resolved_disagreements=[str(item).strip() for item in consensus_payload.get("resolved_disagreements", []) if str(item).strip()][:12],
            persistent_tensions=[str(item).strip() for item in consensus_payload.get("persistent_tensions", []) if str(item).strip()][:12],
        )
        await _emit(event_callback, {
            "phase": "consensus",
            "event_type": "consensus",
            "payload": consensus.model_dump(mode="json"),
            "created_at": _utc_now_iso(),
        })
        deliberation_trace = DeliberationTraceV2(
            model_version=model_version,
            reasoning_effort=reasoning_effort,
            rounds=rounds,
            agent_assessments=assessments,
            challenges=challenges,
            rebuttals=rebuttals,
            recommendation_revisions=revisions,
            disagreements=disagreements,
            consensus=consensus,
            timeline_cursor=None,
            shadow_comparison={},
        )
        package = _baseline_package(
            decision=consensus_decision,
            deliberation_trace=deliberation_trace,
            consensus_summary=consensus.consensus_summary,
        )
        await _emit(event_callback, {
            "phase": "consensus",
            "event_type": "package_ready",
            "payload": {"package_id": package.package_id, "decision": package.decision.value},
            "created_at": _utc_now_iso(),
        })
        return package
    except Exception as exc:
        logger.exception("SSE deliberation degraded; forcing escalate")
        summary = f"SSE deliberation degraded after {time.monotonic() - started:.1f}s: {type(exc).__name__}"
        deliberation_trace = DeliberationTraceV2(
            model_version=model_version,
            reasoning_effort=reasoning_effort,
            rounds=[],
            agent_assessments=[],
            challenges=[],
            rebuttals=[],
            recommendation_revisions=[],
            disagreements=[
                DisagreementRecordV2(
                    disagreement_id="sse-degraded",
                    summary=summary,
                    agents=["sse"],
                    severity="CRITICAL",
                    unresolved=True,
                )
            ],
            consensus=ConsensusRecordV2(
                decision=Decision.ESCALATE,
                confidence=0.0,
                consensus_summary="SSE deliberation degraded; manual review required.",
                supporting_assessment_ids=[],
                unresolved_disagreement_ids=["sse-degraded"],
                justification_refs=[],
                escalate_justification="SSE deliberation degraded before a reliable council recommendation could be produced.",
                resolved_disagreements=[],
                persistent_tensions=[summary],
            ),
            timeline_cursor=None,
            shadow_comparison={},
        )
        return _baseline_package(
            decision=Decision.ESCALATE,
            deliberation_trace=deliberation_trace,
            consensus_summary="SSE deliberation degraded; manual review required.",
        )
