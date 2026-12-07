"""Reconciliation service for on-demand checks and scheduled EventBridge sweeps."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from integrations.pey_client import PeyApiError, PeyClient
from models.api import WpCallbackMessage
from models.common import (
    CallbackDeliveryStatus,
    ChargeStatus,
    iso_from_epoch,
    pesos_to_cents,
    utc_now_epoch,
    utc_now_iso,
)
from repositories.dynamodb_repo import DynamoDBRepository
from repositories.secrets_repo import SecretsRepository
from services.exceptions import DomainError
from services.webhook_service import CallbackEnqueuer


def _parse_iso_epoch(iso_str: str) -> int:
    return int(datetime.fromisoformat(iso_str.replace("Z", "+00:00")).timestamp())


class ReconcileService:
    def __init__(
        self,
        repo: DynamoDBRepository,
        secrets_repo: SecretsRepository,
        pey_client: PeyClient,
        enqueuer: CallbackEnqueuer,
        grace_period_seconds: int = 30,
    ) -> None:
        self._repo = repo
        self._secrets = secrets_repo
        self._pey = pey_client
        self._enqueuer = enqueuer
        self._grace_seconds = grace_period_seconds

    def reconcile_single_charge(
        self,
        tenant_id: str,
        charge: dict[str, Any],
        now_epoch: int | None = None,
    ) -> dict[str, Any]:
        if str(charge.get("tenant_id", "")) != tenant_id:
            return charge
        now = now_epoch if now_epoch is not None else utc_now_epoch()
        charge_id = str(charge["charge_id"])
        status = ChargeStatus(str(charge["status"]))
        expires_epoch = _parse_iso_epoch(str(charge["expires_at"]))
        past_grace = now > (expires_epoch + self._grace_seconds)

        pey_qr_id = charge.get("pey_codi_qr_id")
        if not pey_qr_id:
            if status == ChargeStatus.CREATING:
                created_epoch = _parse_iso_epoch(str(charge["created_at"]))
                if now - created_epoch >= 60:
                    updated, transitioned = self._repo.transition_charge_status(
                        tenant_id=tenant_id,
                        charge_id=charge_id,
                        to_status=ChargeStatus.FAILED,
                        allowed_from=(ChargeStatus.CREATING,),
                        extra_updates={"failure_reason": "CREATION_TIMEOUT"},
                    )
                    if transitioned:
                        self._repo.record_charge_transition_metric(
                            tenant_id=tenant_id,
                            from_status=status,
                            to_status=ChargeStatus.FAILED,
                            created_day_iso=str(charge["created_at"])[:10],
                        )
                    return updated or charge
            elif status == ChargeStatus.AWAITING_PAYMENT and past_grace:
                updated, transitioned = self._repo.transition_charge_status(
                    tenant_id=tenant_id,
                    charge_id=charge_id,
                    to_status=ChargeStatus.EXPIRED,
                    allowed_from=(ChargeStatus.AWAITING_PAYMENT,),
                )
                if transitioned:
                    self._repo.record_charge_transition_metric(
                        tenant_id=tenant_id,
                        from_status=status,
                        to_status=ChargeStatus.EXPIRED,
                        created_day_iso=str(charge["created_at"])[:10],
                    )
                return updated or charge
            return charge

        secrets = self._secrets.get_tenant_secrets(tenant_id)
        if not secrets or not secrets.pey_api_key:
            return charge

        paid_tx = None
        next_token: str | None = None
        for _ in range(3):
            try:
                page = self._pey.get_codi_qr_transactions(
                    secrets.pey_api_key, str(pey_qr_id), next_token=next_token
                )
            except PeyApiError as exc:
                if exc.status_code == 404 and past_grace and status == ChargeStatus.AWAITING_PAYMENT:
                    updated, transitioned = self._repo.transition_charge_status(
                        tenant_id=tenant_id,
                        charge_id=charge_id,
                        to_status=ChargeStatus.EXPIRED,
                        allowed_from=(ChargeStatus.AWAITING_PAYMENT,),
                    )
                    if transitioned:
                        self._repo.record_charge_transition_metric(
                            tenant_id=tenant_id,
                            from_status=status,
                            to_status=ChargeStatus.EXPIRED,
                            created_day_iso=str(charge["created_at"])[:10],
                        )
                    return updated or charge
                raise DomainError(
                    502,
                    "PEY_UNAVAILABLE" if exc.is_retryable else "PEY_REJECTED",
                    exc.message,
                ) from exc

            paid_tx = next((tx for tx in page.items if tx.status == "PAID"), None)
            if paid_tx is not None or not page.nextToken:
                break
            next_token = page.nextToken
        if paid_tx is not None:
            received_cents = pesos_to_cents(paid_tx.amount)
            expected_cents = int(charge["amount_cents"])
            if received_cents != expected_cents:
                updated, transitioned = self._repo.transition_charge_status(
                    tenant_id=tenant_id,
                    charge_id=charge_id,
                    to_status=ChargeStatus.UNDER_REVIEW,
                    allowed_from=(
                        ChargeStatus.AWAITING_PAYMENT,
                        ChargeStatus.EXPIRED,
                        ChargeStatus.CANCELLED,
                    ),
                    extra_updates={
                        "pey_transaction_id": paid_tx.id,
                        "failure_reason": "AMOUNT_MISMATCH",
                    },
                )
                if transitioned and updated:
                    self._repo.record_charge_transition_metric(
                        tenant_id=tenant_id,
                        from_status=status,
                        to_status=ChargeStatus.UNDER_REVIEW,
                        created_day_iso=str(charge["created_at"])[:10],
                    )
                    self._enqueuer.enqueue(
                        WpCallbackMessage(
                            eventType="payment.under_review",
                            tenantId=tenant_id,
                            chargeId=charge_id,
                            wcOrderId=str(updated["wc_order_id"]),
                            wcOrderNumber=str(updated["wc_order_number"]),
                            amountCents=received_cents,
                            peyCodiQrId=str(pey_qr_id),
                            peyTransactionId=paid_tx.id,
                        )
                    )
                return updated or charge

            paid_at_iso = iso_from_epoch(paid_tx.datePaid) if paid_tx.datePaid else utc_now_iso()
            tracking_key = paid_tx.metadata.trackingKey if paid_tx.metadata else None
            paid_after_expiry = status == ChargeStatus.EXPIRED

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
                    "pey_transaction_id": paid_tx.id,
                    "pey_tracking_key": tracking_key,
                    "paid_at": paid_at_iso,
                    "paid_after_expiry": paid_after_expiry,
                },
            )
            if transitioned and updated:
                self._repo.record_charge_transition_metric(
                    tenant_id=tenant_id,
                    from_status=status,
                    to_status=ChargeStatus.CONFIRMED,
                    created_day_iso=str(charge["created_at"])[:10],
                    paid_day_iso=paid_at_iso[:10],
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
                        peyCodiQrId=str(pey_qr_id),
                        peyTransactionId=paid_tx.id,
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
                    actor="reconciler",
                    action="charge.confirmed_by_reconcile",
                    target_id=charge_id,
                    result="SUCCESS",
                    details={"transactionId": paid_tx.id, "paidAfterExpiry": paid_after_expiry},
                )
            return updated or charge

        if status == ChargeStatus.AWAITING_PAYMENT and past_grace:
            updated, transitioned = self._repo.transition_charge_status(
                tenant_id=tenant_id,
                charge_id=charge_id,
                to_status=ChargeStatus.EXPIRED,
                allowed_from=(ChargeStatus.AWAITING_PAYMENT,),
            )
            if transitioned:
                self._repo.record_charge_transition_metric(
                    tenant_id=tenant_id,
                    from_status=status,
                    to_status=ChargeStatus.EXPIRED,
                    created_day_iso=str(charge["created_at"])[:10],
                )
            return updated or charge

        return charge

    def run_scheduled_reconciliation(self, batch_size: int = 25) -> dict[str, int]:
        now = utc_now_epoch()
        scanned = 0
        transitioned = 0
        errors = 0

        for status in (ChargeStatus.CREATING, ChargeStatus.AWAITING_PAYMENT):
            raw_candidates = self._repo.list_charges_for_reconciliation(
                status, limit=max(batch_size, batch_size * 3)
            )
            # Fair round-robin interleaving across tenants so no single tenant starves others
            by_tenant: dict[str, list[dict[str, Any]]] = {}
            for item in raw_candidates:
                tid = str(item.get("tenant_id") or "")
                by_tenant.setdefault(tid, []).append(item)

            candidates: list[dict[str, Any]] = []
            while len(candidates) < batch_size and by_tenant:
                empty_tenants: list[str] = []
                for tid, queue in by_tenant.items():
                    if queue:
                        candidates.append(queue.pop(0))
                        if len(candidates) >= batch_size:
                            break
                    if not queue:
                        empty_tenants.append(tid)
                for tid in empty_tenants:
                    by_tenant.pop(tid, None)

            def _process(charge: dict[str, Any]) -> tuple[bool, bool]:
                tid = str(charge["tenant_id"])
                try:
                    before = str(charge["status"])
                    updated = self.reconcile_single_charge(tid, charge, now_epoch=now)
                    return str(updated["status"]) != before, False
                except Exception:
                    return False, True

            if candidates:
                scanned += len(candidates)
                with ThreadPoolExecutor(max_workers=min(5, len(candidates))) as pool:
                    for did_transition, had_error in pool.map(_process, candidates):
                        if did_transition:
                            transitioned += 1
                        if had_error:
                            errors += 1

        return {"scanned": scanned, "transitioned": transitioned, "errors": errors}
