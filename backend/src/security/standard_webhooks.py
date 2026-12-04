"""Standard Webhooks signature verification for incoming Pey webhooks."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from standardwebhooks.webhooks import Webhook, WebhookVerificationError


class WebhookSignatureError(Exception):
    """Raised when a Pey webhook fails Standard Webhooks verification."""


def verify_pey_webhook(
    secret: str,
    raw_body: str,
    headers: Mapping[str, str],
) -> tuple[str, dict[str, Any]]:
    """Verify Standard Webhooks headers against raw_body before parsing JSON."""
    if not secret or not secret.strip():
        raise WebhookSignatureError("Webhook secret is not configured.")

    normalized = {k.lower(): v for k, v in headers.items() if v is not None}
    webhook_id = (normalized.get("webhook-id") or "").strip()
    webhook_timestamp = (normalized.get("webhook-timestamp") or "").strip()
    webhook_signature = (normalized.get("webhook-signature") or "").strip()

    if not webhook_id or not webhook_timestamp or not webhook_signature:
        raise WebhookSignatureError("Missing required Standard Webhooks headers.")

    try:
        verifier = Webhook(secret.strip())
        verifier.verify(
            raw_body,
            {
                "webhook-id": webhook_id,
                "webhook-timestamp": webhook_timestamp,
                "webhook-signature": webhook_signature,
            },
        )
    except WebhookVerificationError as exc:
        raise WebhookSignatureError(f"Invalid webhook signature: {exc}") from exc
    except Exception as exc:
        raise WebhookSignatureError(f"Webhook verification error: {exc}") from exc

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise WebhookSignatureError("Webhook body is not valid JSON.") from exc

    if not isinstance(payload, dict):
        raise WebhookSignatureError("Webhook JSON payload must be an object.")

    return webhook_id, payload
