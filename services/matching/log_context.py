from contextvars import ContextVar

current_log_id: ContextVar[str | None] = ContextVar("current_log_id", default=None)