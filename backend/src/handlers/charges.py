"""Lambda handler for CoDi charges: create, list, detail/sync, and cancel."""

from __future__ import annotations

from typing import Any

from handlers.container import AppContainer, get_container
from handlers.http_utils import (
    error_response,
    get_authorized_tenant_id,
    get_header,
    handle_exception,
    json_response,
    parse_int_query_param,
    parse_json_body,
)
from models.api import CreateChargeRequest
from security.crypto_utils import is_valid_resource_id
from services.exceptions import DomainError


def dispatch(event: dict[str, Any], container: AppContainer) -> dict[str, Any]:
    try:
        tenant_id = get_authorized_tenant_id(event)
        method = str(event.get("httpMethod") or "").upper()
        path = str(event.get("path") or "")
        path_params = event.get("pathParameters") or {}
        query = event.get("queryStringParameters") or {}

        if method == "POST" and path.endswith("/v1/tenants/me/charges"):
            idempotency_key = get_header(event, "Idempotency-Key") or ""
            req = CreateChargeRequest.model_validate(parse_json_body(event))
            charge_dto, created = container.charge_service.create_charge(
                tenant_id=tenant_id,
                idempotency_key=idempotency_key,
                req=req,
            )
            return json_response(201 if created else 200, charge_dto.model_dump())

        if method == "GET" and path.endswith("/v1/tenants/me/charges"):
            limit = parse_int_query_param(query, "limit", default=25, min_value=1, max_value=100)
            result = container.charge_service.list_charges(
                tenant_id=tenant_id,
                status=query.get("status"),
                date_from=query.get("from"),
                date_to=query.get("to"),
                query_text=query.get("q"),
                limit=limit,
                cursor=query.get("cursor"),
            )
            return json_response(200, result)

        charge_id = path_params.get("charge_id")
        if not charge_id and "/v1/tenants/me/charges/" in path:
            tail = path.split("/v1/tenants/me/charges/", 1)[1].strip("/")
            parts = tail.split("/")
            if parts and parts[0]:
                charge_id = parts[0]

        if charge_id and not is_valid_resource_id(str(charge_id)):
            raise DomainError(400, "INVALID_CHARGE_ID", "Identificador de cobro inválido.")

        if method == "GET" and charge_id and not path.endswith("/cancel"):
            sync = str(query.get("sync") or "0") == "1"
            charge_dto = container.charge_service.get_charge(tenant_id, str(charge_id), sync=sync)
            return json_response(200, charge_dto.model_dump())

        if method == "POST" and charge_id and path.endswith("/cancel"):
            charge_dto = container.charge_service.cancel_charge(tenant_id, str(charge_id))
            return json_response(200, charge_dto.model_dump())

        return error_response(404, "ROUTE_NOT_FOUND", "Ruta de cobros no encontrada.")
    except Exception as exc:
        return handle_exception(exc)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return dispatch(event, get_container())
