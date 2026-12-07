"""Charge lifecycle service: idempotent CoDi QR creation, status sync, listing, and cancellation."""

from __future__ import annotations

import json
from typing import Any

from config import Settings
from integrations.pey_client import PeyApiError, PeyClient
from models.api import ChargeDto, CreateChargeRequest
from models.common import (
    BankAccountCodiStatus,
    BankAccountMode,
    CallbackDeliveryStatus,
    ChargeStatus,
    cents_to_pesos,
    iso_from_epoch,
    new_ulid,
    normalize_codi_concept,
    normalize_num_ref,
    utc_now_epoch,
)
from models.pey import PeyCreateQrRequest
from repositories.dynamodb_repo import DynamoDBRepository
from repositories.secrets_repo import SecretsRepository
from security.crypto_utils import is_valid_resource_id, is_valid_uuid, sha256_hex
from services.exceptions import DomainError
from services.reconcile_service import ReconcileService


def to_charge_dto(item: dict[str, Any], include_qr: bool = True) -> ChargeDto:
    return ChargeDto(
        chargeId=str(item["charge_id"]),
        wcOrderId=str(item["wc_order_id"]),
        wcOrderNumber=str(item["wc_order_number"]),
        amountCents=int(item["amount_cents"]),
        currency=str(item.get("currency", "MXN")),
        concept=str(item["concept"]),
        numRef=str(item.get("num_ref", "0")),
        status=ChargeStatus(str(item["status"])),
        peyCodiQrId=item.get("pey_codi_qr_id"),
        peyTransactionId=item.get("pey_transaction_id"),
        peyTrackingKey=item.get("pey_tracking_key"),
        qrString=item.get("qr_string") if include_qr else None,
        qrImage=item.get("qr_image") if include_qr else None,
        expiresAt=str(item["expires_at"]),
        paidAt=item.get("paid_at"),
        paidAfterExpiry=bool(item.get("paid_after_expiry", False)),
        failureReason=item.get("failure_reason"),
        overpaymentCount=int(item.get("overpayment_count", 0)),
        wpCallbackStatus=CallbackDeliveryStatus(
            str(item.get("wp_callback_status") or CallbackDeliveryStatus.NOT_QUEUED.value)
        ),
        createdAt=str(item["created_at"]),
        updatedAt=str(item["updated_at"]),
    )


class ChargeService:
    def __init__(
        self,
        settings: Settings,
        repo: DynamoDBRepository,
        secrets_repo: SecretsRepository,
        pey_client: PeyClient,
        reconcile_service: ReconcileService,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._secrets = secrets_repo
        self._pey = pey_client
        self._reconcile = reconcile_service

    def create_charge(
        self,
        tenant_id: str,
        idempotency_key: str,
        req: CreateChargeRequest,
    ) -> tuple[ChargeDto, bool]:
        if not is_valid_uuid(idempotency_key):
            raise DomainError(
                400,
                "INVALID_IDEMPOTENCY_KEY",
                "El header Idempotency-Key debe ser un UUID válido.",
            )

        if req.amountCents < self._settings.min_charge_cents or req.amountCents > self._settings.max_charge_cents:
            raise DomainError(
                400,
                "AMOUNT_OUT_OF_RANGE",
                f"El importe debe estar entre {cents_to_pesos(self._settings.min_charge_cents):.2f} y {cents_to_pesos(self._settings.max_charge_cents):.2f} MXN.",
            )

        canonical_payload = json.dumps(
            {
                "wcOrderId": req.wcOrderId,
                "amountCents": req.amountCents,
                "currency": req.currency,
                "concept": req.concept or "",
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        request_hash = sha256_hex(canonical_payload)

        existing_lock = self._repo.get_idempotency_lock(tenant_id, idempotency_key)
        if existing_lock:
            if existing_lock["request_hash"] != request_hash:
                raise DomainError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "La llave de idempotencia ya fue usada con datos distintos.",
                )
            existing_charge = self._repo.get_charge(tenant_id, str(existing_lock["charge_id"]))
            if existing_charge:
                if (
                    str(existing_charge.get("status")) == ChargeStatus.CREATING.value
                    and not existing_charge.get("pey_codi_qr_id")
                ):
                    raise DomainError(
                        503,
                        "CHARGE_CREATION_IN_PROGRESS",
                        "La creación del QR CoDi sigue pendiente. Reintenta en unos segundos.",
                        details={"chargeId": str(existing_charge["charge_id"])},
                    )
                if existing_charge.get("qr_image") is None and existing_charge.get("pey_codi_qr_id"):
                    existing_charge["qr_image"] = self._repo.get_charge_qr_image(
                        tenant_id, str(existing_charge["charge_id"])
                    )
                return to_charge_dto(existing_charge), False

        if not self._repo.consume_rate_limit(tenant_id, "create_charge", limit=30, window_seconds=60):
            raise DomainError(
                429,
                "RATE_LIMITED",
                "Demasiados cobros en el último minuto. Intenta en unos segundos.",
            )

        profile = self._repo.get_tenant_profile(tenant_id)
        if not profile:
            raise DomainError(404, "TENANT_NOT_FOUND", "Tenant not found.")
        if str(profile.get("status") or "ACTIVE").upper() != "ACTIVE":
            raise DomainError(403, "TENANT_SUSPENDED", "La cuenta del comercio no está activa.")

        secrets = self._secrets.get_tenant_secrets(tenant_id)
        if not secrets or not secrets.pey_api_key:
            raise DomainError(
                412,
                "PEY_NOT_CONFIGURED",
                "El comercio aún no ha configurado su API Key de Pey.",
            )

        bank_mode = BankAccountMode(
            str(profile.get("bank_account_mode") or BankAccountMode.API_KEY_DEFAULT.value)
        )
        bank_account_id: str | None = None
        if bank_mode == BankAccountMode.REGISTERED_BANK_ACCOUNT:
            bank_account = self._repo.get_current_bank_account(tenant_id)
            if not bank_account:
                raise DomainError(
                    412,
                    "BANK_ACCOUNT_NOT_CONFIGURED",
                    "Registra tu cuenta CLABE para empezar a cobrar con CoDi.",
                )
            if bank_account.get("codi_status") != BankAccountCodiStatus.ACTIVE.value:
                raise DomainError(
                    412,
                    "BANK_ACCOUNT_NOT_ACTIVE",
                    f"La cuenta bancaria aún no está activa en Banxico (estatus: {bank_account.get('codi_status')}).",
                    details={"codiStatus": bank_account.get("codi_status")},
                )
            bank_account_id = str(bank_account["pey_bank_account_id"])

        ttl_seconds = req.ttlSeconds or int(
            profile.get("checkout_ttl_seconds") or self._settings.default_checkout_ttl_seconds
        )
        ttl_seconds = max(360, min(86400, ttl_seconds))

        now_epoch = utc_now_epoch()
        now_iso = iso_from_epoch(now_epoch)
        expires_at = iso_from_epoch(now_epoch + ttl_seconds)
        charge_id = new_ulid()
        concept = normalize_codi_concept(req.concept or f"Pedido #{req.wcOrderNumber}")
        num_ref = normalize_num_ref(req.wcOrderNumber or req.wcOrderId)

        charge_item: dict[str, Any] = {
            "charge_id": charge_id,
            "wc_order_id": req.wcOrderId,
            "wc_order_number": req.wcOrderNumber,
            "wc_order_key_hash": sha256_hex(req.wcOrderKey),
            "amount_cents": req.amountCents,
            "currency": req.currency,
            "concept": concept,
            "num_ref": num_ref,
            "status": ChargeStatus.CREATING.value,
            "idempotency_key": idempotency_key,
            "request_hash": request_hash,
            "pey_codi_qr_id": None,
            "pey_transaction_id": None,
            "pey_tracking_key": None,
            "qr_string": None,
            "expires_at": expires_at,
            "paid_at": None,
            "paid_after_expiry": False,
            "failure_reason": None,
            "overpayment_count": 0,
            "wp_callback_status": CallbackDeliveryStatus.NOT_QUEUED.value,
            "created_at": now_iso,
            "updated_at": now_iso,
        }

        created_record, inserted = self._repo.create_charge_with_idempotency(
            tenant_id=tenant_id,
            charge_item=charge_item,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        if not inserted:
            race_lock = self._repo.get_idempotency_lock(tenant_id, idempotency_key)
            if race_lock and race_lock["request_hash"] != request_hash:
                raise DomainError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "La llave de idempotencia ya fue usada con datos distintos.",
                )
            if race_lock:
                existing_charge = self._repo.get_charge(tenant_id, str(race_lock["charge_id"]))
                if existing_charge:
                    if (
                        str(existing_charge.get("status")) == ChargeStatus.CREATING.value
                        and not existing_charge.get("pey_codi_qr_id")
                    ):
                        raise DomainError(
                            503,
                            "CHARGE_CREATION_IN_PROGRESS",
                            "La creación del QR CoDi sigue pendiente. Reintenta en unos segundos.",
                            details={"chargeId": str(existing_charge["charge_id"])},
                        )
                    if existing_charge.get("qr_image") is None and existing_charge.get("pey_codi_qr_id"):
                        existing_charge["qr_image"] = self._repo.get_charge_qr_image(
                            tenant_id, str(existing_charge["charge_id"])
                        )
                    return to_charge_dto(existing_charge), False
            raise DomainError(409, "CONCURRENT_CONFLICT", "Conflicto concurrente al crear cobro.")

        try:
            pey_qr = self._pey.create_codi_qr(
                secrets.pey_api_key,
                PeyCreateQrRequest(
                    amount=cents_to_pesos(req.amountCents),
                    concept=concept,
                    expiration=ttl_seconds,
                    numRef=num_ref,
                    generateImage=True,
                    bankAccountId=bank_account_id,
                    metadata={
                        "chargeId": charge_id,
                        "tenantId": tenant_id,
                        "wcOrderId": req.wcOrderId,
                        "wcOrderNumber": req.wcOrderNumber,
                    },
                ),
            )
        except PeyApiError as exc:
            if not exc.is_retryable:
                self._repo.transition_charge_status(
                    tenant_id=tenant_id,
                    charge_id=charge_id,
                    to_status=ChargeStatus.FAILED,
                    allowed_from=(ChargeStatus.CREATING,),
                    extra_updates={"failure_reason": f"PEY_{exc.error_type}"},
                )
                self._repo.increment_daily_metric(tenant_id, now_iso[:10], failed_delta=1)
                self._repo.write_audit_log(
                    tenant_id=tenant_id,
                    actor="system",
                    action="charge.pey_rejected",
                    target_id=charge_id,
                    result="FAILED",
                    details={"status": exc.status_code, "errorType": exc.error_type},
                )
                code = "PEY_CODI_NOT_ENABLED" if exc.error_type == "INVALID_STATE" else "PEY_REJECTED"
                raise DomainError(502, code, exc.message, details={"chargeId": charge_id}) from exc

            self._repo.write_audit_log(
                tenant_id=tenant_id,
                actor="system",
                action="charge.pey_uncertain",
                target_id=charge_id,
                result="RETRY_PENDING",
                details={"status": exc.status_code, "errorType": exc.error_type},
            )
            raise DomainError(
                502,
                "PEY_UNCERTAIN",
                "La creación del QR quedó pendiente de confirmación en Pey.",
                details={"chargeId": charge_id},
            ) from exc

        if pey_qr.qrImage:
            self._repo.put_charge_qr_image(
                tenant_id=tenant_id,
                charge_id=charge_id,
                qr_image=pey_qr.qrImage,
                ttl_epoch=now_epoch + ttl_seconds + 86400,
            )

        updated, _ = self._repo.transition_charge_status(
            tenant_id=tenant_id,
            charge_id=charge_id,
            to_status=ChargeStatus.AWAITING_PAYMENT,
            allowed_from=(ChargeStatus.CREATING,),
            extra_updates={
                "pey_codi_qr_id": pey_qr.id,
                "qr_string": pey_qr.qrString,
            },
        )
        self._repo.increment_daily_metric(tenant_id, now_iso[:10], pending_delta=1)
        self._repo.write_audit_log(
            tenant_id=tenant_id,
            actor="checkout",
            action="charge.created",
            target_id=charge_id,
            result="SUCCESS",
            details={
                "wcOrderId": req.wcOrderId,
                "amountCents": req.amountCents,
                "peyCodiQrId": pey_qr.id,
            },
        )
        dto_source = dict(updated or created_record)
        if pey_qr.qrImage:
            dto_source["qr_image"] = pey_qr.qrImage
        return to_charge_dto(dto_source), True

    def get_charge(self, tenant_id: str, charge_id: str, sync: bool = False) -> ChargeDto:
        if not is_valid_resource_id(charge_id):
            raise DomainError(400, "INVALID_CHARGE_ID", "Identificador de cobro inválido.")
        charge = self._repo.get_charge(tenant_id, charge_id)
        if not charge:
            raise DomainError(404, "CHARGE_NOT_FOUND", "Cobro no encontrado.")

        if not sync:
            if charge.get("qr_image") is None and charge.get("pey_codi_qr_id"):
                charge["qr_image"] = self._repo.get_charge_qr_image(tenant_id, charge_id)
            return to_charge_dto(charge)

        current_status = ChargeStatus(str(charge["status"]))
        if current_status in (ChargeStatus.CONFIRMED, ChargeStatus.FAILED, ChargeStatus.UNDER_REVIEW):
            if charge.get("qr_image") is None and charge.get("pey_codi_qr_id"):
                charge["qr_image"] = self._repo.get_charge_qr_image(tenant_id, charge_id)
            return to_charge_dto(charge)

        claimed = self._repo.claim_check_turn(
            tenant_id,
            charge_id,
            min_interval_seconds=self._settings.min_check_interval_seconds,
        )
        if not claimed:
            if charge.get("qr_image") is None and charge.get("pey_codi_qr_id"):
                charge["qr_image"] = self._repo.get_charge_qr_image(tenant_id, charge_id)
            return to_charge_dto(charge)

        reconciled = self._reconcile.reconcile_single_charge(tenant_id, charge)
        if reconciled.get("qr_image") is None and reconciled.get("pey_codi_qr_id"):
            reconciled["qr_image"] = self._repo.get_charge_qr_image(tenant_id, charge_id)
        return to_charge_dto(reconciled)

    def list_charges(
        self,
        tenant_id: str,
        status: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        query_text: str | None = None,
        limit: int = 25,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        try:
            items, next_cursor = self._repo.list_charges(
                tenant_id=tenant_id,
                status=status,
                date_from=date_from,
                date_to=date_to,
                query_text=query_text,
                limit=limit,
                cursor=cursor,
            )
        except ValueError as exc:
            code = str(exc)
            if code == "INVALID_CURSOR":
                raise DomainError(400, "INVALID_CURSOR", "El cursor de paginación es inválido.") from exc
            if code == "INVALID_STATUS":
                raise DomainError(400, "INVALID_STATUS", "El estado solicitado es inválido.") from exc
            raise DomainError(400, "VALIDATION_ERROR", "Parámetros de consulta inválidos.") from exc
        return {
            "items": [to_charge_dto(item, include_qr=False).model_dump() for item in items],
            "nextCursor": next_cursor,
        }

    def cancel_charge(self, tenant_id: str, charge_id: str) -> ChargeDto:
        if not is_valid_resource_id(charge_id):
            raise DomainError(400, "INVALID_CHARGE_ID", "Identificador de cobro inválido.")
        charge = self._repo.get_charge(tenant_id, charge_id)
        if not charge:
            raise DomainError(404, "CHARGE_NOT_FOUND", "Cobro no encontrado.")

        current = ChargeStatus(str(charge["status"]))
        if current == ChargeStatus.CANCELLED:
            return to_charge_dto(charge)
        if current != ChargeStatus.AWAITING_PAYMENT:
            raise DomainError(
                409,
                "INVALID_CHARGE_STATE",
                f"No se puede cancelar un cobro en estado {current.value}.",
            )

        # Check Pey first to ensure a real payment did not already settle
        reconciled = self._reconcile.reconcile_single_charge(tenant_id, charge)
        if ChargeStatus(str(reconciled["status"])) != ChargeStatus.AWAITING_PAYMENT:
            return to_charge_dto(reconciled)

        updated, transitioned = self._repo.transition_charge_status(
            tenant_id=tenant_id,
            charge_id=charge_id,
            to_status=ChargeStatus.CANCELLED,
            allowed_from=(ChargeStatus.AWAITING_PAYMENT,),
            extra_updates={"failure_reason": "CANCELLED_BY_MERCHANT"},
        )
        if transitioned:
            self._repo.record_charge_transition_metric(
                tenant_id=tenant_id,
                from_status=current,
                to_status=ChargeStatus.CANCELLED,
                created_day_iso=str(charge["created_at"])[:10],
            )
            self._repo.write_audit_log(
                tenant_id=tenant_id,
                actor="merchant_admin",
                action="charge.cancelled",
                target_id=charge_id,
                result="SUCCESS",
            )
        return to_charge_dto(updated or reconciled)
