"""Tests for queue configuration helpers."""
from services.orchestrator import queue as queue_mod


def test_get_queue_defaults():
    queue = queue_mod.get_queue(default_timeout=42)
    assert queue.name
    timeout = getattr(queue, "default_timeout", None)
    if timeout is None:
        timeout = getattr(queue, "_default_timeout", None)
    assert timeout == 42


def test_get_queue_length_uses_count(monkeypatch):
    class DummyQueue:
        def __init__(self) -> None:
            self.called = False

        def count(self) -> int:
            self.called = True
            return 7

    dummy = DummyQueue()
    monkeypatch.setattr(queue_mod, "get_queue", lambda *args, **kwargs: dummy)
    assert queue_mod.get_queue_length() == 7
    assert dummy.called


def test_get_queue_length_handles_errors(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(queue_mod, "get_queue", _boom)
    assert queue_mod.get_queue_length() is None
