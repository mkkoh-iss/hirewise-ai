"""Helpers for restricted raw reasoning storage and retrieval."""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re

from cryptography.fernet import Fernet, InvalidToken

_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_PATTERN = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)")
_BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+")
_SECRET_PATTERN = re.compile(r"(?i)\b(?:api[_-]?key|token|secret|password)\b\s*[:=]\s*[^\s,;]+")
_OPENAI_KEY_PATTERN = re.compile(r"\b(?:sk|rk)-[A-Za-z0-9]{12,}\b")


def redact_sensitive_text(raw: str, *, max_chars: int = 8000) -> str:
    value = str(raw or "")[:max_chars]
    value = _EMAIL_PATTERN.sub("[REDACTED_EMAIL]", value)
    value = _PHONE_PATTERN.sub("[REDACTED_PHONE]", value)
    value = _BEARER_PATTERN.sub("Bearer [REDACTED_TOKEN]", value)
    value = _SECRET_PATTERN.sub("[REDACTED_SECRET]", value)
    value = _OPENAI_KEY_PATTERN.sub("[REDACTED_OPENAI_KEY]", value)
    return value


def _fernet_key() -> bytes:
    raw = os.getenv("RESTRICTED_REASONING_AES_KEY", "").strip()
    if not raw:
        raise RuntimeError("RESTRICTED_REASONING_AES_KEY is required for restricted reasoning encryption")

    # Accept either a prebuilt Fernet key (urlsafe base64 32-byte payload) or
    # an arbitrary secret which we derive deterministically to a Fernet key.
    try:
        decoded = base64.urlsafe_b64decode(raw.encode("ascii"))
        if len(decoded) == 32:
            return raw.encode("ascii")
    except (binascii.Error, UnicodeEncodeError, ValueError):
        # Fall back to deriving a stable Fernet key when the configured value is
        # not already a valid Fernet payload.
        pass

    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_restricted_payload(raw: str) -> str:
    clean = redact_sensitive_text(raw)
    token = Fernet(_fernet_key()).encrypt(clean.encode("utf-8"))
    return token.decode("ascii")


def decrypt_restricted_payload(ciphertext: str) -> str:
    try:
        decrypted = Fernet(_fernet_key()).decrypt(str(ciphertext or "").encode("ascii"))
    except InvalidToken as exc:
        raise RuntimeError("Invalid restricted reasoning ciphertext") from exc
    return decrypted.decode("utf-8", errors="replace")
