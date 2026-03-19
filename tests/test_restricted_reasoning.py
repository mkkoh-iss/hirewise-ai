from __future__ import annotations

import pytest

from shared import restricted_reasoning as rr


def test_encrypt_decrypt_restricted_payload_redacts_sensitive(monkeypatch):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "test-secret-for-derivation")
    raw = "email=alice@example.com bearer sk-abc123456789012 api_key=abc"

    ciphertext = rr.encrypt_restricted_payload(raw)
    decrypted = rr.decrypt_restricted_payload(ciphertext)

    assert "alice@example.com" not in decrypted
    assert "sk-abc123456789012" not in decrypted
    assert "[REDACTED_EMAIL]" in decrypted
    assert "[REDACTED_SECRET]" in decrypted


def test_decrypt_restricted_payload_rejects_invalid_token(monkeypatch):
    monkeypatch.setenv("RESTRICTED_REASONING_AES_KEY", "another-test-secret")
    with pytest.raises(RuntimeError, match="Invalid restricted reasoning ciphertext"):
        rr.decrypt_restricted_payload("invalid-token")


def test_redact_sensitive_text_bounds_and_patterns():
    text = "Contact +1 (555) 123-4567 and token=secretvalue"
    redacted = rr.redact_sensitive_text(text)
    assert "+1 (555) 123-4567" not in redacted
    assert "secretvalue" not in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "[REDACTED_SECRET]" in redacted
