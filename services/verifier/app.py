"""Audit-chain verifier and anchoring service."""
from __future__ import annotations

from fastapi import FastAPI

from shared.db import create_daily_anchor, init_db, list_audit_events, verify_audit_chain


app = FastAPI(title="HireWise Constitution Verifier")


@app.on_event("startup")
def startup() -> None:
    init_db()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "verifier"}


@app.get("/verifier/run")
def run_verifier() -> dict:
    ok, message = verify_audit_chain()
    return {
        "ok": ok,
        "message": message,
        "event_count": len(list_audit_events()),
    }


@app.post("/verifier/anchor")
def create_anchor() -> dict:
    return create_daily_anchor()
