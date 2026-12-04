"""Common enums, financial conversion helpers, normalizers, and time utilities."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum

from ulid import ULID

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_DIGITS_ONLY_RE = re.compile(r"\D+")


class ChargeStatus(StrEnum):
    CREATING = "CREATING"
    AWAITING_PAYMENT = "AWAITING_PAYMENT"
    CONFIRMED = "CONFIRMED"
    EXPIRED = "EXPIRED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    UNDER_REVIEW = "UNDER_REVIEW"


class BankAccountCodiStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    ACTIVE = "ACTIVE"
    ERROR = "ERROR"


class BankAccountEntity(StrEnum):
    PERSON = "PERSON"
    BUSINESS = "BUSINESS"


class BankAccountMode(StrEnum):
    API_KEY_DEFAULT = "API_KEY_DEFAULT"
    REGISTERED_BANK_ACCOUNT = "REGISTERED_BANK_ACCOUNT"


class CallbackDeliveryStatus(StrEnum):
    NOT_QUEUED = "NOT_QUEUED"
    QUEUED = "QUEUED"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"


def cents_to_pesos(cents: int) -> float:
    """Convert integer centavos to exact MXN decimal float (e.g., 1 -> 0.01)."""
    if isinstance(cents, bool) or not isinstance(cents, int) or cents < 0:
        raise ValueError("cents must be a non-negative integer")
    decimal_value = (Decimal(cents) / Decimal(100)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return float(decimal_value)


def pesos_to_cents(value: int | float | str | Decimal) -> int:
    """Convert an MXN amount (number or string) to exact integer centavos."""
    if isinstance(value, bool):
        raise ValueError("amount cannot be a boolean")
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        raise ValueError("amount must be finite")

    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid MXN amount: {value!r}") from exc

    if not dec.is_finite() or dec < 0:
        raise ValueError("amount must be a finite non-negative number")

    cents_dec = (dec * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(cents_dec)


def normalize_codi_concept(
    raw: str | None,
    fallback: str = "Pedido WooCommerce",
    max_len: int = 40,
) -> str:
    """Sanitize and truncate a CoDi concept to Pey's 40-character limit."""
    source = raw if raw is not None else fallback
    cleaned = _CONTROL_CHARS_RE.sub("", source)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        cleaned = fallback
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len].rstrip()


def normalize_num_ref(raw: str | int | None) -> str:
    """Normalize a numeric reference to match Pey's ^[0-9]{1,7}$ contract."""
    if raw is None:
        return "0"
    digits = _DIGITS_ONLY_RE.sub("", str(raw))
    if not digits:
        return "0"
    if len(digits) > 7:
        return digits[-7:]
    return digits


def utc_now() -> datetime:
    return datetime.now(UTC)


def utc_now_iso() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def utc_now_epoch() -> int:
    return int(utc_now().timestamp())


def iso_from_epoch(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).isoformat().replace("+00:00", "Z")


def new_ulid() -> str:
    return str(ULID())
