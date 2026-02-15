"""Authentication helpers for account-based auth flows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import re
import secrets


EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$")


class AuthValidationError(ValueError):
    """Raised when user-provided auth fields fail validation."""


@dataclass(frozen=True)
class PasswordHash:
    digest: str
    salt: str


@dataclass(frozen=True)
class SessionTokens:
    access_token: str
    refresh_token: str


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def parse_utc_timestamp(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def normalize_email(raw_email: str) -> str:
    email = (raw_email or "").strip().lower()
    if len(email) < 3 or len(email) > 254:
        raise AuthValidationError("Email length is invalid.")
    if not EMAIL_PATTERN.fullmatch(email):
        raise AuthValidationError("Email format is invalid.")
    return email


def validate_password_strength(password: str, *, min_length: int) -> str:
    cleaned = password or ""
    if len(cleaned) < min_length or len(cleaned) > 256:
        raise AuthValidationError(
            f"Password must be between {min_length} and 256 characters."
        )
    if cleaned.strip() != cleaned:
        raise AuthValidationError("Password cannot start or end with whitespace.")
    has_lower = any(char.islower() for char in cleaned)
    has_upper = any(char.isupper() for char in cleaned)
    has_digit = any(char.isdigit() for char in cleaned)
    has_symbol = any(not char.isalnum() for char in cleaned)
    if not (has_lower and has_upper and has_digit and has_symbol):
        raise AuthValidationError(
            "Password must include uppercase, lowercase, numeric, and symbol characters."
        )
    return cleaned


def hash_password(password: str, *, iterations: int) -> PasswordHash:
    salt_bytes = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_bytes,
        iterations,
    )
    return PasswordHash(digest=digest.hex(), salt=salt_bytes.hex())


def verify_password(
    password: str,
    *,
    expected_digest: str,
    salt_hex: str,
    iterations: int,
) -> bool:
    try:
        salt_bytes = bytes.fromhex(salt_hex)
        expected_bytes = bytes.fromhex(expected_digest)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_bytes,
        iterations,
    )
    return hmac.compare_digest(actual, expected_bytes)


def new_session_tokens() -> SessionTokens:
    return SessionTokens(
        access_token=secrets.token_urlsafe(48),
        refresh_token=secrets.token_urlsafe(64),
    )


def hash_token(raw_token: str, *, pepper: str) -> str:
    material = f"{raw_token}|{pepper}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def is_timestamp_expired(raw_timestamp: str | None, *, now: datetime | None = None) -> bool:
    if not raw_timestamp:
        return True
    parsed = parse_utc_timestamp(raw_timestamp)
    if not parsed:
        return True
    reference = now or utc_now()
    return parsed <= reference


def sanitize_user_agent(raw_user_agent: str | None, *, max_length: int = 256) -> str | None:
    value = (raw_user_agent or "").strip()
    if not value:
        return None
    return value[:max_length]
