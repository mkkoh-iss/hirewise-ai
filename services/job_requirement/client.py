"""Orchestrator (LangGraph) client stub for state interactions."""
from typing import Dict, Any
import logging

logger = logging.getLogger(__name__)


class OrchestratorClient:
    """Lightweight client to push structured output into the orchestrator/state machine.

    This is intentionally simple and can be expanded to use HTTP, gRPC or direct SDK calls.
    """

    def __init__(self, base_url: str = "http://orchestrator:8000"):
        self.base_url = base_url

    def publish_structured_jd(self, job_id: str, payload: Dict[str, Any]) -> bool:
        """Publish the structured job requirements to the orchestrator.

        Currently a stub that logs the payload. Replace with real HTTP call in production.
        """
        logger.info("Publishing structured JD to orchestrator: %s -> %s", job_id, payload)
        # TODO: implement HTTP client to post to orchestrator endpoint
        return True
