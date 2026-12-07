"""HTTP helpers, error formatting, and strict authorizer tenant extraction."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

from pydantic import ValidationError

from security.crypto_utils import is_valid_tenant_id
from services.exceptions import DomainError


def get_raw_body(event: dict[str, Any]) -> str:
    body = event.get("body")
    if body is None:
        return ""
    if event.get("isBase64Encoded"):
        return base64.b64decode(body).decode("utf-8")
    return str(body)


def parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    raw = get_raw_body(event)
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DomainError(400, "INVALID_JSON", "Cuerpo JSON inválido.") from exc
    if not isinstance(parsed, dict):
        raise DomainError(400, "INVALID_JSON", "El cuerpo debe ser un objeto JSON.")
    return parsed


def normalize_route_path(event: dict[str, Any]) -> str:
    path = str(event.get("path") or "/")
    stage = (event.get("requestContext") or {}).get("stage")
    if stage and path.startswith(f"/{stage}/"):
        path = path[len(f"/{stage}") :]
    if len(path) > 1:
        path = path.rstrip("/")
    return path


def get_header(event: dict[str, Any], name: str) -> str | None:
    headers = event.get("headers") or {}
    target = name.lower()
    for key, val in headers.items():
        if str(key).lower() == target and val is not None:
            return str(val).strip()
    return None


def parse_int_query_param(
    query: dict[str, Any],
    name: str,
    default: int,
    min_value: int,
    max_value: int,
) -> int:
    raw = query.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        parsed = int(str(raw).strip())
    except (ValueError, TypeError) as exc:
        raise DomainError(400, "VALIDATION_ERROR", f"Parámetro '{name}' inválido.") from exc
    return max(min_value, min(max_value, parsed))


def get_authorized_tenant_id(event: dict[str, Any]) -> str:
    """Read tenant_id strictly from API Gateway authorizer context and bind body SHA-256."""
    authorizer = (event.get("requestContext") or {}).get("authorizer") or {}
    tenant_id = authorizer.get("tenantId") or authorizer.get("principalId")
    if not tenant_id or not is_valid_tenant_id(str(tenant_id)):
        raise DomainError(401, "UNAUTHORIZED", "Missing or invalid verified tenant context.")

    expected_sha256 = authorizer.get("contentSha256")
    if expected_sha256:
        actual_sha256 = hashlib.sha256(get_raw_body(event).encode("utf-8")).hexdigest()
        if not hmac.compare_digest(actual_sha256, str(expected_sha256).lower()):
            raise DomainError(
                401,
                "BODY_HASH_MISMATCH",
                "El cuerpo de la petición no coincide con el hash firmado.",
            )

    return str(tenant_id)


def json_response(status_code: int, payload: Any) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        },
        "body": json.dumps(payload, default=str),
    }


def error_response(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return json_response(status_code, body)


def handle_exception(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, DomainError):
        return error_response(exc.status_code, exc.code, exc.message, exc.details)
    if isinstance(exc, ValidationError):
        return error_response(
            400,
            "VALIDATION_ERROR",
            "Datos de entrada inválidos.",
            {"issues": exc.errors(include_input=False, include_url=False)},
        )
    return error_response(500, "INTERNAL_SERVER_ERROR", "Error interno del servidor.")
