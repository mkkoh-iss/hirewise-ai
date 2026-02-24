"""Constitution artifact storage helpers."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from shared.canonical import canonical_dumps, digest_sha256_hex
from shared.crypto import ensure_keypair, load_private_key, sign_bytes
from shared.db import upsert_constitution_artifact, upsert_public_key


DATA_DIR = Path(os.getenv("CONSTITUTION_DATA_DIR", str(Path(__file__).resolve().parents[2] / "data")))
ARTIFACTS_DIR = DATA_DIR / "constitution_artifacts"
KEYS_DIR = DATA_DIR / "keys"
PRIVATE_KEY_PATH = KEYS_DIR / "sse_ed25519_private.pem"
PUBLIC_KEY_PATH = KEYS_DIR / "sse_ed25519_public.pem"
DEFAULT_VERSION = "1.0.0"


def _default_artifact_path() -> Path:
    return ARTIFACTS_DIR / f"constitution-{DEFAULT_VERSION}.json"


def _default_artifact_payload() -> dict[str, Any]:
    return {
        "version": DEFAULT_VERSION,
        "effective_at": "2026-02-22T00:00:00+00:00",
        "changelog": [
            {
                "id": "INIT",
                "summary": "Initial immutable constitution for adversarial screening governance.",
            }
        ],
        "compatibility": {
            "supported_sse_versions": ["1.0.0"],
            "min_orchestrator_contract": "1.0.0",
            "decision_summary_required": True,
            "required_recommendation_fields": [
                "evidence_ledger",
                "unknowns",
                "counterfactuals",
                "decision_summary",
            ],
        },
        "approval_record": {
            "approvers": [
                {"name": "Governance Admin A", "role": "ADMIN", "approved_at": "2026-02-22T00:00:00+00:00"},
                {"name": "Governance Admin B", "role": "ADMIN", "approved_at": "2026-02-22T00:05:00+00:00"},
            ],
            "notes": "Immutable baseline artifact",
        },
        "policy": {
            "do_not_auto_reject": [
                "low_evidence_density",
                "timeline_ambiguity",
                "fairness_uncertainty",
                "duplicate_similarity",
            ],
            "prohibited_language": [
                "protected trait",
                "culture fit only",
                "grammar implies capability",
            ],
            "transferable_skill_examples": {
                "coaching": ["public_speaking", "relationship_management", "conflict_mediation"]
            },
        },
    }


def _normalize_seed_artifact(payload: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(payload)
    default_payload = _default_artifact_payload()

    compatibility = dict(normalized.get("compatibility") or {})
    compatibility.setdefault("supported_sse_versions", default_payload["compatibility"]["supported_sse_versions"])
    compatibility.setdefault("min_orchestrator_contract", default_payload["compatibility"]["min_orchestrator_contract"])
    compatibility.setdefault("decision_summary_required", True)
    required_fields = compatibility.get("required_recommendation_fields")
    normalized_required_fields = {
        str(item).strip().lower()
        for item in required_fields
        if str(item).strip()
    } if isinstance(required_fields, list) else set()
    normalized_required_fields.update(
        {
            "evidence_ledger",
            "unknowns",
            "counterfactuals",
            "decision_summary",
        }
    )
    compatibility["required_recommendation_fields"] = sorted(normalized_required_fields)
    normalized["compatibility"] = compatibility

    policy = dict(normalized.get("policy") or {})
    policy.setdefault(
        "do_not_auto_reject",
        default_payload["policy"]["do_not_auto_reject"],
    )
    policy.setdefault(
        "prohibited_language",
        default_payload["policy"]["prohibited_language"],
    )
    transferable = dict(policy.get("transferable_skill_examples") or {})
    if "coaching" not in transferable:
        transferable["coaching"] = ["public_speaking", "relationship_management", "conflict_mediation"]
    policy["transferable_skill_examples"] = transferable
    normalized["policy"] = policy

    normalized.setdefault("version", default_payload["version"])
    normalized.setdefault("effective_at", default_payload["effective_at"])
    normalized.setdefault("changelog", default_payload["changelog"])
    normalized.setdefault("approval_record", default_payload["approval_record"])
    return normalized


def ensure_seed_artifact() -> None:
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    ensure_keypair(PRIVATE_KEY_PATH, PUBLIC_KEY_PATH)

    path = _default_artifact_path()
    payload: dict[str, Any]
    if path.exists():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            payload = _default_artifact_payload()
    else:
        payload = _default_artifact_payload()
    normalized = _normalize_seed_artifact(payload)
    if (not path.exists()) or normalized != payload:
        path.write_text(json.dumps(normalized, ensure_ascii=True, indent=2), encoding="utf-8")


def load_artifact(version: str) -> dict[str, Any] | None:
    path = ARTIFACTS_DIR / f"constitution-{version}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def list_versions() -> list[str]:
    versions: list[str] = []
    for path in sorted(ARTIFACTS_DIR.glob("constitution-*.json")):
        stem = path.stem
        versions.append(stem.replace("constitution-", ""))
    versions.sort(reverse=True)
    return versions


def load_current_artifact() -> dict[str, Any]:
    versions = list_versions()
    if not versions:
        raise RuntimeError("No constitution artifacts available")
    payload = load_artifact(versions[0])
    if payload is None:
        raise RuntimeError("Current artifact missing")
    return payload


def ensure_db_projection() -> None:
    ensure_seed_artifact()
    private_key = load_private_key(PRIVATE_KEY_PATH)
    public_key_pem = PUBLIC_KEY_PATH.read_text(encoding="utf-8")

    upsert_public_key(
        key_id="sse-ed25519-v1",
        algorithm="Ed25519",
        public_key_pem=public_key_pem,
        status="ACTIVE",
        valid_from="2026-02-22T00:00:00+00:00",
        valid_to=None,
        revoked_at=None,
    )

    for version in list_versions():
        artifact = load_artifact(version)
        if artifact is None:
            continue
        artifact_hash = digest_sha256_hex(canonical_dumps(artifact).encode("utf-8"))
        signature = sign_bytes(private_key, canonical_dumps(artifact).encode("utf-8"))
        upsert_constitution_artifact(
            version=version,
            hash_value=artifact_hash,
            signature=signature,
            effective_at=str(artifact.get("effective_at") or ""),
            approved_by=list(artifact.get("approval_record", {}).get("approvers", [])),
            storage_uri=f"file://{ARTIFACTS_DIR / f'constitution-{version}.json'}",
        )
