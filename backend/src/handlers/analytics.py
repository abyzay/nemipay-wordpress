"""Lambda handler for merchant analytics summary."""

from __future__ import annotations

from typing import Any

from handlers.container import AppContainer, get_container
from handlers.http_utils import (
    error_response,
    get_authorized_tenant_id,
    handle_exception,
    json_response,
    normalize_route_path,
    parse_int_query_param,
)


def dispatch(event: dict[str, Any], container: AppContainer) -> dict[str, Any]:
    try:
        tenant_id = get_authorized_tenant_id(event)
        method = str(event.get("httpMethod") or "").upper()
        path = normalize_route_path(event)
        query = event.get("queryStringParameters") or {}

        if method == "GET" and path == "/v1/tenants/me/analytics/summary":
            days = parse_int_query_param(query, "days", default=14, min_value=1, max_value=30)
            summary = container.analytics_service.get_summary(tenant_id, days=days)
            return json_response(200, summary.model_dump())

        return error_response(404, "ROUTE_NOT_FOUND", "Ruta de analítica no encontrada.")
    except Exception as exc:
        return handle_exception(exc)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return dispatch(event, get_container())
