"""Cryptographic primitives, CLABE checksum validation, and identifier helpers."""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid

_CLABE_RE = re.compile(r"^[0-9]{18}$")
_CLABE_WEIGHTS = (3, 7, 1)
_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_WEBHOOK_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")


def sha256_hex(data: str | bytes) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def generate_secret(prefix: str = "", nbytes: int = 32) -> str:
    token = secrets.token_urlsafe(nbytes)
    return f"{prefix}{token}" if prefix else token


def validate_clabe_checksum(clabe: str) -> bool:
    """Validate 18-digit Mexican CLABE check digit using Banxico weights [3, 7, 1]."""
    if not isinstance(clabe, str) or not _CLABE_RE.match(clabe):
        return False

    total = 0
    for idx in range(17):
        digit = int(clabe[idx])
        weight = _CLABE_WEIGHTS[idx % 3]
        total += (digit * weight) % 10

    expected_check_digit = (10 - (total % 10)) % 10
    return int(clabe[17]) == expected_check_digit


def is_valid_uuid(value: str) -> bool:
    try:
        parsed = uuid.UUID(value)
        return str(parsed) == value.lower()
    except (ValueError, AttributeError, TypeError):
        return False


def is_valid_tenant_id(value: str) -> bool:
    return isinstance(value, str) and bool(_IDENTIFIER_RE.match(value))


def is_valid_resource_id(value: str) -> bool:
    return isinstance(value, str) and bool(_IDENTIFIER_RE.match(value))


def is_valid_webhook_token(value: str) -> bool:
    return isinstance(value, str) and bool(_WEBHOOK_TOKEN_RE.match(value))
