"""Shared recommendation trust verification helpers."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from services.orchestrator.client import (
    CONSTITUTION_CURRENT_URL,
    CONSTITUTION_KEYS_URL_TEMPLATE,
    CONSTITUTION_VERSIONS_URL,
    SSE_EVALUATE_URL,
    SSE_EVALUATE_V2_URL,
    SSE_EVALUATE_V2_STREAM_URL,
)
from services.sse.storage import (
    ensure_seed_artifact,
    list_versions,
    load_artifact,
    PUBLIC_KEY_PATH,
)
from shared.canonical import canonical_dumps
from shared.canonical import digest_sha256_hex as _canonical_digest

GetJson = Callable[..., Awaitable[Dict[str, Any]]]
PostJson = Callable[..., Awaitable[Dict[str, Any]]]
PostSseStream = Callable[..., Awaitable[Dict[str, Any]]]
StreamEventCallback = Callable[[Dict[str, Any]], Awaitable[None]]

RECOMMENDATION_STATUS_TRUSTED = "TRUSTED"
RECOMMENDATION_STATUS_UNTRUSTED = "UNTRUSTED_OUTPUT"
RECOMMENDATION_ALLOWED_STAGES = {"APPLICATION", "PHONE_SCREEN", "ONSITE", "TAKE_HOME", "FINAL"}
RECOMMENDATION_REQUIRED_COUNTERFACTUAL_KEYS = {
    "requirement_removal",
    "learnability_assumption",
    "role_emphasis_shift",
}
REVIEW_ALLOWED_ACTIONS = {"ACCEPT", "REJECT", "ESCALATE"}
RECOMMENDATION_DECISION_SUMMARY_REQUIRED_MIN_VERSION = (
    os.getenv("RECOMMENDATION_DECISION_SUMMARY_REQUIRED_MIN_VERSION", "1.0.0").strip() or "1.0.0"
)
RECOMMENDATION_DECISION_SUMMARY_MAX_CHARS = 480
RECOMMENDATION_DECISION_SUMMARY_ALLOWED_SOURCES = {
    "signed_deterministic",
    "signed_template",
    "signed_human_reviewed",
}
RECOMMENDATION_DECISION_SUMMARY_UNCERTAINTY_HINTS = {
    "unknown",
    "uncertain",
    "pending",
    "not verified",
    "manual review",
    "needs review",
}
RECOMMENDATION_DECISION_SUMMARY_PROHIBITED_PATTERNS = (
    re.compile(r"\brace\b", re.IGNORECASE),
    re.compile(r"\bgender\b", re.IGNORECASE),
    re.compile(r"\bsex\b", re.IGNORECASE),
    re.compile(r"\breligion\b", re.IGNORECASE),
    re.compile(r"\bethnic(?:ity)?\b", re.IGNORECASE),
    re.compile(r"\bnationality\b", re.IGNORECASE),
    re.compile(r"\bpregnan\w*\b", re.IGNORECASE),
)


@dataclass(slots=True)
class RecommendationVerification:
    trusted: bool
    verification_status: str
    errors: list[str]
    package: Dict[str, Any]
    envelope: Dict[str, Any]
    package_id: str
    constitution_version: str
    constitution_hash: str
    sse_version: str
    compatibility: Dict[str, Any] | None = None
    shadow_comparison: Dict[str, Any] | None = None
    primary_engine: str = "v1"
    shadow_mode_enabled: bool = False
    critical_shadow_mismatch: bool = False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


async def _noop_stream_event_callback(_event: Dict[str, Any]) -> None:
    return None


async def _get_json_compat(
    get_json: GetJson,
    url: str,
    *,
    include_internal_auth: bool,
) -> Dict[str, Any]:
    try:
        return await get_json(url, include_internal_auth=include_internal_auth)
    except TypeError:
        return await get_json(url)


async def _post_json_compat(
    post_json: PostJson,
    url: str,
    payload: Dict[str, Any],
    *,
    include_internal_auth: bool,
) -> Dict[str, Any]:
    try:
        return await post_json(url, payload, include_internal_auth=include_internal_auth)
    except TypeError:
        return await post_json(url, payload)


def _constitution_base_url() -> str:
    configured = str(CONSTITUTION_VERSIONS_URL or "").strip()
    marker = "/constitution/versions"
    if marker in configured:
        return configured.split(marker, 1)[0].rstrip("/")
    return configured.rsplit("/", 1)[0].rstrip("/")


def _load_constitution_current_local() -> Dict[str, Any]:
    """Load current constitution version/hash from local storage (no HTTP)."""
    ensure_seed_artifact()
    versions = list_versions()
    if not versions:
        return {}
    version = versions[0]
    artifact = load_artifact(version)
    if artifact is None:
        return {}
    artifact_hash = _canonical_digest(canonical_dumps(artifact).encode("utf-8"))
    return {"version": version, "hash": artifact_hash}


def _load_public_key_local(key_id: str) -> Dict[str, Any]:
    """Load verification public key from local storage (no HTTP)."""
    try:
        public_key_pem = PUBLIC_KEY_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    return {
        "key_id": key_id,
        "public_key_pem": public_key_pem,
        "status": "ACTIVE",
        "revoked_at": None,
    }


def canonical_json_bytes(payload: Dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _string_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    output: list[str] = []
    for item in raw:
        text = str(item).strip()
        if text:
            output.append(text)
    return output


def _parse_semver(version_text: str) -> tuple[int, int, int] | None:
    cleaned = str(version_text or "").strip().lstrip("vV")
    if not cleaned:
        return None
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", cleaned)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _version_at_least(version_text: str, minimum_text: str) -> bool:
    parsed_version = _parse_semver(version_text)
    parsed_minimum = _parse_semver(minimum_text)
    if parsed_version is None or parsed_minimum is None:
        return False
    return parsed_version >= parsed_minimum


def recommendation_requires_signed_summary(
    *,
    constitution_version: str,
    compatibility: Dict[str, Any] | None = None,
) -> bool:
    compatibility_payload = compatibility if isinstance(compatibility, dict) else {}
    explicit_required = compatibility_payload.get("decision_summary_required")
    if isinstance(explicit_required, bool):
        return explicit_required

    required_fields = compatibility_payload.get("required_recommendation_fields")
    if isinstance(required_fields, list):
        normalized = {
            str(item).strip().lower()
            for item in required_fields
            if str(item).strip()
        }
        if "decision_summary" in normalized:
            return True

    return _version_at_least(
        constitution_version,
        RECOMMENDATION_DECISION_SUMMARY_REQUIRED_MIN_VERSION,
    )


def _validate_decision_summary(
    *,
    package_payload: Dict[str, Any],
    require_decision_summary: bool,
) -> list[str]:
    errors: list[str] = []
    raw_summary = package_payload.get("decision_summary")
    if raw_summary is None:
        if require_decision_summary:
            errors.append("decision_summary is required")
        return errors

    if not isinstance(raw_summary, dict):
        errors.append("decision_summary must be an object")
        return errors

    paragraph = str(raw_summary.get("paragraph") or "").strip()
    if not paragraph:
        errors.append("decision_summary.paragraph is required")
    elif len(paragraph) > RECOMMENDATION_DECISION_SUMMARY_MAX_CHARS:
        errors.append(
            f"decision_summary.paragraph exceeds {RECOMMENDATION_DECISION_SUMMARY_MAX_CHARS} characters"
        )

    claim_refs = _string_list(raw_summary.get("claim_refs"))
    if not claim_refs:
        errors.append("decision_summary.claim_refs is required")
    evidence_ids = {
        str(claim.get("claim_id") or "").strip()
        for claim in (package_payload.get("evidence_ledger") or [])
        if isinstance(claim, dict) and str(claim.get("claim_id") or "").strip()
    }
    for claim_ref in claim_refs:
        if claim_ref not in evidence_ids:
            errors.append(f"decision_summary.claim_refs contains unknown claim_id: {claim_ref}")

    unknown_entries = package_payload.get("unknowns")
    unknowns = list(unknown_entries) if isinstance(unknown_entries, list) else []
    unknown_refs = _string_list(raw_summary.get("unknown_refs"))
    unknown_ids = {
        str(unknown.get("unknown_id") or "").strip()
        for unknown in unknowns
        if isinstance(unknown, dict) and str(unknown.get("unknown_id") or "").strip()
    }
    if unknowns:
        if not unknown_refs:
            errors.append("decision_summary.unknown_refs is required when unknowns exist")
        for unknown_ref in unknown_refs:
            if unknown_ref not in unknown_ids:
                errors.append(f"decision_summary.unknown_refs contains unknown unknown_id: {unknown_ref}")
        lowered_paragraph = paragraph.lower()
        if lowered_paragraph and not any(
            token in lowered_paragraph
            for token in RECOMMENDATION_DECISION_SUMMARY_UNCERTAINTY_HINTS
        ):
            errors.append("decision_summary.paragraph must mention uncertainty when unknowns exist")

    fairness_refs = _string_list(raw_summary.get("fairness_refs"))
    fairness_flags = {
        str(flag).strip()
        for flag in _string_list(package_payload.get("fairness_flags"))
    }
    for fairness_ref in fairness_refs:
        if fairness_ref not in fairness_flags:
            errors.append(f"decision_summary.fairness_refs contains unknown fairness flag: {fairness_ref}")

    if require_decision_summary:
        policy_ref = str(raw_summary.get("policy_ref") or "").strip()
        if not policy_ref:
            errors.append("decision_summary.policy_ref is required")

        summary_source = str(raw_summary.get("summary_source") or "").strip()
        if not summary_source:
            errors.append("decision_summary.summary_source is required")
        elif summary_source not in RECOMMENDATION_DECISION_SUMMARY_ALLOWED_SOURCES:
            errors.append("decision_summary.summary_source is invalid")

        generated_at = str(raw_summary.get("generated_at") or "").strip()
        if not generated_at:
            errors.append("decision_summary.generated_at is required")

    for pattern in RECOMMENDATION_DECISION_SUMMARY_PROHIBITED_PATTERNS:
        if paragraph and pattern.search(paragraph):
            errors.append("decision_summary.paragraph contains prohibited language")
            break

    return errors


def validate_recommendation_package_payload(
    package_payload: Dict[str, Any],
    *,
    require_decision_summary: bool = False,
) -> list[str]:
    errors: list[str] = []

    package_id = str(package_payload.get("package_id") or "").strip()
    if not package_id:
        errors.append("package_id is required")

    stage = str(package_payload.get("stage") or "").strip().upper()
    if not stage:
        errors.append("stage is required")
    elif stage not in RECOMMENDATION_ALLOWED_STAGES:
        errors.append("stage is invalid")

    evidence_ledger = package_payload.get("evidence_ledger")
    if not isinstance(evidence_ledger, list) or not evidence_ledger:
        errors.append("evidence_ledger must include at least one claim")
    else:
        for index, raw_claim in enumerate(evidence_ledger):
            if not isinstance(raw_claim, dict):
                errors.append(f"evidence_ledger[{index}] must be an object")
                continue

            claim_id = str(raw_claim.get("claim_id") or "").strip()
            if not claim_id:
                errors.append(f"evidence_ledger[{index}] missing claim_id")

            citations = raw_claim.get("citations")
            if not isinstance(citations, list) or not any(str(item).strip() for item in citations):
                errors.append(f"evidence_ledger[{index}] requires citations")

    unknowns = package_payload.get("unknowns")
    if not isinstance(unknowns, list) or not unknowns:
        errors.append("unknowns section is required")

    counterfactuals = package_payload.get("counterfactuals")
    if not isinstance(counterfactuals, dict):
        errors.append("counterfactuals section is required")
    else:
        for key in sorted(RECOMMENDATION_REQUIRED_COUNTERFACTUAL_KEYS):
            value = str(counterfactuals.get(key) or "").strip()
            if not value:
                errors.append(f"counterfactuals.{key} is required")

    errors.extend(
        _validate_decision_summary(
            package_payload=package_payload,
            require_decision_summary=require_decision_summary,
        )
    )

    return errors


async def verify_signed_recommendation_envelope(
    *,
    envelope: Dict[str, Any],
    package_payload: Dict[str, Any],
    get_json: GetJson,
) -> tuple[bool, list[str], bytes]:
    errors: list[str] = []
    package_bytes = b""

    raw_package_bytes = str(envelope.get("package_bytes") or "").strip()
    if not raw_package_bytes:
        errors.append("package_bytes is required")
    else:
        try:
            package_bytes = base64.b64decode(raw_package_bytes, validate=True)
        except (ValueError, binascii.Error):
            errors.append("package_bytes must be valid base64")

    canonical_bytes = canonical_json_bytes(package_payload)
    if package_bytes and not hmac.compare_digest(package_bytes, canonical_bytes):
        errors.append("package bytes mismatch with provided package payload")

    digest = str(envelope.get("digest") or "").strip()
    if not digest:
        errors.append("digest is required")
    elif package_bytes:
        computed_digest = sha256_hex(package_bytes)
        if not hmac.compare_digest(computed_digest, digest):
            errors.append("digest mismatch")

    key_id = str(envelope.get("key_id") or "").strip()
    if not key_id:
        errors.append("key_id is required")

    public_key_pem = ""
    if key_id:
        try:
            if CONSTITUTION_KEYS_URL_TEMPLATE:
                key_url = CONSTITUTION_KEYS_URL_TEMPLATE.format(key_id=key_id)
                key_payload = await _get_json_compat(
                    get_json,
                    key_url,
                    include_internal_auth=False,
                )
            else:
                key_payload = _load_public_key_local(key_id)
            public_key_pem = str(
                key_payload.get("public_key_pem")
                or key_payload.get("public_key")
                or ""
            ).strip()
            status = str(key_payload.get("status") or "").upper()
            revoked_at = key_payload.get("revoked_at")
            if status and status not in {"ACTIVE", "VALID"}:
                errors.append("verification key is not active")
            if revoked_at:
                errors.append("verification key is revoked")
        except Exception:
            errors.append("failed to load verification key")

    signature_value = str(envelope.get("signature") or "").strip()
    if not signature_value:
        errors.append("signature is required")

    if public_key_pem and signature_value and package_bytes:
        try:
            key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
            if not isinstance(key, Ed25519PublicKey):
                errors.append("verification key algorithm mismatch")
            else:
                try:
                    signature_bytes = base64.b64decode(signature_value, validate=True)
                except (ValueError, binascii.Error):
                    errors.append("signature must be base64")
                else:
                    try:
                        key.verify(signature_bytes, package_bytes)
                    except Exception:
                        errors.append("signature verification failed")
        except Exception:
            errors.append("invalid verification key format")

    return len(errors) == 0, errors, canonical_bytes


async def constitution_version_for_hash(
    hash_value: str,
    *,
    get_json: GetJson,
) -> tuple[str | None, str | None]:
    cleaned_hash = (hash_value or "").strip()
    if not cleaned_hash:
        return None, None
    try:
        if CONSTITUTION_CURRENT_URL:
            current = await _get_json_compat(
                get_json,
                CONSTITUTION_CURRENT_URL,
                include_internal_auth=False,
            )
        else:
            current = _load_constitution_current_local()
    except Exception:
        return None, None
    current_hash = str(current.get("hash") or "")
    current_version = str(current.get("version") or "")
    if current_hash and hmac.compare_digest(current_hash, cleaned_hash):
        return current_version, current_hash

    if CONSTITUTION_VERSIONS_URL:
        try:
            versions = await _get_json_compat(
                get_json,
                CONSTITUTION_VERSIONS_URL,
                include_internal_auth=False,
            )
        except Exception:
            return None, None
        for item in versions.get("items", []) if isinstance(versions, dict) else []:
            if not isinstance(item, dict):
                continue
            item_hash = str(item.get("hash") or "")
            if item_hash and hmac.compare_digest(item_hash, cleaned_hash):
                return str(item.get("version") or ""), item_hash
    return None, None


async def constitution_compatibility_for_version(
    version: str,
    *,
    get_json: GetJson,
) -> tuple[Dict[str, Any] | None, str | None]:
    cleaned_version = (version or "").strip()
    if not cleaned_version:
        return None, "constitution version is required for compatibility checks"

    base_url = _constitution_base_url()
    if base_url:
        try:
            payload = await _get_json_compat(
                get_json,
                f"{base_url}/constitution/{cleaned_version}/compatibility",
                include_internal_auth=False,
            )
        except Exception:
            return None, f"failed to load constitution compatibility for version {cleaned_version}"

        compatibility = payload.get("compatibility") if isinstance(payload, dict) else None
        if not isinstance(compatibility, dict):
            return None, f"invalid compatibility payload for version {cleaned_version}"
        return compatibility, None

    # Local fallback: load compatibility from artifact directly
    artifact = load_artifact(cleaned_version)
    if artifact is None:
        return None, f"constitution version {cleaned_version} not found locally"
    compatibility = artifact.get("compatibility")
    if not isinstance(compatibility, dict):
        return None, f"invalid compatibility in local artifact for version {cleaned_version}"
    return compatibility, None


def is_sse_version_compatible(
    *,
    sse_version: str,
    compatibility: Dict[str, Any],
) -> bool:
    supported_versions = compatibility.get("supported_sse_versions")
    if not isinstance(supported_versions, list) or not supported_versions:
        return True
    normalized_supported = {
        str(item).strip()
        for item in supported_versions
        if str(item).strip()
    }
    return bool(sse_version and sse_version in normalized_supported)


def _fallback_recommendation_payload(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    screening_result: Dict[str, Any],
) -> Dict[str, Any]:
    action = str(screening_result.get("action") or "ESCALATE").upper()
    score_raw = screening_result.get("score")
    score = float(score_raw) if isinstance(score_raw, (int, float)) else 0.0
    return {
        "package_id": f"pkg-{uuid.uuid4().hex}",
        "job_id": int(job.get("id") or 0),
        "candidate_id": str(candidate.get("candidate_id") or ""),
        "stage": "APPLICATION",
        "decision": action,
        "score_components": {
            "match_score": score,
        },
        "evidence_ledger": [
            {
                "claim_id": "system-trust-fallback",
                "claim_text": "SSE recommendation package was unavailable or failed verification.",
                "claim_type": "SYSTEM",
                "confidence": 0.0,
                "citations": ["orchestrator.pipeline"],
                "supporting_notes": "Decision has been routed to manual review.",
                "counter_evidence": [],
            }
        ],
        "unknowns": [
            {
                "unknown_id": "trust-check-unavailable",
                "description": "Recommendation trust verification did not complete successfully.",
                "resolution_action": "Require manual review before final decision.",
                "decision_impact": "Auto-reject is blocked when trust checks are unavailable.",
            }
        ],
        "counterfactuals": {
            "requirement_removal": "Insufficient trusted evidence to evaluate impact automatically.",
            "learnability_assumption": "Insufficient trusted evidence to evaluate assumption automatically.",
            "role_emphasis_shift": "Insufficient trusted evidence to evaluate shift automatically.",
        },
        "fairness_flags": [],
        "override_hints": ["manual_review_required"],
        "decision_summary": {
            "paragraph": (
                "Decision ESCALATE is untrusted because signed recommendation checks failed. "
                "Unknown verification state requires manual review before any final action."
            ),
            "claim_refs": ["system-trust-fallback"],
            "unknown_refs": ["trust-check-unavailable"],
            "fairness_refs": [],
            "policy_ref": "Constitution verification unavailable",
            "summary_source": "signed_template",
            "generated_at": _utc_now_iso(),
        },
        "created_at": _utc_now_iso(),
    }


def _build_sse_evaluate_payload(
    *,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    screening_id: int,
    screening_result: Dict[str, Any],
    constitution_version: str,
    constitution_hash: str,
) -> Dict[str, Any]:
    requirements = job.get("structured_requirements")
    if not isinstance(requirements, dict) or not requirements:
        requirements = {
            "mandatory_skills": list(job.get("mandatory_skills") or []),
            "preferred_skills": list(job.get("preferred_skills") or []),
        }
    score_raw = screening_result.get("score")
    score = float(score_raw) if isinstance(score_raw, (int, float)) else 0.0
    return {
        "job_package": {
            "job_id": int(job.get("id") or 0),
            "job_family": str(job.get("title") or "general"),
            "stage": "APPLICATION",
            "requirements": requirements,
            "role_success_profile": {
                "mandatory_skills": list(job.get("mandatory_skills") or []),
                "preferred_skills": list(job.get("preferred_skills") or []),
            },
            "created_at": str(job.get("created_at") or _utc_now_iso()),
        },
        "candidate_package": {
            "candidate_id": str(candidate.get("candidate_id") or ""),
            "resume_artifacts": [
                {
                    "source_type": str(candidate.get("source_type") or "text"),
                    "text": str(candidate.get("extracted_text") or ""),
                }
            ],
            "portfolio_links": [],
            "application_metadata": {
                "screening_id": int(screening_id),
                "source": "screening_pipeline",
            },
            "stage_inputs": {
                "match_action": str(screening_result.get("action") or "").upper(),
                "match_score": score,
            },
        },
        "evaluation_context": {
            "constitution_version": constitution_version,
            "constitution_hash": constitution_hash,
            "sse_version": "1.0.0",
            "config_hash": hashlib.sha256(b"default").hexdigest(),
            "feature_flags": {},
            "jurisdiction": "US",
        },
    }


async def evaluate_and_verify_screening_recommendation(
    *,
    screening_id: int,
    job: Dict[str, Any],
    candidate: Dict[str, Any],
    screening_result: Dict[str, Any],
    get_json: GetJson,
    post_json: PostJson,
    post_sse_stream: PostSseStream | None = None,
    stream_event_callback: StreamEventCallback | None = None,
) -> RecommendationVerification:
    deliberation_v2_enabled = _env_bool("DELIBERATION_V2_ENABLED", True)
    deliberation_v2_shadow_mode = _env_bool("DELIBERATION_V2_SHADOW_MODE", False)
    deliberation_v2_enforce = _env_bool("DELIBERATION_V2_ENFORCE_DECISION", True)

    primary_url = SSE_EVALUATE_V2_URL if deliberation_v2_enabled and deliberation_v2_enforce else SSE_EVALUATE_URL
    primary_engine = "v2" if primary_url == SSE_EVALUATE_V2_URL else "v1"
    shadow_url = ""
    shadow_engine = ""
    if deliberation_v2_enabled and deliberation_v2_shadow_mode:
        if primary_url == SSE_EVALUATE_V2_URL:
            shadow_url = SSE_EVALUATE_URL
            shadow_engine = "v1"
        else:
            shadow_url = SSE_EVALUATE_V2_URL
            shadow_engine = "v2"

    errors: list[str] = []
    envelope: Dict[str, Any] = {}
    package_payload: Dict[str, Any] = {}
    constitution_version = ""
    constitution_hash = ""
    shadow_comparison: Dict[str, Any] = {}

    try:
        if CONSTITUTION_CURRENT_URL:
            constitution_current = await _get_json_compat(
                get_json,
                CONSTITUTION_CURRENT_URL,
                include_internal_auth=False,
            )
        else:
            constitution_current = _load_constitution_current_local()
        constitution_hash = str(constitution_current.get("hash") or "")
        constitution_version = str(constitution_current.get("version") or "")
    except Exception as exc:
        errors.append(f"failed to load constitution current version: {exc}")

    evaluate_payload = _build_sse_evaluate_payload(
        screening_id=screening_id,
        job=job,
        candidate=candidate,
        screening_result=screening_result,
        constitution_version=constitution_version,
        constitution_hash=constitution_hash,
    )
    evaluate_payload["deliberation_inputs"] = {
        "screening_id": int(screening_id),
        "mode": "shadow" if shadow_url else "single",
        "primary_engine": primary_engine,
    }

    primary_request_use_internal_auth = primary_engine == "v2"
    try:
        if primary_engine == "v2" and post_sse_stream is not None:
            callback = stream_event_callback or _noop_stream_event_callback
            evaluate_response = await post_sse_stream(
                SSE_EVALUATE_V2_STREAM_URL,
                evaluate_payload,
                on_event=callback,
                include_internal_auth=True,
            )
        else:
            evaluate_response = await _post_json_compat(
                post_json,
                primary_url,
                evaluate_payload,
                include_internal_auth=primary_request_use_internal_auth,
            )
        envelope = dict(evaluate_response.get("envelope") or {})
        package_payload = dict(evaluate_response.get("package") or {})
        if not envelope:
            errors.append("sse evaluate response missing envelope")
        if not package_payload:
            errors.append("sse evaluate response missing package")
    except Exception as exc:
        errors.append(f"sse evaluate failed ({primary_engine}): {exc}")

    trusted = False
    sse_version = ""
    resolved_constitution_version = constitution_version
    resolved_constitution_hash = constitution_hash
    resolved_constitution_compatibility: Dict[str, Any] = {}

    if envelope and package_payload:
        envelope_trusted, verification_errors, _ = await verify_signed_recommendation_envelope(
            envelope=envelope,
            package_payload=package_payload,
            get_json=get_json,
        )
        errors.extend(verification_errors)

        if int(package_payload.get("job_id") or -1) != int(job.get("id") or -1):
            errors.append("job_id mismatch with screening job")
        if str(package_payload.get("candidate_id") or "") != str(candidate.get("candidate_id") or ""):
            errors.append("candidate_id mismatch with screening candidate")
        if str(package_payload.get("decision") or "").upper() not in REVIEW_ALLOWED_ACTIONS:
            errors.append("decision is invalid")

        sse_version = str(envelope.get("sse_version") or "").strip()
        if not sse_version:
            errors.append("sse_version is required")

        resolved_constitution_version, resolved_constitution_hash = await constitution_version_for_hash(
            str(envelope.get("constitution_hash") or ""),
            get_json=get_json,
        )
        if not resolved_constitution_hash:
            errors.append("constitution hash not found in authority")
        elif resolved_constitution_version:
            compatibility, compatibility_error = await constitution_compatibility_for_version(
                resolved_constitution_version,
                get_json=get_json,
            )
            if compatibility_error:
                errors.append(compatibility_error)
            elif not is_sse_version_compatible(
                sse_version=sse_version,
                compatibility=compatibility or {},
            ):
                errors.append(
                    f"sse_version {sse_version} is not allowed by constitution {resolved_constitution_version}"
                )
            else:
                resolved_constitution_compatibility = compatibility or {}

        summary_required = recommendation_requires_signed_summary(
            constitution_version=resolved_constitution_version or constitution_version or "",
            compatibility=resolved_constitution_compatibility,
        )
        errors.extend(
            validate_recommendation_package_payload(
                package_payload,
                require_decision_summary=summary_required,
            )
        )

        trusted = envelope_trusted and not errors

    if shadow_url:
        shadow_comparison = {
            "enabled": True,
            "primary_engine": primary_engine,
            "shadow_engine": shadow_engine,
            "critical_mismatch": False,
            "errors": [],
        }
        try:
            shadow_response = await _post_json_compat(
                post_json,
                shadow_url,
                evaluate_payload,
                include_internal_auth=(shadow_engine == "v2"),
            )
            shadow_package = dict(shadow_response.get("package") or {})
            shadow_comparison["primary_action"] = str(package_payload.get("decision") or "").upper()
            shadow_comparison["shadow_action"] = str(shadow_package.get("decision") or "").upper()
            primary_score = float(package_payload.get("score_components", {}).get("merit_score", 0.0) or 0.0)
            shadow_score = float(shadow_package.get("score_components", {}).get("merit_score", 0.0) or 0.0)
            primary_conf = float(package_payload.get("score_components", {}).get("confidence_score", 0.0) or 0.0)
            shadow_conf = float(shadow_package.get("score_components", {}).get("confidence_score", 0.0) or 0.0)
            shadow_comparison["score_delta"] = round(primary_score - shadow_score, 4)
            shadow_comparison["confidence_delta"] = round(primary_conf - shadow_conf, 4)
            shadow_comparison["critical_mismatch"] = bool(
                shadow_comparison["primary_action"] and shadow_comparison["shadow_action"]
                and shadow_comparison["primary_action"] != shadow_comparison["shadow_action"]
            )
        except Exception as exc:
            shadow_comparison["errors"] = [f"shadow evaluation failed: {exc}"]
            shadow_comparison["critical_mismatch"] = False

    if not package_payload:
        package_payload = _fallback_recommendation_payload(
            job=job,
            candidate=candidate,
            screening_result=screening_result,
        )
    if shadow_comparison:
        package_payload["shadow_comparison"] = dict(shadow_comparison)
        deliberation_v2_payload = package_payload.get("deliberation_v2")
        if isinstance(deliberation_v2_payload, dict):
            deliberation_v2_payload["shadow_comparison"] = dict(shadow_comparison)

    package_id = str(package_payload.get("package_id") or f"pkg-{uuid.uuid4().hex}").strip()
    package_payload["package_id"] = package_id

    verification_status = RECOMMENDATION_STATUS_TRUSTED if trusted else RECOMMENDATION_STATUS_UNTRUSTED
    return RecommendationVerification(
        trusted=trusted,
        verification_status=verification_status,
        errors=list(dict.fromkeys(_string_list(errors))),
        package=package_payload,
        envelope=envelope,
        package_id=package_id,
        constitution_version=str(resolved_constitution_version or constitution_version or "unknown"),
        constitution_hash=str(
            resolved_constitution_hash
            or envelope.get("constitution_hash")
            or constitution_hash
            or ""
        ),
        sse_version=sse_version or str(envelope.get("sse_version") or "unknown"),
        compatibility=resolved_constitution_compatibility or {},
        shadow_comparison=shadow_comparison,
        primary_engine=primary_engine,
        shadow_mode_enabled=bool(shadow_url),
        critical_shadow_mismatch=bool(shadow_comparison.get("critical_mismatch")) if shadow_comparison else False,
    )
