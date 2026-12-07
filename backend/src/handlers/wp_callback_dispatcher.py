"""SQS-triggered Lambda that delivers signed callbacks to WordPress stores with partial batch retries."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from aws_lambda_powertools import Logger

from handlers.container import AppContainer, get_container
from integrations.wp_callback_client import WpCallbackError
from models.api import WpCallbackMessage
from models.common import CallbackDeliveryStatus

logger = Logger(service="nemipay-wp-callback-dispatcher")


def _dispatch_single_record(record: dict[str, Any], container: AppContainer) -> str | None:
    message_id = str(record.get("messageId") or "")
    msg: WpCallbackMessage | None = None
    try:
        msg = WpCallbackMessage.model_validate(json.loads(str(record["body"])))
        profile = container.repo.get_tenant_profile(msg.tenantId)
        secrets = container.secrets_repo.get_tenant_secrets(msg.tenantId)
        if not profile or not secrets:
            logger.error("Missing tenant profile or secrets for callback", extra={"tenant_id": msg.tenantId})
            return None
        if str(profile.get("status") or "ACTIVE").upper() != "ACTIVE":
            logger.warning("Skipping callback for inactive tenant", extra={"tenant_id": msg.tenantId})
            return None

        site_url = str(profile["site_url"])
        container.wp_callback_client.send_callback(
            site_url=site_url,
            tenant_id=msg.tenantId,
            callback_secret=secrets.wp_callback_secret_current,
            payload=msg.model_dump(),
        )
        container.repo.update_charge_callback_status(
            msg.tenantId,
            msg.chargeId,
            CallbackDeliveryStatus.DELIVERED,
        )
        return None
    except WpCallbackError as exc:
        logger.warning(
            "WordPress callback delivery failed",
            extra={"message_id": message_id, "status": exc.status_code, "retryable": exc.is_retryable},
        )
        if msg is not None:
            try:
                container.repo.update_charge_callback_status(
                    msg.tenantId,
                    msg.chargeId,
                    CallbackDeliveryStatus.FAILED,
                    error=exc.message,
                )
            except Exception:
                pass
        if exc.is_retryable and message_id:
            return message_id
        return None
    except Exception:
        logger.exception("Unexpected error dispatching WordPress callback", extra={"message_id": message_id})
        return message_id or None


def dispatch_sqs_batch(event: dict[str, Any], container: AppContainer) -> dict[str, Any]:
    records = event.get("Records") or []
    if not records:
        return {"batchItemFailures": []}

    failures: list[dict[str, str]] = []
    if len(records) == 1:
        failed_id = _dispatch_single_record(records[0], container)
        if failed_id:
            failures.append({"itemIdentifier": failed_id})
        return {"batchItemFailures": failures}

    with ThreadPoolExecutor(max_workers=min(5, len(records))) as pool:
        for failed_id in pool.map(lambda rec: _dispatch_single_record(rec, container), records):
            if failed_id:
                failures.append({"itemIdentifier": failed_id})

    return {"batchItemFailures": failures}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return dispatch_sqs_batch(event, get_container())
