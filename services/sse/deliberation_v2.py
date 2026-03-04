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
    ConsensusRecordV2,
    Decision,
    DeliberationRoundMeta,
    DeliberationTraceV2,
    DisagreementRecordV2,
    JobPackage,
    RebuttalRecordV2,
    RecommendationPackage,
    ScoreRevisionRecordV2,
)
from services.sse.agent_prompts import (
    CHALLENGE_PAIRS,
    get_assessment_prompt,
    get_challenge_prompt,
    get_consensus_prompt,
    get_rebuttal_prompt,
    get_score_revision_prompt,
)
from services.sse.deliberation import build_recommendation as build_recommendation_v1

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]

_MAX_INPUT_CHARS = int(os.getenv("DELIBERATION_V2_MAX_INPUT_CHARS", "10000"))
_MAX_OUTPUT_TOKENS = int(os.getenv("DELIBERATION_V2_MAX_OUTPUT_TOKENS", "6000"))
_MAX_ASSESSMENT_TOKENS = int(os.getenv("DELIBERATION_V2_ASSESSMENT_MAX_TOKENS", "2400"))
_MAX_PARALLEL_CALLS = int(os.getenv("DELIBERATION_V2_MAX_PARALLEL_CALLS", "8"))
_CHALLENGE_MODE = os.getenv("DELIBERATION_V2_CHALLENGE_MODE", "cross_domain").strip().lower()
_TIME_BUDGET_SECS = float(os.getenv("DELIBERATION_V2_TIME_BUDGET_SECS", "0"))
_AGENT_ORDER = (
    ("job_requirement", "Requirements Analyst"),
    ("localization", "Localization Specialist"),
    ("resume_analysis", "Resume Analyst"),
    ("skill_normalization", "Skill Normalizer"),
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
        score=max(0.0, min(1.0, (merit * 0.8) + (required_fit * 0.2))),
        confidence=max(0.0, min(1.0, confidence)),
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
            "score": {"type": "number"},
            "confidence": {"type": "number"},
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
            "score",
            "confidence",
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
            model=str(settings.get("model") or "gpt-5.2-2025-12-11"),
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
        logger.info("Assessment %s [%s]: GPT completed in %.1fs (score=%.3f)", assessment_id, agent, elapsed, parsed.get("score", 0))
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
            score=float(parsed.get("score", 0.0)),
            confidence=float(parsed.get("confidence", 0.0)),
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
                model=str(settings.get("model") or "gpt-5.2-2025-12-11"),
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
                model=str(settings.get("model") or "gpt-5.2-2025-12-11"),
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
) -> ScoreRevisionRecordV2:
    client = get_openai_client_with_timeout(_DELIBERATION_TIMEOUT_SECS)
    if client is None:
        logger.warning(
            "Revision %s: OpenAI client unavailable (OPENAI_API_KEY not set); "
            "returning static fallback for %s",
            revision_id, agent,
        )
        return ScoreRevisionRecordV2(
            revision_id=revision_id,
            round_index=3,
            agent=agent,
            previous_score=original_assessment.score,
            new_score=original_assessment.score,
            previous_confidence=original_assessment.confidence,
            new_confidence=original_assessment.confidence,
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
            "new_score": {"type": "number"},
            "new_confidence": {"type": "number"},
            "revision_reason": {"type": "string"},
            "evidence_refs": {"type": "array", "items": {"type": "string"}},
            "key_factors": {"type": "array", "items": {"type": "string"}},
            "challenges_accepted": {"type": "array", "items": {"type": "string"}},
            "challenges_rejected": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["new_score", "new_confidence", "revision_reason", "evidence_refs", "key_factors", "challenges_accepted", "challenges_rejected"],
        "additionalProperties": False,
    }
    system_prompt = get_score_revision_prompt()
    last_exc: BaseException | None = None
    for attempt in range(_RETRY_MAX_ATTEMPTS + 1):
        t0 = time.monotonic()
        try:
            response = await create_model_response(
                client=client,
                model=str(settings.get("model") or "gpt-5.2-2025-12-11"),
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
                "(score %.3f→%.3f, confidence %.3f→%.3f)",
                revision_id, agent, elapsed,
                attempt + 1, _RETRY_MAX_ATTEMPTS + 1,
                original_assessment.score, parsed.get("new_score", 0),
                original_assessment.confidence, parsed.get("new_confidence", 0),
            )
            return ScoreRevisionRecordV2(
                revision_id=revision_id,
                round_index=3,
                agent=agent,
                previous_score=original_assessment.score,
                new_score=float(parsed.get("new_score", original_assessment.score)),
                previous_confidence=original_assessment.confidence,
                new_confidence=float(parsed.get("new_confidence", original_assessment.confidence)),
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
        f"{agent} score revision (id={revision_id}): automated revision generation "
        f"failed after {_RETRY_MAX_ATTEMPTS + 1} attempts"
    )
    if last_exc:
        revision_fallback += f" ({type(last_exc).__name__}: {str(last_exc)[:120]})"
    revision_fallback += ". Retaining original scores pending manual review."
    return ScoreRevisionRecordV2(
        revision_id=revision_id,
        round_index=3,
        agent=agent,
        previous_score=original_assessment.score,
        new_score=original_assessment.score,
        previous_confidence=original_assessment.confidence,
        new_confidence=original_assessment.confidence,
        revision_reason=revision_fallback[:2000],
        evidence_refs=original_assessment.evidence_refs[:5],
    )


async def _gpt_consensus(
    *,
    revisions: list[ScoreRevisionRecordV2],
    disagreements: list[DisagreementRecordV2],
    baseline: RecommendationPackage,
) -> dict[str, Any]:
    """Return a dict with decision, confidence, consensus_summary, and justification fields."""
    client = get_openai_client_with_timeout(_DELIBERATION_TIMEOUT_SECS)
    
    avg_score = sum(item.new_score for item in revisions) / max(1, len(revisions))
    avg_confidence = sum(item.new_confidence for item in revisions) / max(1, len(revisions))
    unresolved_critical = sum(1 for item in disagreements if item.unresolved and item.severity.upper() == "CRITICAL")
    
    fallback_decision = _decision_from_revisions(
        avg_score=avg_score,
        avg_confidence=avg_confidence,
        unresolved_critical=unresolved_critical,
    )
    fallback_summary = (
        "Consensus formed after three rounds with explicit disagreement capture. "
        f"Average revised score={avg_score:.2f}, average revised confidence={avg_confidence:.2f}, "
        f"unresolved critical disagreements={unresolved_critical}."
    )
    fallback_confidence = max(0.0, min(1.0, avg_confidence))
    fallback_result: dict[str, Any] = {
        "decision": fallback_decision,
        "confidence": fallback_confidence,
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
        "avg_score": avg_score,
        "avg_confidence": avg_confidence,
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
            model=str(settings.get("model") or "gpt-5.2-2025-12-11"),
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
            "confidence": float(parsed.get("confidence", fallback_confidence)),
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
    avg_score: float,
    avg_confidence: float,
    unresolved_critical: int,
) -> Decision:
    if unresolved_critical > 0:
        return Decision.ESCALATE
    if avg_score >= 0.72 and avg_confidence >= 0.62:
        return Decision.ACCEPT
    if avg_score <= 0.30 and avg_confidence >= 0.70:
        return Decision.REJECT
    return Decision.ESCALATE


def _remaining(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


async def build_recommendation_v2(
    *,
    job_package: JobPackage,
    candidate_package: CandidatePackage,
    constitution_hash: str,
    policy: dict[str, Any],
    event_callback: EventCallback | None = None,
) -> RecommendationPackage:
    _deliberation_start = time.monotonic()
    deadline = (_deliberation_start + _TIME_BUDGET_SECS) if _TIME_BUDGET_SECS > 0 else float("inf")
    baseline = build_recommendation_v1(
        job_package=job_package,
        candidate_package=candidate_package,
        constitution_hash=constitution_hash,
        policy=policy,
    )
    settings = get_openai_settings()
    model_version = str(settings.get("model") or "gpt-5.2-2025-12-11")
    reasoning_effort = str(settings.get("reasoning_effort") or "xhigh")

    rounds: list[DeliberationRoundMeta] = []
    assessments: list[AgentAssessmentV2] = []
    challenges: list[ChallengeRecordV2] = []
    rebuttals: list[RebuttalRecordV2] = []
    revisions: list[ScoreRevisionRecordV2] = []
    disagreements: list[DisagreementRecordV2] = []

    # ── Round 1: independent assessments (concurrent) ──
    round_1_started = _utc_now_iso()
    await _emit(
        event_callback,
        {
            "phase": "initial_analysis",
            "event_type": "round_started",
            "round_index": 1,
            "created_at": round_1_started,
            "model_version": model_version,
            "reasoning_effort": reasoning_effort,
        },
    )

    async def _run_assessment(idx: int, agent: str, role: str) -> AgentAssessmentV2:
        return await _gpt_assessment(
            agent=agent,
            role=role,
            assessment_id=f"asm-r1-{idx:03d}",
            job_package=job_package,
            candidate_package=candidate_package,
            baseline=baseline,
        )

    # Run assessments concurrently in batches of _MAX_PARALLEL_CALLS.
    batch_size = max(1, _MAX_PARALLEL_CALLS)
    agent_list = list(_AGENT_ORDER)
    for batch_start in range(0, len(agent_list), batch_size):
        batch = agent_list[batch_start : batch_start + batch_size]
        tasks = [
            _run_assessment(batch_start + i + 1, agent, role)
            for i, (agent, role) in enumerate(batch)
        ]
        batch_results = await asyncio.gather(*tasks, return_exceptions=True)
        for i, result in enumerate(batch_results):
            idx = batch_start + i + 1
            agent, role = batch[i]
            if isinstance(result, BaseException):
                logger.error("Assessment %s failed: %s", agent, result)
                result = _fallback_assessment(agent=agent, role=role, assessment_id=f"asm-r1-{idx:03d}", base=baseline)
            assessments.append(result)
            await _emit(
                event_callback,
                {
                    "phase": "initial_analysis",
                    "event_type": "agent_assessment",
                    "round_index": 1,
                    "agent_id": agent,
                    "agent_role": role,
                    "model_version": model_version,
                    "reasoning_effort": reasoning_effort,
                    "score_snapshot": result.score,
                    "confidence_snapshot": result.confidence,
                    "phase_progress": f"{idx}/{len(_AGENT_ORDER)}",
                    "payload": result.model_dump(mode="json"),
                    "created_at": _utc_now_iso(),
                },
            )

    rounds.append(
        DeliberationRoundMeta(
            round_index=1,
            phase="initial_analysis",
            started_at=round_1_started,
            ended_at=_utc_now_iso(),
            status="COMPLETED",
        )
    )

    # ── Round 2: Cross-domain challenge + rebuttal (time-budget aware) ──
    round_2_started = _utc_now_iso()
    round_2_status = "COMPLETED"
    # Need at least 40s for Round 3 (revisions + consensus).
    min_remaining_for_round3 = 40.0

    if _remaining(deadline) > min_remaining_for_round3:
        await _emit(
            event_callback,
            {
                "phase": "challenge_rebuttal",
                "event_type": "round_started",
                "round_index": 2,
                "created_at": round_2_started,
                "model_version": model_version,
                "reasoning_effort": reasoning_effort,
            },
        )
        assessment_by_agent = {item.agent: item for item in assessments}

        if _CHALLENGE_MODE == "cross_domain":
            challenge_plan: list[tuple[str, str]] = []
            for target_agent, challengers in CHALLENGE_PAIRS.items():
                if target_agent in assessment_by_agent:
                    for ch in challengers:
                        if ch in assessment_by_agent:
                            challenge_plan.append((ch, target_agent))
        else:
            challenge_plan = [
                (_AGENT_ORDER[idx][0], _AGENT_ORDER[(idx + 1) % len(_AGENT_ORDER)][0])
                for idx in range(len(_AGENT_ORDER))
            ]

        challenge_counter = 0
        for challenger, target in challenge_plan:
            if _remaining(deadline) < min_remaining_for_round3:
                logger.warning(
                    "Time budget exhausted during Round 2 after %d/%d pairs (%.1fs left)",
                    challenge_counter, len(challenge_plan), _remaining(deadline),
                )
                round_2_status = "PARTIAL"
                break

            challenge_counter += 1
            target_assessment = assessment_by_agent[target]
            challenge_id = f"chg-r2-{challenge_counter:03d}"

            challenge = await _gpt_challenge(
                challenger_agent=challenger,
                target_agent=target,
                target_assessment=target_assessment,
                challenge_id=challenge_id,
                job_package=job_package,
                candidate_package=candidate_package,
            )
            challenges.append(challenge)
            await _emit(
                event_callback,
                {
                    "phase": "challenge_rebuttal",
                    "event_type": "challenge",
                    "round_index": 2,
                    "agent_id": challenger,
                    "target_agent": target,
                    "severity": challenge.severity,
                    "model_version": model_version,
                    "reasoning_effort": reasoning_effort,
                    "phase_progress": f"{challenge_counter}/{len(challenge_plan)}",
                    "payload": challenge.model_dump(mode="json"),
                    "created_at": _utc_now_iso(),
                },
            )

            if _remaining(deadline) < min_remaining_for_round3:
                round_2_status = "PARTIAL"
                break

            rebuttal_id = f"rbt-r2-{challenge_counter:03d}"
            rebuttal = await _gpt_rebuttal(
                target_agent=target,
                challenge=challenge,
                target_assessment=target_assessment,
                rebuttal_id=rebuttal_id,
            )
            rebuttals.append(rebuttal)
            await _emit(
                event_callback,
                {
                    "phase": "challenge_rebuttal",
                    "event_type": "rebuttal",
                    "round_index": 2,
                    "agent_id": target,
                    "target_agent": challenger,
                    "resolution": rebuttal.resolution,
                    "model_version": model_version,
                    "reasoning_effort": reasoning_effort,
                    "phase_progress": f"{challenge_counter}/{len(challenge_plan)}",
                    "payload": rebuttal.model_dump(mode="json"),
                    "created_at": _utc_now_iso(),
                },
            )

            if rebuttal.resolution == "UNRESOLVED":
                disagreements.append(
                    DisagreementRecordV2(
                        disagreement_id=f"dsg-r2-{challenge_counter:03d}",
                        summary=f"Unresolved {challenge.severity.lower()} challenge: {challenge.challenge_text}",
                        agents=[challenger, target],
                        severity=challenge.severity,
                        unresolved=True,
                    )
                )
    else:
        logger.warning("Skipping Round 2 entirely — only %.1fs remaining", _remaining(deadline))
        round_2_status = "SKIPPED"

    rounds.append(
        DeliberationRoundMeta(
            round_index=2,
            phase="challenge_rebuttal",
            started_at=round_2_started,
            ended_at=_utc_now_iso(),
            status=round_2_status,
        )
    )

    # ── Round 3: score revisions + consensus (time-budget aware) ──
    round_3_started = _utc_now_iso()
    round_3_status = "COMPLETED"
    # Reserve at least 15s for consensus call.
    min_remaining_for_consensus = 15.0

    await _emit(
        event_callback,
        {
            "phase": "score_revision",
            "event_type": "round_started",
            "round_index": 3,
            "created_at": round_3_started,
            "model_version": model_version,
            "reasoning_effort": reasoning_effort,
        },
    )
    for idx, assessment in enumerate(assessments, start=1):
        if _remaining(deadline) < min_remaining_for_consensus:
            logger.warning(
                "Time budget exhausted during Round 3 after %d/%d revisions (%.1fs left)",
                idx - 1, len(assessments), _remaining(deadline),
            )
            round_3_status = "PARTIAL"
            # Use original assessment scores for remaining agents.
            for j in range(idx, len(assessments) + 1):
                if j > len(assessments):
                    break
                remaining = assessments[j - 1]
                revisions.append(
                    ScoreRevisionRecordV2(
                        revision_id=f"rev-r3-{j:03d}",
                        round_index=3,
                        agent=remaining.agent,
                        previous_score=remaining.score,
                        new_score=remaining.score,
                        previous_confidence=remaining.confidence,
                        new_confidence=remaining.confidence,
                        revision_reason="Time budget reached; using original assessment.",
                        evidence_refs=remaining.evidence_refs[:5],
                    )
                )
            break

        rel_challenges = [c for c in challenges if c.target_assessment_id == assessment.assessment_id]
        rel_rebuttals = [r for r in rebuttals if r.rebutting_agent == assessment.agent]
        revision_id = f"rev-r3-{idx:03d}"

        revision = await _gpt_score_revision(
            agent=assessment.agent,
            original_assessment=assessment,
            relevant_challenges=rel_challenges,
            relevant_rebuttals=rel_rebuttals,
            revision_id=revision_id,
            idx=idx,
        )
        revisions.append(revision)
        await _emit(
            event_callback,
            {
                "phase": "score_revision",
                "event_type": "score_revision",
                "round_index": 3,
                "agent_id": assessment.agent,
                "original_score": assessment.score,
                "new_score": revision.new_score,
                "score_delta": round(revision.new_score - assessment.score, 3),
                "model_version": model_version,
                "reasoning_effort": reasoning_effort,
                "phase_progress": f"{idx}/{len(assessments)}",
                "payload": revision.model_dump(mode="json"),
                "created_at": _utc_now_iso(),
            },
        )
    rounds.append(
        DeliberationRoundMeta(
            round_index=3,
            phase="score_revision",
            started_at=round_3_started,
            ended_at=_utc_now_iso(),
            status=round_3_status,
        )
    )

    consensus_result = await _gpt_consensus(
        revisions=revisions,
        disagreements=disagreements,
        baseline=baseline,
    )
    consensus_decision = consensus_result["decision"]
    consensus_confidence = consensus_result["confidence"]
    consensus_summary = consensus_result["consensus_summary"]

    # Note partial rounds in the summary if applicable.
    partial_note = ""
    if round_2_status != "COMPLETED" or round_3_status != "COMPLETED":
        partial_note = (
            f" [Deliberation completed with round 2={round_2_status.lower()}, "
            f"round 3={round_3_status.lower()} due to time budget.]"
        )
        consensus_summary = consensus_summary + partial_note

    consensus = ConsensusRecordV2(
        decision=consensus_decision,
        confidence=consensus_confidence,
        consensus_summary=consensus_summary,
        supporting_assessment_ids=[item.assessment_id for item in assessments[:4]],
        unresolved_disagreement_ids=[item.disagreement_id for item in disagreements if item.unresolved][:8],
        justification_refs=[claim.claim_id for claim in baseline.evidence_ledger[:8]],
        accept_justification=consensus_result.get("accept_justification"),
        reject_justification=consensus_result.get("reject_justification"),
        escalate_justification=consensus_result.get("escalate_justification"),
        resolved_disagreements=consensus_result.get("resolved_disagreements", []),
        persistent_tensions=consensus_result.get("persistent_tensions", []),
    )
    await _emit(
        event_callback,
        {
            "phase": "consensus",
            "event_type": "consensus",
            "round_index": 3,
            "decision": consensus_decision.value,
            "confidence": consensus_confidence,
            "num_resolved_disagreements": len(consensus_result.get("resolved_disagreements", [])),
            "num_persistent_tensions": len(consensus_result.get("persistent_tensions", [])),
            "model_version": model_version,
            "reasoning_effort": reasoning_effort,
            "payload": consensus.model_dump(mode="json"),
            "created_at": _utc_now_iso(),
        },
    )

    elapsed = time.monotonic() - _deliberation_start
    budget_label = f"{_TIME_BUDGET_SECS:.0f}s" if _TIME_BUDGET_SECS > 0 else "unlimited"
    logger.info(
        "Deliberation completed in %.1fs (budget=%s): R2=%s R3=%s challenges=%d rebuttals=%d revisions=%d",
        elapsed, budget_label, round_2_status, round_3_status,
        len(challenges), len(rebuttals), len(revisions),
    )

    deliberation_trace = DeliberationTraceV2(
        model_version=model_version,
        reasoning_effort=reasoning_effort,
        rounds=rounds,
        agent_assessments=assessments,
        challenges=challenges,
        rebuttals=rebuttals,
        score_revisions=revisions,
        disagreements=disagreements,
        consensus=consensus,
        timeline_cursor=None,
        shadow_comparison={},
    )

    package = baseline.model_copy(
        update={
            "decision": consensus_decision,
            "deliberation_v2": deliberation_trace,
        }
    )

    await _emit(
        event_callback,
        {
            "phase": "consensus",
            "event_type": "signed_package_ready",
            "model_version": model_version,
            "reasoning_effort": reasoning_effort,
            "payload": {"package_id": package.package_id, "decision": package.decision.value},
            "created_at": _utc_now_iso(),
        },
    )
    return package
