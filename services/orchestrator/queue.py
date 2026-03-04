"""Queue helpers for screening jobs."""
from __future__ import annotations

import os
from typing import Optional

from redis import Redis
from rq import Queue


def get_redis_url() -> str:
    return os.getenv("REDIS_URL", "redis://localhost:6379/0")


def get_queue_name() -> str:
    return os.getenv("RQ_QUEUE_NAME", "screenings")


def get_candidate_generation_queue_name() -> str:
    return os.getenv("RQ_CANDIDATE_GENERATION_QUEUE_NAME", "candidate_generation")


def get_queue(default_timeout: Optional[int] = None) -> Queue:
    timeout = default_timeout or int(os.getenv("SCREENING_TIMEOUT_SECS", "1800"))
    connection = Redis.from_url(get_redis_url())
    return Queue(get_queue_name(), connection=connection, default_timeout=timeout)


def get_candidate_generation_queue(default_timeout: Optional[int] = None) -> Queue:
    timeout = default_timeout or int(os.getenv("CANDIDATE_GENERATION_TIMEOUT_SECS", "1800"))
    connection = Redis.from_url(get_redis_url())
    return Queue(
        get_candidate_generation_queue_name(),
        connection=connection,
        default_timeout=timeout,
    )


def get_queue_length() -> Optional[int]:
    try:
        queue = get_queue()
        count = getattr(queue, "count", None)
        if callable(count):
            return int(count())
        if count is not None:
            return int(count)
        try:
            return int(len(queue))
        except TypeError:
            return None
    except Exception:
        return None
