"""RQ worker entrypoint for candidate generation jobs."""
from __future__ import annotations

from rq import Worker

from services.orchestrator.queue import get_candidate_generation_queue


def main() -> None:
    queue = get_candidate_generation_queue()
    worker = Worker([queue], connection=queue.connection)
    worker.work()


if __name__ == "__main__":
    main()
