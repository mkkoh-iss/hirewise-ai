"""Deterministic local harness for browser and HTTP E2E tests."""
from __future__ import annotations

import re
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
import uvicorn

import services.orchestrator.app as orchestrator_app
import services.orchestrator.db as orchestrator_db
from shared.skill_matching import extract_skills_from_text, match_skills, normalize_skill_list


DEFAULT_PREFS = {
    "skills_mandatory": 40,
    "skills_preferred": 20,
    "experience": 20,
    "education": 20,
}

_YEAR_PATTERN = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*\+?\s+years?", re.IGNORECASE)
_MONTH_PATTERN = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s+months?", re.IGNORECASE)
_SINCE_PATTERN = re.compile(r"\bsince\s+(19\d{2}|20\d{2})\b", re.IGNORECASE)
_RANGE_PATTERN = re.compile(r"\b(19\d{2}|20\d{2})\s*[-–]\s*(present|19\d{2}|20\d{2})\b", re.IGNORECASE)
_DEGREE_PATTERN = re.compile(
    r"\b(bachelor|bs\b|b\.s\.|master|ms\b|m\.s\.|phd|doctorate|degree)\b",
    re.IGNORECASE,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return int(sock.getsockname()[1])


def _candidate_years_from_text(text: str) -> float:
    source = str(text or "")
    years: list[float] = []
    years.extend(float(match.group(1)) for match in _YEAR_PATTERN.finditer(source))
    years.extend(float(match.group(1)) / 12.0 for match in _MONTH_PATTERN.finditer(source))

    current_year = datetime.now(timezone.utc).year
    for match in _SINCE_PATTERN.finditer(source):
        start_year = int(match.group(1))
        if 1900 <= start_year <= current_year:
            years.append(max(0.0, float(current_year - start_year)))

    for match in _RANGE_PATTERN.finditer(source):
        start_year = int(match.group(1))
        raw_end = match.group(2).lower()
        end_year = current_year if raw_end == "present" else int(raw_end)
        if 1900 <= start_year <= end_year <= current_year:
            years.append(max(0.0, float(end_year - start_year)))

    return max(years, default=0.0)


def _required_years(job: dict[str, Any]) -> float:
    title = str(job.get("title") or "")
    description = str(job.get("description") or "")
    combined = f"{title} {description}".lower()
    explicit_years = [float(match.group(1)) for match in _YEAR_PATTERN.finditer(combined)]
    if explicit_years:
        return max(explicit_years)
    if any(keyword in combined for keyword in ("principal", "staff", "lead")):
        return 6.0
    if "senior" in combined:
        return 4.0
    return 2.0


def _expand_requirement_skills(values: list[str], description: str) -> list[str]:
    expanded: list[str] = []
    for value in values:
        expanded.extend(extract_skills_from_text(str(value or "")))
    if description:
        expanded.extend(extract_skills_from_text(description))
    return normalize_skill_list(expanded)


def _has_degree(text: str) -> bool:
    return bool(_DEGREE_PATTERN.search(str(text or "")))


def _build_screening_result(
    screening_id: int,
    *,
    job: dict[str, Any],
    candidate: dict[str, Any],
    prefs: dict[str, int],
) -> dict[str, Any]:
    resume_text = str(candidate.get("extracted_text") or "")
    mandatory_skills = _expand_requirement_skills(
        list(job.get("mandatory_skills") or []),
        str(job.get("description") or ""),
    )
    preferred_skills = _expand_requirement_skills(
        list(job.get("preferred_skills") or []),
        "",
    )
    candidate_skills = normalize_skill_list(extract_skills_from_text(resume_text))
    mandatory_match = match_skills(requirements=mandatory_skills, candidate_skills=candidate_skills)
    preferred_match = match_skills(requirements=preferred_skills, candidate_skills=candidate_skills)

    candidate_years = _candidate_years_from_text(resume_text)
    required_years = _required_years(job)
    experience_ratio = min(candidate_years / required_years, 1.0) if required_years > 0 else 1.0
    education_ratio = 1.0 if _has_degree(resume_text) else 0.0
    mandatory_ratio = float(mandatory_match["normalized_score"])
    # Jobs without preferred skills should not hand out a free score boost.
    preferred_ratio = float(preferred_match["normalized_score"]) if preferred_skills else 0.0

    total_score = round(
        (prefs["skills_mandatory"] * mandatory_ratio)
        + (prefs["skills_preferred"] * preferred_ratio)
        + (prefs["experience"] * experience_ratio)
        + (prefs["education"] * education_ratio),
        2,
    )

    if mandatory_ratio < 0.5:
        decision = "REJECT"
        verifier_status = "VERIFIED"
        explanation = "Candidate misses too many mandatory skills for an automated pass."
    elif mandatory_ratio >= 0.95 and total_score >= 85:
        decision = "ACCEPT"
        verifier_status = "VERIFIED"
        explanation = "Candidate strongly matches the role with sufficient evidence."
    elif mandatory_ratio >= 0.75 and prefs["skills_mandatory"] >= 90 and total_score >= 75:
        decision = "ACCEPT"
        verifier_status = "VERIFIED"
        explanation = "Updated weighting favors the strong mandatory-skill alignment."
    elif total_score >= 60:
        decision = "ESCALATE"
        verifier_status = "REVIEW_REQUIRED"
        explanation = "Candidate is borderline and should be reviewed manually."
    else:
        decision = "REJECT"
        verifier_status = "VERIFIED"
        explanation = "Candidate evidence is insufficient for the required role criteria."

    confidence = round(min(0.99, max(0.35, total_score / 100.0)), 2)
    fairness_flags: list[str] = []

    return {
        "screening_result": {
            "action": decision,
            "should_escalate": decision == "ESCALATE",
            "score": total_score,
            "confidence": confidence,
            "explanation": explanation,
            "reasoning_trace": {
                "resume_analysis": {
                    "candidate_profile": {
                        "candidate_id": candidate["candidate_id"],
                        "skills": candidate_skills,
                        "experience_years": candidate_years,
                    }
                },
                "matching": {
                    "matching_score": {
                        "score": total_score,
                        "reasoning": explanation,
                        "score_components": {
                            "skills_mandatory": {
                                "score": round(prefs["skills_mandatory"] * mandatory_ratio, 2),
                                "weight": prefs["skills_mandatory"],
                            },
                            "skills_preferred": {
                                "score": round(prefs["skills_preferred"] * preferred_ratio, 2),
                                "weight": prefs["skills_preferred"],
                            },
                            "experience": {
                                "score": round(prefs["experience"] * experience_ratio, 2),
                                "weight": prefs["experience"],
                            },
                            "education": {
                                "score": round(prefs["education"] * education_ratio, 2),
                                "weight": prefs["education"],
                            },
                        },
                        "missing_skills": {
                            "mandatory": list(mandatory_match["missing"]),
                            "preferred": list(preferred_match["missing"]),
                        },
                        "matched_skills": {
                            "mandatory": list(mandatory_match["exact_matches"]),
                            "preferred": list(preferred_match["exact_matches"]),
                        },
                    }
                },
                "fairness_review": {
                    "fairness_audit": {
                        "recommendation": decision,
                        "flags": fairness_flags,
                        "bias_detected": False,
                    }
                },
                "escalation_decision": {
                    "decision": decision,
                    "reason": "INLINE_E2E_HARNESS",
                },
                "verifier_audit": {
                    "status": verifier_status,
                    "trusted": decision != "ESCALATE",
                    "package_id": f"pkg-{screening_id}",
                },
            },
        }
    }


async def _stub_post_json(url: str, payload: dict[str, Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
    if url != orchestrator_app.JOB_REQUIREMENT_URL:
        raise AssertionError(f"Unexpected downstream call in E2E harness: {url}")

    mandatory_skills = normalize_skill_list(payload.get("mandatory_skills") or [])
    preferred_skills = normalize_skill_list(payload.get("preferred_skills") or [])
    extracted_skills = extract_skills_from_text(str(payload.get("description") or ""))

    return {
        "structured_job_requirements": {
            "position": str(payload.get("title") or "").strip(),
            "mandatory_skills": mandatory_skills,
            "preferred_skills": preferred_skills,
            "skills_detected_from_description": extracted_skills,
            "experience_level": "senior"
            if "senior" in str(payload.get("title") or "").lower()
            else "standard",
        },
        "review": {"status": "ok"},
        "analysis_runtime": {"status": "ok"},
    }


@dataclass
class _PrefsResponse:
    payload: dict[str, int]
    status_code: int = 200

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    def json(self) -> dict[str, int]:
        return dict(self.payload)


class _PrefsAsyncClient:
    def __init__(self, prefs: dict[str, int], expected_token: str) -> None:
        self._prefs = prefs
        self._expected_token = expected_token

    async def __aenter__(self) -> _PrefsAsyncClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False

    def _assert_internal_headers(self, headers: dict[str, str] | None) -> None:
        provided = (headers or {}).get("X-Internal-Service-Token", "")
        assert provided == self._expected_token, "Prefs proxy must forward the internal auth token"

    async def get(self, url: str, headers: dict[str, str] | None = None) -> _PrefsResponse:
        self._assert_internal_headers(headers)
        assert url == orchestrator_app.MATCHING_PREFS_URL
        return _PrefsResponse(dict(self._prefs))

    async def post(
        self,
        url: str,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> _PrefsResponse:
        self._assert_internal_headers(headers)
        assert url == orchestrator_app.MATCHING_PREFS_URL
        payload = json or {}
        self._prefs.update(
            {
                "skills_mandatory": int(payload.get("skills_mandatory", self._prefs["skills_mandatory"])),
                "skills_preferred": int(payload.get("skills_preferred", self._prefs["skills_preferred"])),
                "experience": int(payload.get("experience", self._prefs["experience"])),
                "education": int(payload.get("education", self._prefs["education"])),
            }
        )
        return _PrefsResponse(dict(self._prefs))


class _InlineQueue:
    def __init__(self, prefs: dict[str, int]) -> None:
        self._prefs = prefs

    def enqueue(self, _task: Any, screening_id: int, _log_id: str | None) -> object:
        screening = orchestrator_db.get_screening_job(int(screening_id), include_result=False)
        assert screening is not None, f"Missing screening #{screening_id}"
        job = orchestrator_db.get_job(int(screening["job_id"]))
        candidate = orchestrator_db.get_candidate(str(screening["candidate_id"]))
        assert job is not None, f"Missing job #{screening['job_id']}"
        assert candidate is not None, f"Missing candidate {screening['candidate_id']}"

        trace_id = f"inline-e2e-{uuid.uuid4().hex[:12]}"
        orchestrator_db.set_screening_job_running(int(screening_id), trace_id)
        result = _build_screening_result(int(screening_id), job=job, candidate=candidate, prefs=self._prefs)
        orchestrator_db.set_screening_job_result(int(screening_id), result, trace_id)
        return type("InlineJob", (), {"id": trace_id})()


@pytest.fixture(scope="session", autouse=True)
def local_orchestrator_server() -> None:
    temp_dir = TemporaryDirectory(prefix="hirewise-e2e-")
    db_path = Path(temp_dir.name) / "orchestrator-e2e.sqlite3"
    prefs = dict(DEFAULT_PREFS)
    internal_token = "e2e-internal-service-token-0123456789"
    monkeypatch = pytest.MonkeyPatch()
    server: uvicorn.Server | None = None
    server_thread: threading.Thread | None = None

    try:
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"

        monkeypatch.setenv("ORCHESTRATOR_URL", base_url)
        monkeypatch.setenv("APP_ENV", "test")
        monkeypatch.setenv("INTERNAL_SERVICE_AUTH_TOKEN", internal_token)

        monkeypatch.setattr(orchestrator_db, "DB_PATH", db_path)
        monkeypatch.setattr(orchestrator_app, "APP_ENV", "test")
        monkeypatch.setattr(orchestrator_app, "LOGINLESS_MODE_ENABLED", True)
        monkeypatch.setattr(orchestrator_app, "ACCOUNT_AUTH_ENABLED", False)
        monkeypatch.setattr(orchestrator_app, "API_AUTH_ENABLED", False)
        monkeypatch.setattr(orchestrator_app, "API_AUTH_KEY", "")
        monkeypatch.setattr(orchestrator_app, "UI_AUTH_ENABLED", False)
        monkeypatch.setattr(orchestrator_app, "UI_ACCOUNT_AUTH_ENABLED", False)
        monkeypatch.setattr(orchestrator_app, "SECURITY_STRICT_MODE", False)
        monkeypatch.setattr(orchestrator_app, "ALLOW_LOOPBACK_SENSITIVE_ACCESS", True)
        monkeypatch.setattr(orchestrator_app, "INTERNAL_TOKEN", internal_token)
        monkeypatch.setattr(orchestrator_app, "post_json", _stub_post_json)
        monkeypatch.setattr(orchestrator_app, "httpx", type("StubHttpx", (), {"AsyncClient": lambda *args, **kwargs: _PrefsAsyncClient(prefs, internal_token)}))
        monkeypatch.setattr(orchestrator_app, "get_queue", lambda: _InlineQueue(prefs))
        monkeypatch.setattr(orchestrator_app, "get_queue_length", lambda: 0)
        monkeypatch.setattr(orchestrator_app, "get_queue_name", lambda: "inline-test-queue")

        config = uvicorn.Config(
            orchestrator_app.app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            lifespan="on",
        )
        server = uvicorn.Server(config)
        server_thread = threading.Thread(target=server.run, daemon=True)
        server_thread.start()

        deadline = time.time() + 20.0
        last_error: Exception | None = None
        import httpx

        while time.time() < deadline:
            if server.started:
                try:
                    with httpx.Client(timeout=2.0) as client:
                        response = client.get(f"{base_url}/health")
                    if response.status_code == 200:
                        break
                except Exception as exc:  # pragma: no cover - startup race
                    last_error = exc
            time.sleep(0.1)
        else:  # pragma: no cover - startup failure
            raise AssertionError(f"Local orchestrator test server failed to start: {last_error}")

        yield
    finally:
        if server is not None:
            server.should_exit = True
        if server_thread is not None:
            server_thread.join(timeout=10.0)
        monkeypatch.undo()
        temp_dir.cleanup()
