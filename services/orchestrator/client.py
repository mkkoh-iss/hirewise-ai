"""HTTP client for agent services."""
from __future__ import annotations

import os
from typing import Dict, Any
import httpx


def _service_url(env_key: str, default: str) -> str:
    return os.getenv(env_key, default)


JOB_REQUIREMENT_URL = _service_url("JOB_REQUIREMENT_URL", "http://localhost:8001/run")
RESUME_ANALYSIS_URL = _service_url("RESUME_ANALYSIS_URL", "http://localhost:8002/run")
MATCHING_URL = _service_url("MATCHING_URL", "http://localhost:8003/run")
FAIRNESS_URL = _service_url("FAIRNESS_URL", "http://localhost:8004/run")
EXPLANATION_URL = _service_url("EXPLANATION_URL", "http://localhost:8005/run")
ESCALATION_URL = _service_url("ESCALATION_URL", "http://localhost:8006/run")


async def post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        return response.json()
