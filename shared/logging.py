import os
import json
import redis
from datetime import datetime, timezone
from datetime import datetime, timezone
import logging

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
try:
    LOG_TTL_SECONDS = int(os.getenv("LOG_TTL_SECONDS", "600"))
except ValueError:
    LOG_TTL_SECONDS = 600
_logger = logging.getLogger(__name__)
r = redis.Redis.from_url(REDIS_URL, decode_responses=True)


def log_event(job_id: str, agent: str, message: str):
    print(f"[LOGGING] {job_id} {agent} {message}")
    log_entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent": agent,
        "message": message,
    }

    safe_job_id = job_id or "unknown"
    key = f"logs:{safe_job_id}"
    try:
        r.rpush(key, json.dumps(log_entry))
        r.expire(key, LOG_TTL_SECONDS)
    except redis.RedisError as exc:
        # Logging must never break request handling in agent services.
        _logger.warning("Redis log write failed for key %s: %s", key, exc)