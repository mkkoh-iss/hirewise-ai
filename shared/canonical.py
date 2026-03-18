"""Canonical JSON and hashing helpers."""
from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_dumps(payload: Any) -> str:
    """Return stable canonical JSON bytes as UTF-8 text.

    This is RFC8785-like sorting and separators for deterministic signatures.
    """
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def digest_sha256_hex(payload_bytes: bytes) -> str:
    return hashlib.sha256(payload_bytes).hexdigest()


def hash_chain_value(prev_hash: str, event_without_hash: dict[str, Any], payload_digest: str) -> str:
    serialized = canonical_dumps(event_without_hash).encode("utf-8")
    material = prev_hash.encode("utf-8") + serialized + payload_digest.encode("utf-8")
    return hashlib.sha256(material).hexdigest()
