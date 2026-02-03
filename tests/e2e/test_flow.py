"""End-to-end flow tests against running services."""
from __future__ import annotations

import os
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

        match_resp = client.post(
            f"{base_url}/api/matches",
            json={"job_id": job_id, "candidate_id": candidate_id},
        )
        assert match_resp.status_code == 200
        payload = match_resp.json()
        assert "screening_result" in payload
        assert payload["screening_result"]["action"] in {"ACCEPT", "REJECT", "ESCALATE"}
        assert payload["screening_result"]["explanation"]
        assert "reasoning_trace" in payload["screening_result"]

        jobs = client.get(f"{base_url}/api/jobs")
        assert jobs.status_code == 200
        assert any(job["id"] == job_id for job in jobs.json())

        candidates = client.get(f"{base_url}/api/candidates")
        assert candidates.status_code == 200
        assert any(cand["candidate_id"] == candidate_id for cand in candidates.json())
