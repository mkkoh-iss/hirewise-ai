"""Screening Service Engine (SSE)."""
from __future__ import annotations

import base64
import ipaddress
import json
import socket
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import FastAPI, HTTPException

from shared.canonical import canonical_dumps, digest_sha256_hex
from shared.crypto import ensure_keypair, load_private_key, sign_bytes
from shared.db import archive_signed_envelope, append_audit_event, init_db, utc_now_iso
from shared.schemas import (
    AuditEvent,
    EvaluateRequest,
    ReplayRequest,
    SignedRecommendationEnvelope,
    ValidateLinksRequest,
    VerifyClaimsRequest,
)
from services.constitution_api.storage import PRIVATE_KEY_PATH, PUBLIC_KEY_PATH, ensure_db_projection, load_artifact
from services.sse.deliberation import build_recommendation
from services.sse.validators import validate_recommendation_package


app = FastAPI(title="HireWise SSE")
SSE_VERSION = "1.0.0"
KEY_ID = "sse-ed25519-v1"


def _is_public_host(hostname: str) -> bool:
    normalized = str(hostname or "").strip().lower().rstrip(".")
    if not normalized or normalized == "localhost":
        return False
    try:
        infos = socket.getaddrinfo(normalized, None)
    except socket.gaierror:
        return False
    except Exception:
        return False
    if not infos:
        return False
    for info in infos:
        sockaddr = info[4] if len(info) >= 5 else ()
        ip_text = sockaddr[0] if isinstance(sockaddr, tuple) and sockaddr else ""
        try:
            ip_obj = ipaddress.ip_address(ip_text)
        except ValueError:
            return False
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            return False
    return True


def _is_safe_public_http_url(raw_url: str) -> bool:
    parsed = urlsplit(raw_url)
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    hostname = str(parsed.hostname or "").strip().lower().rstrip(".")
    if hostname == "localhost":
        return True
    return _is_public_host(hostname)


def _safe_fetch_status(url: str, *, timeout: float = 3.0, max_redirects: int = 3) -> tuple[int, str]:
    current = str(url)
    for _ in range(max_redirects + 1):
        if not _is_safe_public_http_url(current):
            return 0, "UNSAFE_TARGET"
        try:
            response = httpx.get(current, timeout=timeout, follow_redirects=False)
        except Exception:
            return 0, "LINK_UNREACHABLE"

        status_code = int(response.status_code)
        if 300 <= status_code < 400:
            location = str(response.headers.get("location") or "").strip()
            if not location:
                return status_code, "LINK_REDIRECT_INVALID"
            current = urljoin(current, location)
            continue
        if status_code < 400:
            return status_code, ""
        return status_code, "LINK_UNREACHABLE"
    return 0, "TOO_MANY_REDIRECTS"


@app.on_event("startup")
def startup() -> None:
    init_db()
    ensure_db_projection()
    ensure_keypair(PRIVATE_KEY_PATH, PUBLIC_KEY_PATH)


def _build_signed_envelope(request: EvaluateRequest) -> tuple[SignedRecommendationEnvelope, dict]:
    artifact = load_artifact(request.evaluation_context.constitution_version)
    if artifact is None:
        raise HTTPException(status_code=404, detail={"error_code": "CONSTITUTION_NOT_FOUND", "message": "Constitution version not found"})

    artifact_hash = digest_sha256_hex(canonical_dumps(artifact).encode("utf-8"))
    if artifact_hash != request.evaluation_context.constitution_hash:
        raise HTTPException(status_code=409, detail={"error_code": "CONSTITUTION_HASH_MISMATCH", "message": "Constitution hash mismatch"})

    recommendation = build_recommendation(
        job_package=request.job_package,
        candidate_package=request.candidate_package,
        constitution_hash=artifact_hash,
        policy=dict(artifact.get("policy") or {}),
    )

    is_valid, violations = validate_recommendation_package(
        recommendation,
        prohibited_terms=list((artifact.get("policy") or {}).get("prohibited_language", [])),
    )
    if not is_valid:
        raise HTTPException(
            status_code=422,
            detail={
                "error_code": "CONSTITUTION_VALIDATION_FAILED",
                "message": "Recommendation package failed constitutional validation",
                "violations": violations,
            },
        )

    package_payload = recommendation.model_dump(mode="json")
    package_bytes = canonical_dumps(package_payload).encode("utf-8")
    package_b64 = base64.b64encode(package_bytes).decode("ascii")
    digest = digest_sha256_hex(package_bytes)

    private_key = load_private_key(PRIVATE_KEY_PATH)
    signature = sign_bytes(private_key, package_bytes)

    envelope = SignedRecommendationEnvelope(
        package_bytes=package_b64,
        sse_version=SSE_VERSION,
        constitution_hash=artifact_hash,
        signature=signature,
        key_id=KEY_ID,
        digest=digest,
    )
    return envelope, package_payload


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "sse"}


@app.post("/sse/evaluate")
def sse_evaluate(request: EvaluateRequest) -> dict:
    envelope, package_payload = _build_signed_envelope(request)
    archive_signed_envelope(
        package_id=package_payload["package_id"],
        digest=envelope.digest,
        key_id=envelope.key_id,
        constitution_hash=envelope.constitution_hash,
        envelope=envelope.model_dump(mode="json"),
    )

    audit_event = append_audit_event(
        AuditEvent(
            event_id=f"evt-{uuid.uuid4().hex[:16]}",
            timestamp=utc_now_iso(),
            actor_type="SYSTEM",
            actor_id="sse",
            job_id=int(package_payload["job_id"]),
            candidate_id=str(package_payload["candidate_id"]),
            event_type="SSE_EVALUATE",
            payload_digest="0" * 64,
            prev_hash="",
            hash="",
        ),
        payload={"envelope": envelope.model_dump(mode="json"), "package": package_payload},
    )

    return {
        "envelope": envelope.model_dump(mode="json"),
        "package": package_payload,
        "audit_event": audit_event.model_dump(mode="json"),
    }


@app.post("/sse/replay")
def sse_replay(request: ReplayRequest) -> dict:
    evaluate_request = EvaluateRequest(
        job_package=request.job_package,
        candidate_package=request.candidate_package,
        evaluation_context=request.evaluation_context,
    )
    replay_envelope, package_payload = _build_signed_envelope(evaluate_request)

    diff: dict[str, bool | str] = {"matches_expected": True}
    if request.expected_envelope is not None:
        expected = request.expected_envelope
        if expected.digest != replay_envelope.digest:
            diff["matches_expected"] = False
            diff["digest"] = f"expected={expected.digest} actual={replay_envelope.digest}"
        if expected.signature != replay_envelope.signature:
            diff["matches_expected"] = False
            diff["signature"] = "signature mismatch"

    return {
        "replay_envelope": replay_envelope.model_dump(mode="json"),
        "package": package_payload,
        "diff": diff,
        "replay_key": {
            "input_digest": digest_sha256_hex(
                canonical_dumps(
                    {
                        "job": request.job_package.model_dump(mode="json"),
                        "candidate": request.candidate_package.model_dump(mode="json"),
                    }
                ).encode("utf-8")
            ),
            "constitution_hash": request.evaluation_context.constitution_hash,
            "sse_version": request.evaluation_context.sse_version,
            "config_hash": request.evaluation_context.config_hash,
        },
    }


@app.post("/sse/verify-claims")
def sse_verify_claims(request: VerifyClaimsRequest) -> dict:
    flags: list[dict[str, str]] = []
    for claim in request.claims:
        text_lc = claim.claim_text.lower()
        if "%" in text_lc and not claim.citations:
            flags.append({"claim_id": claim.claim_id, "flag": "metric_without_citation"})
        if claim.confidence > 0.95 and not claim.counter_evidence:
            flags.append({"claim_id": claim.claim_id, "flag": "overconfidence_without_counterevidence"})
        if "years" in text_lc and "-" in text_lc and not claim.citations:
            flags.append({"claim_id": claim.claim_id, "flag": "timeline_claim_needs_citation"})
    return {
        "flags": flags,
        "suggested_checks": [
            "validate timeline claims against explicit date ranges",
            "require citations for quantitative assertions",
            "escalate unresolved high-confidence claims",
        ],
    }


@app.post("/sse/validate-links")
def sse_validate_links(request: ValidateLinksRequest) -> dict:
    results: list[dict[str, str | int | bool]] = []
    for link in request.links:
        cleaned = str(link).strip()
        if not cleaned:
            continue
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            results.append(
                {
                    "link": cleaned,
                    "healthy": False,
                    "status_code": 0,
                    "ownership_plausible": False,
                    "unknown_marker": "INVALID_SCHEME",
                }
            )
            continue

        if not _is_safe_public_http_url(cleaned):
            results.append(
                {
                    "link": cleaned,
                    "healthy": False,
                    "status_code": 0,
                    "ownership_plausible": False,
                    "unknown_marker": "UNSAFE_TARGET",
                }
            )
            continue

        try:
            status_code, error_marker = _safe_fetch_status(cleaned)
            healthy = status_code > 0 and status_code < 400 and not error_marker
            results.append(
                {
                    "link": cleaned,
                    "healthy": healthy,
                    "status_code": int(status_code),
                    "ownership_plausible": "." in cleaned,
                    "unknown_marker": "" if healthy else error_marker or "LINK_UNREACHABLE",
                }
            )
        except Exception:
            results.append(
                {
                    "link": cleaned,
                    "healthy": False,
                    "status_code": 0,
                    "ownership_plausible": "." in cleaned,
                    "unknown_marker": "LINK_UNREACHABLE",
                }
            )

    return {"items": results, "validated_at": datetime.now(timezone.utc).isoformat()}
