"""Lambda handler for tenant registration, Pey BYOK config, credential rotation, bank accounts, and audit."""

from __future__ import annotations

import hmac
from typing import Any

from handlers.container import AppContainer, get_container
from handlers.http_utils import (
    error_response,
    get_authorized_tenant_id,
    get_header,
    handle_exception,
    json_response,
    parse_json_body,
)
from models.api import (
    RegisterBankAccountRequest,
    RegisterTenantRequest,
    RotateCredentialsRequest,
    UpdatePeyConfigRequest,
)
from services.exceptions import DomainError


def dispatch(event: dict[str, Any], container: AppContainer) -> dict[str, Any]:
    try:
        method = str(event.get("httpMethod") or "").upper()
        path = str(event.get("path") or "")
        query = event.get("queryStringParameters") or {}

        if method == "POST" and path.endswith("/v1/tenants/register"):
            expected_reg_token = container.settings.registration_token
            if expected_reg_token:
                provided = get_header(event, "X-NemiPay-Registration-Token") or ""
                if not hmac.compare_digest(provided, expected_reg_token):
                    raise DomainError(401, "INVALID_REGISTRATION_TOKEN", "Registration token inválido.")
            req = RegisterTenantRequest.model_validate(parse_json_body(event))
            res = container.tenant_service.register_tenant(req)
            return json_response(201, res.model_dump())

        tenant_id = get_authorized_tenant_id(event)

        if method == "PUT" and path.endswith("/v1/tenants/me/pey-config"):
            req = UpdatePeyConfigRequest.model_validate(parse_json_body(event))
            status_dto = container.tenant_service.update_pey_config(tenant_id, req)
            return json_response(200, status_dto.model_dump())

        if method == "POST" and path.endswith("/v1/tenants/me/credentials/rotate"):
            req = RotateCredentialsRequest.model_validate(parse_json_body(event))
            rotated = container.tenant_service.rotate_credentials(tenant_id, req)
            return json_response(200, rotated.model_dump())

        if method == "GET" and path.endswith("/v1/tenants/me/status"):
            status_dto = container.tenant_service.get_tenant_status(tenant_id)
            return json_response(200, status_dto.model_dump())

        if method == "POST" and path.endswith("/v1/tenants/me/bank-accounts"):
            req = RegisterBankAccountRequest.model_validate(parse_json_body(event))
            ba = container.tenant_service.register_bank_account(tenant_id, req)
            return json_response(201, {"bankAccount": ba.model_dump()})

        if method == "GET" and path.endswith("/v1/tenants/me/bank-accounts/current"):
            sync = str(query.get("sync") or "0") == "1"
            ba = container.tenant_service.get_current_bank_account(tenant_id, sync=sync)
            return json_response(200, {"bankAccount": ba.model_dump() if ba else None})

        if method == "GET" and path.endswith("/v1/tenants/me/diagnostics/audit-logs"):
            limit = int(query.get("limit") or 50)
            logs = container.tenant_service.list_audit_logs(tenant_id, limit=limit)
            return json_response(200, {"items": [entry.model_dump() for entry in logs]})

        return error_response(404, "ROUTE_NOT_FOUND", "Ruta no encontrada.")
    except Exception as exc:
        return handle_exception(exc)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return dispatch(event, get_container())
