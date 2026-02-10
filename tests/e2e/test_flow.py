"""End-to-end flow tests against running services."""
from __future__ import annotations

import os
import time
import uuid

import httpx
import pytest


@pytest.mark.e2e
def test_end_to_end_flow():
    if os.getenv("RUN_E2E") != "1":
        pytest.skip("RUN_E2E not enabled")

    base_url = os.getenv("ORCHESTRATOR_URL", "http://localhost:8000").rstrip("/")
    candidate_id = f"e2e_{uuid.uuid4().hex[:8]}"

    with httpx.Client(timeout=30.0) as client:
        job_resp = client.post(
            f"{base_url}/api/jobs",
            json={
                "title": "E2E Python Developer",
                "description": "Must have Python and Docker.",
                "mandatory_skills": ["Python"],
                "preferred_skills": ["Docker"],
            },
        )
        assert job_resp.status_code == 200
        job_id = job_resp.json()["id"]

        cand_resp = client.post(
            f"{base_url}/api/candidates",
            data={"candidate_id": candidate_id, "resume_text": "Python developer with Docker"},
        )
        assert cand_resp.status_code == 200

        screening_resp = client.post(
            f"{base_url}/api/screenings",
            json={"job_id": job_id, "candidate_id": candidate_id},
        )
        assert screening_resp.status_code == 200
        screening_id = screening_resp.json()["id"]

        deadline = time.time() + 60
        status_payload = None
        while time.time() < deadline:
            status_resp = client.get(f"{base_url}/api/screenings/{screening_id}?include_result=1")
            assert status_resp.status_code == 200
            status_payload = status_resp.json()
            if status_payload["status"] in {"SUCCEEDED", "FAILED"}:
                break
            time.sleep(2)

        assert status_payload is not None
        assert status_payload["status"] == "SUCCEEDED"
        result = status_payload["result"]["screening_result"]
        assert result["action"] in {"ACCEPT", "REJECT", "ESCALATE"}
        assert result["explanation"]
        assert "reasoning_trace" in result

        jobs = client.get(f"{base_url}/api/jobs")
        assert jobs.status_code == 200
        assert any(job["id"] == job_id for job in jobs.json()["items"])

        candidates = client.get(f"{base_url}/api/candidates")
        assert candidates.status_code == 200
        assert any(cand["candidate_id"] == candidate_id for cand in candidates.json()["items"])
