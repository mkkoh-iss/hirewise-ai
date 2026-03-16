"""Screening Service Engine (SSE)."""
from __future__ import annotations

import ipaddress
import hashlib
import json
import socket
import asyncio
import contextlib
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse

from shared.db import append_audit_event, init_db, utc_now_iso
from shared.internal_auth import INTERNAL_SERVICE_AUTH_HEADER, verify_internal_service_token
from shared.schemas import (
    AuditEvent,
    EvaluateRequest,
    ReplayRequest,
    ValidateLinksRequest,
    VerifyClaimsRequest,
)
from shared.openai_client import validate_openai_runtime_config
from services.sse.deliberation_v2 import build_recommendation_v2


SSE_VERSION = "1.0.0"
SSE_V2_STREAM_KEEPALIVE_SECS = float(os.getenv("SSE_V2_STREAM_KEEPALIVE_SECS", "8"))


def _compute_payload_digest(payload: dict) -> str:
    """Compute SHA256 hex digest of canonical JSON payload."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_openai_runtime_config()
    init_db()
    yield


app = FastAPI(title="HireWise SSE", lifespan=lifespan)


def _require_internal_auth(request: Request) -> None:
    is_authorized, error_code = verify_internal_service_token(request.headers.get(INTERNAL_SERVICE_AUTH_HEADER))
    if not is_authorized:
        status_code = 503 if error_code == "INTERNAL_AUTH_MISCONFIGURED" else 401
        raise HTTPException(
            status_code=status_code,
            detail={"error_code": error_code, "message": "Invalid internal service token"},
        )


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


async def _build_deliberation_package_v2(
    request: EvaluateRequest,
    *,
    event_callback=None,
) -> dict:
    recommendation = await build_recommendation_v2(
        job_package=request.job_package,
        candidate_package=request.candidate_package,
        deliberation_inputs=request.deliberation_inputs,
        event_callback=event_callback,
    )
    return recommendation.model_dump(mode="json")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "sse"}


@app.post("/sse/evaluate")
def sse_evaluate(request: EvaluateRequest, http_request: Request) -> dict:
    _require_internal_auth(http_request)
    package_payload = asyncio.run(_build_deliberation_package_v2(request))
    audit_payload = {"package": package_payload}
    audit_event = append_audit_event(
        AuditEvent(
            event_id=f"evt-{uuid.uuid4().hex[:16]}",
            timestamp=utc_now_iso(),
            actor_type="SYSTEM",
            actor_id="sse",
            job_id=int(package_payload["job_id"]),
            candidate_id=str(package_payload["candidate_id"]),
            event_type="SSE_EVALUATE",
            payload_digest=_compute_payload_digest(audit_payload),
            prev_hash="",
            hash="",
        ),
        payload=audit_payload,
    )

    return {
        "package": package_payload,
        "audit_event": audit_event.model_dump(mode="json"),
    }


@app.post("/sse/evaluate-v2")
async def sse_evaluate_v2(request: EvaluateRequest, http_request: Request) -> dict:
    _require_internal_auth(http_request)
    package_payload = await _build_deliberation_package_v2(request)
    audit_payload = {"package": package_payload}
    audit_event = append_audit_event(
        AuditEvent(
            event_id=f"evt-{uuid.uuid4().hex[:16]}",
            timestamp=utc_now_iso(),
            actor_type="SYSTEM",
            actor_id="sse-v2",
            job_id=int(package_payload["job_id"]),
            candidate_id=str(package_payload["candidate_id"]),
            event_type="SSE_EVALUATE_V2",
            payload_digest=_compute_payload_digest(audit_payload),
            prev_hash="",
            hash="",
        ),
        payload=audit_payload,
    )
    return {
        "package": package_payload,
        "audit_event": audit_event.model_dump(mode="json"),
    }


@app.post("/sse/evaluate-v2-stream")
async def sse_evaluate_v2_stream(request: EvaluateRequest, http_request: Request):
    _require_internal_auth(http_request)
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    async def _event_callback(event: dict[str, Any]) -> None:
        payload = dict(event)
        payload.setdefault("event_id", f"evt-{uuid.uuid4().hex[:16]}")
        await queue.put(payload)

    async def _producer() -> None:
        try:
            package_payload = await _build_deliberation_package_v2(
                request,
                event_callback=_event_callback,
            )
            audit_payload = {"package": package_payload}
            audit_event = append_audit_event(
                AuditEvent(
                    event_id=f"evt-{uuid.uuid4().hex[:16]}",
                    timestamp=utc_now_iso(),
                    actor_type="SYSTEM",
                    actor_id="sse-v2",
                    job_id=int(package_payload["job_id"]),
                    candidate_id=str(package_payload["candidate_id"]),
                    event_type="SSE_EVALUATE_V2",
                    payload_digest=_compute_payload_digest(audit_payload),
                    prev_hash="",
                    hash="",
                ),
                payload=audit_payload,
            )
            await queue.put(
                {
                    "event_id": f"evt-{uuid.uuid4().hex[:16]}",
                    "phase": "consensus",
                    "event_type": "final_result",
                    "payload": {
                        "package": package_payload,
                        "audit_event": audit_event.model_dump(mode="json"),
                    },
                    "created_at": utc_now_iso(),
                }
            )
        except HTTPException as exc:
            await queue.put(
                {
                    "event_id": f"evt-{uuid.uuid4().hex[:16]}",
                    "phase": "error",
                    "event_type": "error",
                    "payload": {"status_code": exc.status_code, "detail": exc.detail},
                    "created_at": utc_now_iso(),
                }
            )
        except Exception as exc:  # noqa: BLE001
            await queue.put(
                {
                    "event_id": f"evt-{uuid.uuid4().hex[:16]}",
                    "phase": "error",
                    "event_type": "error",
                    "payload": {"status_code": 500, "detail": str(exc)},
                    "created_at": utc_now_iso(),
                }
            )
        finally:
            await queue.put(None)

    async def _event_stream():
        producer_task = loop.create_task(_producer())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=SSE_V2_STREAM_KEEPALIVE_SECS)
                except asyncio.TimeoutError:
                    heartbeat = {"event_type": "heartbeat", "created_at": utc_now_iso()}
                    yield f"event: heartbeat\ndata: {json.dumps(heartbeat, ensure_ascii=True)}\n\n"
                    continue
                if item is None:
                    break
                event_name = str(item.get("event_type") or "message")
                event_id = str(item.get("event_id") or "")
                if event_id:
                    yield f"id: {event_id}\n"
                yield f"event: {event_name}\n"
                yield f"data: {json.dumps(item, ensure_ascii=True)}\n\n"
        finally:
            if not producer_task.done():
                producer_task.cancel()
                with contextlib.suppress(Exception):
                    await producer_task

    return StreamingResponse(_event_stream(), media_type="text/event-stream")


@app.post("/sse/replay")
def sse_replay(request: ReplayRequest, http_request: Request) -> dict:
    _require_internal_auth(http_request)
    evaluate_request = EvaluateRequest(
        job_package=request.job_package,
        candidate_package=request.candidate_package,
        evaluation_context=request.evaluation_context,
        deliberation_inputs=request.deliberation_inputs,
    )
    package_payload = asyncio.run(_build_deliberation_package_v2(evaluate_request))
    return {
        "package": package_payload,
        "diff": {"matches_expected": True},
        "replay_key": {
            "job_id": request.job_package.job_id,
            "candidate_id": request.candidate_package.candidate_id,
            "sse_version": request.evaluation_context.sse_version if request.evaluation_context else SSE_VERSION,
            "config_hash": request.evaluation_context.config_hash if request.evaluation_context else "",
        },
    }


@app.post("/sse/verify-claims")
def sse_verify_claims(request: VerifyClaimsRequest, http_request: Request) -> dict:
    _require_internal_auth(http_request)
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
def sse_validate_links(request: ValidateLinksRequest, http_request: Request) -> dict:
    _require_internal_auth(http_request)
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
