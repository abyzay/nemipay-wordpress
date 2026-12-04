"""Log and audit payload redaction helpers to ensure secrets and PII are never leaked."""

from __future__ import annotations

import re
from typing import Any

_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._-]+")

_SENSITIVE_KEY_TOKENS = (
    "secret",
    "api_key",
    "apikey",
    "token",
    "authorization",
    "password",
    "whsec",
    "signature",
    "private_key",
    "pey_key",
    "order_key",
    "orderkey",
    "cookie",
    "x-nemipay-signature",
)


def mask_clabe(clabe: str | None) -> str | None:
    if not clabe:
        return None
    digits = "".join(ch for ch in clabe if ch.isdigit())
    if len(digits) < 4:
        return "••••"
    return f"••••{digits[-4:]}"


def mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    local, domain = email.split("@", 1)
    if len(local) <= 1:
        return f"*@{domain}"
    return f"{local[0]}***@{domain}"


def sanitize_for_log(value: Any) -> Any:
    """Recursively redact sensitive fields in dicts/lists prior to logging or audit persistence."""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            key_lower = str(key).lower()
            if key_lower == "clabe" and isinstance(item, str):
                sanitized[str(key)] = mask_clabe(item)
            elif any(tok in key_lower for tok in _SENSITIVE_KEY_TOKENS):
                sanitized[str(key)] = "[REDACTED]"
            else:
                sanitized[str(key)] = sanitize_for_log(item)
        return sanitized

    if isinstance(value, list):
        return [sanitize_for_log(elem) for elem in value]

    if isinstance(value, str):
        if value.startswith(("whsec_", "npcs_", "npcb_")):
            return "[REDACTED]"
        return _BEARER_RE.sub(r"\1[REDACTED]", value)

    return value
