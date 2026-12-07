"""Webhook processing service with Standard Webhooks verification, idempotency, and SQS dispatch."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import boto3
from pydantic import ValidationError

from models.api import WpCallbackMessage
from models.common import (
    BankAccountCodiStatus,
    CallbackDeliveryStatus,
    ChargeStatus,
    iso_from_epoch,
    pesos_to_cents,
    utc_now_iso,
)
from models.pey import PeyBankAccountWebhookPayload, PeyQrWebhookPayload
from repositories.dynamodb_repo import DynamoDBRepository
from repositories.secrets_repo import SecretsRepository
from security.crypto_utils import sha256_hex
from security.standard_webhooks import WebhookSignatureError, verify_pey_webhook
from services.exceptions import DomainError


class CallbackEnqueuer:
    """Enqueues WooCommerce callback messages to SQS (or an injectable local sink)."""

    def __init__(
        self,
        queue_url: str | None = None,
        region_name: str = "us-east-1",
        endpoint_url: str | None = None,
        sqs_client: Any | None = None,
        local_sink: Callable[[WpCallbackMessage], None] | None = None,
    ) -> None:
        self._queue_url = queue_url
        self._local_sink = local_sink
        self._sqs = sqs_client or (
            boto3.client("sqs", region_name=region_name, endpoint_url=endpoint_url)
            if queue_url
            else None
        )

    def enqueue(self, msg: WpCallbackMessage) -> bool:
        if self._local_sink is not None:
            self._local_sink(msg)
            return True
        if self._sqs is not None and self._queue_url:
            self._sqs.send_message(
                QueueUrl=self._queue_url,
                MessageBody=msg.model_dump_json(),
            )
            return True
        return False


class WebhookService:
    def __init__(
        self,
        repo: DynamoDBRepository,
        secrets_repo: SecretsRepository,
        enqueuer: CallbackEnqueuer,
    ) -> None:
        self._repo = repo
        self._secrets = secrets_repo
        self._enqueuer = enqueuer

    def process_pey_webhook(
        self,
        webhook_token: str,
        raw_body: str,
        headers: Mapping[str, str],
    ) -> dict[str, Any]:
        token_hash = sha256_hex(webhook_token.strip())
        profile = self._repo.find_tenant_by_webhook_token_hash(token_hash)
        if not profile:
            raise DomainError(404, "WEBHOOK_ENDPOINT_NOT_FOUND", "Unknown webhook endpoint.")

        tenant_id = str(profile["tenant_id"])
        if str(profile.get("status") or "ACTIVE").upper() != "ACTIVE":
            raise DomainError(403, "TENANT_SUSPENDED", "Tenant is not active.")

        secrets = self._secrets.get_tenant_secrets(tenant_id)
        if not secrets or not secrets.pey_webhook_secret:
            raise DomainError(401, "WEBHOOK_SECRET_NOT_CONFIGURED", "Webhook secret not configured.")

        try:
            webhook_id, payload = verify_pey_webhook(
                secret=secrets.pey_webhook_secret,
                raw_body=raw_body,
                headers=headers,
            )
        except WebhookSignatureError as exc:
            refreshed = self._secrets.get_tenant_secrets(tenant_id, force_refresh=True)
            if (
                refreshed
                and refreshed.pey_webhook_secret
                and refreshed.pey_webhook_secret != secrets.pey_webhook_secret
            ):
                try:
                    webhook_id, payload = verify_pey_webhook(
                        secret=refreshed.pey_webhook_secret,
                        raw_body=raw_body,
                        headers=headers,
                    )
                except WebhookSignatureError as retry_exc:
                    if self._repo.consume_rate_limit(
                        tenant_id, "webhook_sig_fail_audit", limit=10, window_seconds=300
                    ):
                        self._repo.write_audit_log(
                            tenant_id=tenant_id,
                            actor="pey_webhook",
                            action="webhook.signature_failed",
                            target_id=(headers.get("webhook-id") or headers.get("Webhook-Id")),
                            result="REJECTED",
                            details={"reason": str(retry_exc)},
                        )
                    raise DomainError(401, "INVALID_WEBHOOK_SIGNATURE", str(retry_exc)) from retry_exc
            else:
                if self._repo.consume_rate_limit(
                    tenant_id, "webhook_sig_fail_audit", limit=10, window_seconds=300
                ):
                    self._repo.write_audit_log(
                        tenant_id=tenant_id,
                        actor="pey_webhook",
                        action="webhook.signature_failed",
                        target_id=(headers.get("webhook-id") or headers.get("Webhook-Id")),
                        result="REJECTED",
                        details={"reason": str(exc)},
                    )
                raise DomainError(401, "INVALID_WEBHOOK_SIGNATURE", str(exc)) from exc

        event_type = str(payload.get("type") or "")
        claimed = self._repo.claim_webhook_event(
            tenant_id=tenant_id,
            webhook_id=webhook_id,
            event_type=event_type,
            payload=payload,
        )
        if not claimed:
            return {"received": True, "deduplicated": True, "webhookId": webhook_id}

        try:
            self._repo.update_tenant_profile(tenant_id, {"last_webhook_at": utc_now_iso()})

            if event_type == "bank.account.updated":
                result = self._handle_bank_account_updated(tenant_id, webhook_id, payload)
                self._repo.mark_webhook_event_processed(tenant_id, webhook_id, None)
                return result

            if event_type == "codi.qr.payment_received":
                result = self._handle_qr_payment_received(tenant_id, webhook_id, payload)
                self._repo.mark_webhook_event_processed(tenant_id, webhook_id, None)
                return result

            self._repo.mark_webhook_event_processed(tenant_id, webhook_id, None)
            return {"received": True, "ignored": True, "type": event_type}
        except DomainError as exc:
            self._repo.mark_webhook_event_processed(tenant_id, webhook_id, exc.code)
            raise
        except Exception as exc:
            self._repo.mark_webhook_event_processed(tenant_id, webhook_id, str(exc))
            raise

    def _handle_bank_account_updated(
        self,
        tenant_id: str,
        webhook_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            parsed = PeyBankAccountWebhookPayload.model_validate(payload)
        except ValidationError as exc:
            raise DomainError(400, "INVALID_WEBHOOK_PAYLOAD", "Invalid bank account payload.") from exc

        updated = self._repo.update_bank_account_status(
            tenant_id=tenant_id,
            pey_bank_account_id=parsed.bankAccountId,
            codi_status=BankAccountCodiStatus(parsed.codiStatus.value),
            error_message=None,
        )
        self._repo.write_audit_log(
            tenant_id=tenant_id,
            actor="pey_webhook",
            action="bank_account.webhook_updated",
            target_id=parsed.bankAccountId,
            result="SUCCESS" if updated else "NOT_FOUND",
            details={"webhookId": webhook_id, "codiStatus": parsed.codiStatus.value},
        )
        return {"received": True, "bankAccountUpdated": bool(updated)}

    def _handle_qr_payment_received(
        self,
        tenant_id: str,
        webhook_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            parsed = PeyQrWebhookPayload.model_validate(payload)
            received_cents = pesos_to_cents(parsed.amount)
        except (ValidationError, ValueError) as exc:
            raise DomainError(400, "INVALID_WEBHOOK_PAYLOAD", "Invalid QR payment payload.") from exc

        ext_meta = parsed.metadata.externalMetadata if parsed.metadata else None
        meta_tenant_id = ext_meta.get("tenantId") if ext_meta else None
        if meta_tenant_id and str(meta_tenant_id) != tenant_id:
            self._repo.write_audit_log(
                tenant_id=tenant_id,
                actor="pey_webhook",
                action="webhook.cross_tenant_mismatch",
                target_id=parsed.codiQrId,
                result="IGNORED",
                details={"webhookId": webhook_id, "transactionId": parsed.transactionId},
            )
            return {"received": True, "matched": False}

        charge_id_hint = ext_meta.get("chargeId") if ext_meta else None

        charge = self._repo.get_charge(tenant_id, charge_id_hint) if charge_id_hint else None
        if not charge:
            candidate = self._repo.find_charge_by_pey_qr_id(parsed.codiQrId, tenant_id=tenant_id)
            if candidate and candidate.get("tenant_id") == tenant_id:
                charge = candidate

        if not charge:
            self._repo.write_audit_log(
                tenant_id=tenant_id,
                actor="pey_webhook",
                action="webhook.charge_not_found",
                target_id=parsed.codiQrId,
                result="UNMATCHED",
                details={"webhookId": webhook_id, "transactionId": parsed.transactionId},
            )
            return {"received": True, "matched": False}

        charge_id = str(charge["charge_id"])
        previous_status = ChargeStatus(str(charge["status"]))
        created_day_iso = str(charge["created_at"])[:10]
        expected_qr_id = charge.get("pey_codi_qr_id")
        if expected_qr_id and expected_qr_id != parsed.codiQrId:
            updated_mismatch, transitioned_mismatch = self._repo.transition_charge_status(
                tenant_id=tenant_id,
                charge_id=charge_id,
                to_status=ChargeStatus.UNDER_REVIEW,
                allowed_from=(
                    ChargeStatus.AWAITING_PAYMENT,
                    ChargeStatus.EXPIRED,
                    ChargeStatus.CANCELLED,
                ),
                extra_updates={
                    "pey_transaction_id": parsed.transactionId,
                    "failure_reason": "PEY_REFERENCE_MISMATCH",
                },
            )
            if transitioned_mismatch and updated_mismatch:
                self._repo.record_charge_transition_metric(
                    tenant_id=tenant_id,
                    from_status=previous_status,
                    to_status=ChargeStatus.UNDER_REVIEW,
                    created_day_iso=created_day_iso,
                )
                self._enqueuer.enqueue(
                    WpCallbackMessage(
                        eventType="payment.under_review",
                        tenantId=tenant_id,
                        chargeId=charge_id,
                        wcOrderId=str(updated_mismatch["wc_order_id"]),
                        wcOrderNumber=str(updated_mismatch["wc_order_number"]),
                        amountCents=int(updated_mismatch["amount_cents"]),
                        peyCodiQrId=parsed.codiQrId,
                        peyTransactionId=parsed.transactionId,
                    )
                )
            self._repo.write_audit_log(
                tenant_id=tenant_id,
                actor="pey_webhook",
                action="charge.reference_mismatch",
                target_id=charge_id,
                result="UNDER_REVIEW",
                details={"webhookId": webhook_id, "receivedQrId": parsed.codiQrId},
            )
            return {"received": True, "status": ChargeStatus.UNDER_REVIEW.value}

        expected_cents = int(charge["amount_cents"])
        if received_cents != expected_cents:
            updated_amt, transitioned_amt = self._repo.transition_charge_status(
                tenant_id=tenant_id,
                charge_id=charge_id,
                to_status=ChargeStatus.UNDER_REVIEW,
                allowed_from=(
                    ChargeStatus.AWAITING_PAYMENT,
                    ChargeStatus.EXPIRED,
                    ChargeStatus.CANCELLED,
                ),
                extra_updates={
                    "pey_transaction_id": parsed.transactionId,
                    "failure_reason": "AMOUNT_MISMATCH",
                },
            )
            if transitioned_amt and updated_amt:
                self._repo.record_charge_transition_metric(
                    tenant_id=tenant_id,
                    from_status=previous_status,
                    to_status=ChargeStatus.UNDER_REVIEW,
                    created_day_iso=created_day_iso,
                )
                self._enqueuer.enqueue(
                    WpCallbackMessage(
                        eventType="payment.under_review",
                        tenantId=tenant_id,
                        chargeId=charge_id,
                        wcOrderId=str(updated_amt["wc_order_id"]),
                        wcOrderNumber=str(updated_amt["wc_order_number"]),
                        amountCents=received_cents,
                        peyCodiQrId=parsed.codiQrId,
                        peyTransactionId=parsed.transactionId,
                    )
                )
            self._repo.write_audit_log(
                tenant_id=tenant_id,
                actor="pey_webhook",
                action="charge.amount_mismatch",
                target_id=charge_id,
                result="UNDER_REVIEW",
                details={
                    "webhookId": webhook_id,
                    "expectedCents": expected_cents,
                    "receivedCents": received_cents,
                },
            )
            return {"received": True, "status": ChargeStatus.UNDER_REVIEW.value}

        paid_at_iso = iso_from_epoch(parsed.datePaid) if parsed.datePaid else utc_now_iso()
        tracking_key = parsed.metadata.trackingKey if parsed.metadata else None
        current_status = ChargeStatus(str(charge["status"]))

        # Handle duplicate payments on an already confirmed QR (documented by Pey)
        if current_status == ChargeStatus.CONFIRMED:
            if charge.get("pey_transaction_id") == parsed.transactionId:
                return {"received": True, "status": ChargeStatus.CONFIRMED.value, "idempotent": True}

            recorded = self._repo.record_overpayment(
                tenant_id=tenant_id,
                charge_id=charge_id,
                pey_transaction_id=parsed.transactionId,
                amount_cents=received_cents,
                paid_at=paid_at_iso,
            )
            if recorded:
                latest = self._repo.get_charge(tenant_id, charge_id) or charge
                self._repo.write_audit_log(
                    tenant_id=tenant_id,
                    actor="pey_webhook",
                    action="charge.overpayment_detected",
                    target_id=charge_id,
                    result="ALERT",
                    details={
                        "webhookId": webhook_id,
                        "transactionId": parsed.transactionId,
                        "amountCents": received_cents,
                    },
                )
                self._enqueuer.enqueue(
                    WpCallbackMessage(
                        eventType="payment.overpayment",
                        tenantId=tenant_id,
                        chargeId=charge_id,
                        wcOrderId=str(charge["wc_order_id"]),
                        wcOrderNumber=str(charge["wc_order_number"]),
                        amountCents=received_cents,
                        peyCodiQrId=parsed.codiQrId,
                        peyTransactionId=parsed.transactionId,
                        peyTrackingKey=tracking_key,
                        paidAt=paid_at_iso,
                        paidAfterExpiry=bool(charge.get("paid_after_expiry", False)),
                        overpaymentCount=int(latest.get("overpayment_count", 1)),
                    )
                )
            return {"received": True, "status": ChargeStatus.CONFIRMED.value, "overpayment": True}

        paid_after_expiry = current_status == ChargeStatus.EXPIRED
        updated, transitioned = self._repo.transition_charge_status(
            tenant_id=tenant_id,
            charge_id=charge_id,
            to_status=ChargeStatus.CONFIRMED,
            allowed_from=(
                ChargeStatus.AWAITING_PAYMENT,
                ChargeStatus.EXPIRED,
                ChargeStatus.CANCELLED,
            ),
            extra_updates={
                "pey_codi_qr_id": parsed.codiQrId,
                "pey_transaction_id": parsed.transactionId,
                "pey_tracking_key": tracking_key,
                "paid_at": paid_at_iso,
                "paid_after_expiry": paid_after_expiry,
            },
        )

        if transitioned and updated:
            day_iso = paid_at_iso[:10]
            self._repo.record_charge_transition_metric(
                tenant_id=tenant_id,
                from_status=current_status,
                to_status=ChargeStatus.CONFIRMED,
                created_day_iso=created_day_iso,
                paid_day_iso=day_iso,
                confirmed_cents=expected_cents,
            )
            queued = self._enqueuer.enqueue(
                WpCallbackMessage(
                    eventType="payment.confirmed",
                    tenantId=tenant_id,
                    chargeId=charge_id,
                    wcOrderId=str(updated["wc_order_id"]),
                    wcOrderNumber=str(updated["wc_order_number"]),
                    amountCents=expected_cents,
                    peyCodiQrId=parsed.codiQrId,
                    peyTransactionId=parsed.transactionId,
                    peyTrackingKey=tracking_key,
                    paidAt=paid_at_iso,
                    paidAfterExpiry=paid_after_expiry,
                )
            )
            if queued:
                self._repo.update_charge_callback_status(
                    tenant_id, charge_id, CallbackDeliveryStatus.QUEUED
                )
            self._repo.write_audit_log(
                tenant_id=tenant_id,
                actor="pey_webhook",
                action="charge.confirmed",
                target_id=charge_id,
                result="SUCCESS",
                details={
                    "webhookId": webhook_id,
                    "transactionId": parsed.transactionId,
                    "paidAfterExpiry": paid_after_expiry,
                },
            )
        return {"received": True, "status": str((updated or charge)["status"])}
