"""Read-only Constitution Authority API."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException

from shared.canonical import canonical_dumps, digest_sha256_hex
from shared.db import get_constitution_artifact, get_public_key, init_db, list_constitution_artifacts
from services.constitution_api.storage import ensure_db_projection, load_artifact, load_current_artifact


app = FastAPI(title="HireWise Constitution Authority")


@app.on_event("startup")
def startup() -> None:
    init_db()
    ensure_db_projection()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "constitution-authority"}


@app.get("/constitution/current")
def get_constitution_current() -> dict:
    artifact = load_current_artifact()
    digest = digest_sha256_hex(canonical_dumps(artifact).encode("utf-8"))
    return {
        "version": artifact["version"],
        "hash": digest,
        "artifact": artifact,
    }


@app.get("/constitution/versions")
def list_versions() -> dict:
    return {"items": list_constitution_artifacts()}


@app.get("/constitution/{version}")
def get_constitution_version(version: str) -> dict:
    artifact = load_artifact(version)
    if artifact is None:
        raise HTTPException(status_code=404, detail={"error_code": "CONSTITUTION_NOT_FOUND", "message": "Version not found"})
    digest = digest_sha256_hex(canonical_dumps(artifact).encode("utf-8"))
    return {
        "version": artifact["version"],
        "hash": digest,
        "artifact": artifact,
    }


@app.get("/constitution/{version}/changelog")
def get_constitution_changelog(version: str) -> dict:
    artifact = load_artifact(version)
    if artifact is None:
        raise HTTPException(status_code=404, detail={"error_code": "CONSTITUTION_NOT_FOUND", "message": "Version not found"})
    return {"version": version, "changelog": artifact.get("changelog", [])}


@app.get("/constitution/{version}/approval-record")
def get_constitution_approval_record(version: str) -> dict:
    artifact = load_artifact(version)
    if artifact is None:
        raise HTTPException(status_code=404, detail={"error_code": "CONSTITUTION_NOT_FOUND", "message": "Version not found"})
    return {"version": version, "approval_record": artifact.get("approval_record", {})}


@app.get("/constitution/{version}/compatibility")
def get_constitution_compatibility(version: str) -> dict:
    artifact = load_artifact(version)
    if artifact is None:
        raise HTTPException(status_code=404, detail={"error_code": "CONSTITUTION_NOT_FOUND", "message": "Version not found"})
    return {"version": version, "compatibility": artifact.get("compatibility", {})}


@app.get("/keys/{key_id}")
def get_key(key_id: str) -> dict:
    row = get_public_key(key_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "KEY_NOT_FOUND", "message": "Public key not found"})
    return row
