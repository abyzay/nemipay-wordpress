"""SQS-triggered Lambda that delivers signed callbacks to WordPress stores with partial batch retries."""

from __future__ import annotations

import json
from typing import Any

from aws_lambda_powertools import Logger

from handlers.container import AppContainer, get_container
from integrations.wp_callback_client import WpCallbackError
from models.api import WpCallbackMessage
from models.common import CallbackDeliveryStatus

logger = Logger(service="nemipay-wp-callback-dispatcher")


def dispatch_sqs_batch(event: dict[str, Any], container: AppContainer) -> dict[str, Any]:
    failures: list[dict[str, str]] = []
    records = event.get("Records") or []

    for record in records:
        message_id = str(record.get("messageId") or "")
        msg: WpCallbackMessage | None = None
        try:
            msg = WpCallbackMessage.model_validate(json.loads(str(record["body"])))
            profile = container.repo.get_tenant_profile(msg.tenantId)
            secrets = container.secrets_repo.get_tenant_secrets(msg.tenantId)
            if not profile or not secrets:
                logger.error("Missing tenant profile or secrets for callback", extra={"tenant_id": msg.tenantId})
                continue
            if str(profile.get("status") or "ACTIVE").upper() != "ACTIVE":
                logger.warning("Skipping callback for inactive tenant", extra={"tenant_id": msg.tenantId})
                continue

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
                failures.append({"itemIdentifier": message_id})
        except Exception:
            logger.exception("Unexpected error dispatching WordPress callback", extra={"message_id": message_id})
            if message_id:
                failures.append({"itemIdentifier": message_id})

    return {"batchItemFailures": failures}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return dispatch_sqs_batch(event, get_container())
