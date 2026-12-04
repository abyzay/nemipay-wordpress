"""Lambda handler receiving Standard Webhooks events from Pey per tenant token."""

from __future__ import annotations

from typing import Any

from handlers.container import AppContainer, get_container
from handlers.http_utils import error_response, get_raw_body, handle_exception, json_response
from security.crypto_utils import is_valid_webhook_token


def dispatch(event: dict[str, Any], container: AppContainer) -> dict[str, Any]:
    try:
        method = str(event.get("httpMethod") or "").upper()
        if method != "POST":
            return error_response(405, "METHOD_NOT_ALLOWED", "Método no permitido.")

        path_params = event.get("pathParameters") or {}
        webhook_token = path_params.get("webhook_token")
        if not webhook_token:
            path = str(event.get("path") or "")
            if "/v1/webhooks/pey/" in path:
                webhook_token = path.split("/v1/webhooks/pey/", 1)[1].strip("/")

        if not webhook_token:
            return error_response(400, "MISSING_WEBHOOK_TOKEN", "Webhook token faltante.")

        if not is_valid_webhook_token(str(webhook_token)):
            return error_response(404, "WEBHOOK_ENDPOINT_NOT_FOUND", "Unknown webhook endpoint.")

        raw_body = get_raw_body(event)
        headers = {
            str(k): str(v) for k, v in (event.get("headers") or {}).items() if v is not None
        }
        result = container.webhook_service.process_pey_webhook(
            webhook_token=str(webhook_token),
            raw_body=raw_body,
            headers=headers,
        )
        return json_response(200, result)
    except Exception as exc:
        return handle_exception(exc)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return dispatch(event, get_container())
