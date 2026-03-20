import os
import json
import redis
from datetime import datetime, timezone

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
r = redis.Redis.from_url(REDIS_URL, decode_responses=True)


def log_event(job_id: str, agent: str, message: str):
    print(f"[LOGGING] {job_id} {agent} {message}") 
    log_entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent": agent,
        "message": message,
    }

    key = f"logs:{job_id}"
    r.rpush(key, json.dumps(log_entry))
    r.expire(key, 600)