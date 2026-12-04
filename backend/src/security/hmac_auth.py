"""HMAC-SHA256 request signing and verification for WordPress <-> AWS communication."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

HEADER_TENANT_ID = "x-nemipay-tenant-id"
HEADER_TIMESTAMP = "x-nemipay-timestamp"
HEADER_NONCE = "x-nemipay-nonce"
HEADER_SIGNATURE = "x-nemipay-signature"
HEADER_CONTENT_SHA256 = "x-nemipay-content-sha256"

_NONCE_RE = re.compile(r"^[A-Za-z0-9._-]{16,128}$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_DEFAULT_TOLERANCE_SECONDS = 300


class HmacAuthError(Exception):
    """Raised when HMAC authentication fails."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class VerifiedHmacRequest:
    tenant_id: str
    timestamp: int
    nonce: str
    content_sha256: str = ""


def build_canonical_string_from_hash(
    method: str,
    path_with_query: str,
    timestamp: int,
    nonce: str,
    body_sha256: str,
) -> str:
    return f"{method.upper()}\n{path_with_query}\n{timestamp}\n{nonce}\n{body_sha256.lower()}"


def build_canonical_string(
    method: str,
    path_with_query: str,
    timestamp: int,
    nonce: str,
    raw_body: str | bytes,
) -> str:
    body_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    body_hash = hashlib.sha256(body_bytes).hexdigest()
    return build_canonical_string_from_hash(method, path_with_query, timestamp, nonce, body_hash)


def sign_request(
    secret: str,
    tenant_id: str,
    method: str,
    path_with_query: str,
    raw_body: str | bytes = "",
    timestamp: int | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    ts = timestamp if timestamp is not None else int(time.time())
    req_nonce = nonce if nonce is not None else str(uuid.uuid4())
    body_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    body_hash = hashlib.sha256(body_bytes).hexdigest()
    canonical = build_canonical_string_from_hash(method, path_with_query, ts, req_nonce, body_hash)
    digest = hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "X-NemiPay-Tenant-Id": tenant_id,
        "X-NemiPay-Timestamp": str(ts),
        "X-NemiPay-Nonce": req_nonce,
        "X-NemiPay-Content-Sha256": body_hash,
        "X-NemiPay-Signature": f"v1={digest}",
    }


def verify_hmac_request(
    headers: Mapping[str, str],
    method: str,
    path_with_query: str,
    raw_body: str | bytes | None,
    candidate_secrets: Sequence[str],
    now_epoch: int | None = None,
    tolerance_seconds: int = _DEFAULT_TOLERANCE_SECONDS,
) -> VerifiedHmacRequest:
    lowered = {k.lower(): v.strip() for k, v in headers.items() if v is not None}

    tenant_id = lowered.get(HEADER_TENANT_ID, "")
    ts_raw = lowered.get(HEADER_TIMESTAMP, "")
    nonce = lowered.get(HEADER_NONCE, "")
    signature_header = lowered.get(HEADER_SIGNATURE, "")
    header_hash = lowered.get(HEADER_CONTENT_SHA256, "").lower()

    if not tenant_id or not ts_raw or not nonce or not signature_header:
        raise HmacAuthError("MISSING_AUTH_HEADERS", "Missing required authentication headers.")

    if not ts_raw.isdigit():
        raise HmacAuthError("INVALID_TIMESTAMP", "Invalid X-NemiPay-Timestamp header.")

    timestamp = int(ts_raw)
    current_time = now_epoch if now_epoch is not None else int(time.time())
    if abs(current_time - timestamp) > tolerance_seconds:
        raise HmacAuthError(
            "EXPIRED_TIMESTAMP",
            "Request timestamp is outside the allowed tolerance window.",
        )

    if not _NONCE_RE.match(nonce):
        raise HmacAuthError("INVALID_NONCE", "Invalid X-NemiPay-Nonce format.")

    if not signature_header.startswith("v1,") and not signature_header.startswith("v1="):
        raise HmacAuthError("INVALID_SIGNATURE_FORMAT", "Unsupported signature format.")

    provided_sig = signature_header[3:]

    if raw_body is not None:
        body_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
        body_hash = hashlib.sha256(body_bytes).hexdigest()
    else:
        if header_hash == "":
            if method.upper() in ("GET", "HEAD", "DELETE"):
                body_hash = _EMPTY_SHA256
            else:
                raise HmacAuthError(
                    "INVALID_CONTENT_HASH",
                    "Missing X-NemiPay-Content-Sha256 header.",
                )
        elif not _SHA256_HEX_RE.match(header_hash):
            raise HmacAuthError(
                "INVALID_CONTENT_HASH",
                "Invalid X-NemiPay-Content-Sha256 format.",
            )
        else:
            body_hash = header_hash

    canonical = build_canonical_string_from_hash(method, path_with_query, timestamp, nonce, body_hash)

    valid_secrets = [s for s in candidate_secrets if s]
    if not valid_secrets:
        raise HmacAuthError("SECRET_NOT_CONFIGURED", "Tenant signing secret is not configured.")

    matched = False
    for secret in valid_secrets:
        expected_sig = hmac.new(
            secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if hmac.compare_digest(provided_sig, expected_sig):
            matched = True
            break

    if not matched:
        raise HmacAuthError("INVALID_SIGNATURE", "Invalid request signature.")

    if raw_body is not None and header_hash != "" and not hmac.compare_digest(header_hash, body_hash):
        raise HmacAuthError("BODY_HASH_MISMATCH", "Request body does not match X-NemiPay-Content-Sha256.")

    return VerifiedHmacRequest(
        tenant_id=tenant_id,
        timestamp=timestamp,
        nonce=nonce,
        content_sha256=body_hash,
    )
