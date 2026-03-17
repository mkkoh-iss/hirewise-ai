"""RQ worker entrypoint for screening jobs."""
from __future__ import annotations

from rq import Worker

from services.orchestrator.db import init_db
from services.orchestrator.queue import get_queue


def main() -> None:
    init_db()
    queue = get_queue()
    worker = Worker([queue], connection=queue.connection)
    worker.work()


if __name__ == "__main__":
    main()
