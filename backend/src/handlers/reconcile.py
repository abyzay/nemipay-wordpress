"""EventBridge-triggered Lambda for scheduled charge reconciliation."""

from __future__ import annotations

from typing import Any

from aws_lambda_powertools import Logger

from handlers.container import get_container

logger = Logger(service="nemipay-reconciler")


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    container = get_container()
    stats = container.reconcile_service.run_scheduled_reconciliation(batch_size=25)
    logger.info("Scheduled reconciliation finished", extra=stats)
    return stats
