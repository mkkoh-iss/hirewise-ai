"""LangGraph checkpoint configuration and helpers."""
from __future__ import annotations

import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Literal

DurabilityMode = Literal["sync", "async", "exit"]
_ALLOWED_DURABILITY = {"sync", "async", "exit"}


def _read_durability_mode() -> str:
    raw = os.getenv("LANGGRAPH_DURABILITY_MODE", "async").strip().lower()
    return raw or "async"


def get_langgraph_durability_mode() -> DurabilityMode:
    raw = _read_durability_mode()
    if raw not in _ALLOWED_DURABILITY:
        allowed = ", ".join(sorted(_ALLOWED_DURABILITY))
        raise RuntimeError(f"LANGGRAPH_DURABILITY_MODE must be one of: {allowed}.")
    return raw  # type: ignore[return-value]


def checkpoint_namespace_for_mode(mode: Literal["sync", "async"]) -> str:
    return "screening" if mode == "async" else "sync"


def get_checkpoint_db_path() -> Path:
    configured = os.getenv("LANGGRAPH_CHECKPOINT_DB_PATH", "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else path.resolve()

    orchestrator_db = Path(os.getenv("ORCHESTRATOR_DB_PATH", "orchestrator.db")).expanduser()
    if orchestrator_db.is_absolute():
        return orchestrator_db.with_name("langgraph_checkpoints.db")
    return (Path.cwd() / orchestrator_db).resolve().with_name("langgraph_checkpoints.db")


def validate_checkpoint_runtime_config() -> None:
    _ = get_langgraph_durability_mode()
    checkpoint_path = get_checkpoint_db_path()
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)

    # Ensure the path is writable and a SQLite file can be opened.
    with sqlite3.connect(checkpoint_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")


@asynccontextmanager
async def open_checkpoint_saver() -> AsyncIterator[object]:
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    checkpoint_path = get_checkpoint_db_path()
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
        yield saver
