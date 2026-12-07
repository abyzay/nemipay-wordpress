"""Tenant onboarding, BYOK Secrets Manager management, bank account, and diagnostics."""

from __future__ import annotations

from config import Settings
from integrations.pey_client import PeyApiError, PeyClient
from models.api import (
    AuditLogDto,
    BankAccountDto,
    RegisterBankAccountRequest,
    RegisterTenantRequest,
    RegisterTenantResponse,
    RotateCredentialsRequest,
    RotateCredentialsResponse,
    TenantStatusDto,
    UpdatePeyConfigRequest,
)
from models.common import (
    BankAccountCodiStatus,
    BankAccountEntity,
    BankAccountMode,
    new_ulid,
    utc_now_epoch,
    utc_now_iso,
)
from models.pey import PeyRegisterBankAccountRequest
from repositories.dynamodb_repo import DynamoDBRepository
from repositories.secrets_repo import SecretsRepository, TenantSecrets
from security.crypto_utils import generate_secret, sha256_hex, validate_clabe_checksum
from security.sanitizer import mask_clabe
from security.ssrf import SsrfBlockedError, validate_callback_url
from services.exceptions import DomainError


def to_bank_account_dto(item: dict) -> BankAccountDto:
    return BankAccountDto(
        peyBankAccountId=str(item["pey_bank_account_id"]),
        alias=str(item["alias"]),
        legalName=str(item["legal_name"]),
        clabeLast4=str(item["clabe_last4"]),
        bankName=item.get("bank_name"),
        entityType=BankAccountEntity(str(item["entity"])),
        codiStatus=BankAccountCodiStatus(str(item["codi_status"])),
        errorMessage=item.get("error_message"),
        registeredAt=str(item["registered_at"]),
        activatedAt=item.get("activated_at"),
        updatedAt=str(item["updated_at"]),
    )


class TenantService:
    def __init__(
        self,
        settings: Settings,
        repo: DynamoDBRepository,
        secrets_repo: SecretsRepository,
        pey_client: PeyClient,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._secrets = secrets_repo
        self._pey = pey_client

    def _build_webhook_url(self, webhook_token: str) -> str:
        return f"{self._settings.api_public_base_url}/v1/webhooks/pey/{webhook_token}"

    def _ensure_active_tenant(self, profile: dict) -> None:
        if str(profile.get("status") or "ACTIVE").upper() != "ACTIVE":
            raise DomainError(403, "TENANT_SUSPENDED", "La cuenta del comercio no está activa.")

    def _validate_site_url(self, site_url: str) -> str:
        try:
            return validate_callback_url(
                site_url,
                allow_insecure_local=self._settings.allow_insecure_local_callbacks,
            )
        except SsrfBlockedError as exc:
            raise DomainError(400, "INVALID_SITE_URL", str(exc)) from exc

    def register_tenant(self, req: RegisterTenantRequest) -> RegisterTenantResponse:
        normalized_site = self._validate_site_url(req.siteUrl)

        site_hash = sha256_hex(normalized_site)[:24]
        if not self._repo.consume_rate_limit(
            "__public__", f"reg_site_{site_hash}", limit=5, window_seconds=3600
        ):
            raise DomainError(
                429,
                "RATE_LIMITED",
                "Demasiados intentos de registro para este sitio. Intenta más tarde.",
            )

        tenant_id = new_ulid()
        webhook_token = generate_secret("wh_", 24)
        webhook_token_hash = sha256_hex(webhook_token)
        client_secret = generate_secret("npcs_", 32)
        callback_secret = generate_secret("npcb_", 32)
        now_iso = utc_now_iso()

        secret_arn = self._secrets.create_tenant_secrets(
            tenant_id,
            TenantSecrets(
                wp_client_secret_current=client_secret,
                wp_callback_secret_current=callback_secret,
            ),
        )

        try:
            self._repo.create_tenant_profile(
                {
                    "tenant_id": tenant_id,
                    "site_url": normalized_site,
                    "store_name": req.storeName.strip(),
                    "wp_version": req.wpVersion,
                    "wc_version": req.wcVersion,
                    "plugin_version": req.pluginVersion,
                    "secret_arn": secret_arn,
                    "webhook_token_hash": webhook_token_hash,
                    "webhook_url": self._build_webhook_url(webhook_token),
                    "bank_account_mode": BankAccountMode.API_KEY_DEFAULT.value,
                    "active_pey_bank_account_id": None,
                    "checkout_ttl_seconds": self._settings.default_checkout_ttl_seconds,
                    "pey_api_key_configured": False,
                    "pey_webhook_secret_configured": False,
                    "last_webhook_at": None,
                    "status": "ACTIVE",
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            )
        except Exception:
            try:
                self._secrets.delete_tenant_secrets(tenant_id, force_delete=True)
            except Exception:
                pass
            raise

        self._repo.write_audit_log(
            tenant_id=tenant_id,
            actor="installer",
            action="tenant.registered",
            target_id=tenant_id,
            result="SUCCESS",
            details={"siteUrl": normalized_site, "storeName": req.storeName.strip()},
        )

        return RegisterTenantResponse(
            tenantId=tenant_id,
            clientSecret=client_secret,
            callbackSecret=callback_secret,
            webhookUrl=self._build_webhook_url(webhook_token),
            createdAt=now_iso,
        )

    def update_pey_config(self, tenant_id: str, req: UpdatePeyConfigRequest) -> TenantStatusDto:
        profile = self._repo.get_tenant_profile(tenant_id)
        if not profile:
            raise DomainError(404, "TENANT_NOT_FOUND", "Tenant not found.")
        self._ensure_active_tenant(profile)

        secrets = self._secrets.get_tenant_secrets(tenant_id, force_refresh=True, respect_cooldown=False)
        if not secrets:
            raise DomainError(500, "SECRETS_MISSING", "Tenant secret record is missing.")

        secret_changed = False
        profile_updates: dict = {}

        if req.siteUrl is not None:
            profile_updates["site_url"] = self._validate_site_url(req.siteUrl)

        if req.storeName is not None:
            profile_updates["store_name"] = req.storeName.strip()

        if req.bankAccountMode is not None:
            profile_updates["bank_account_mode"] = req.bankAccountMode.value

        if req.checkoutTtlSeconds is not None:
            profile_updates["checkout_ttl_seconds"] = req.checkoutTtlSeconds

        if req.peyApiKey is not None:
            secrets = secrets.model_copy(update={"pey_api_key": req.peyApiKey.strip()})
            profile_updates["pey_api_key_configured"] = True
            secret_changed = True

        if req.peyWebhookSecret is not None:
            secrets = secrets.model_copy(update={"pey_webhook_secret": req.peyWebhookSecret.strip()})
            profile_updates["pey_webhook_secret_configured"] = True
            secret_changed = True

        if secret_changed:
            self._secrets.update_tenant_secrets(tenant_id, secrets)

        if profile_updates:
            self._repo.update_tenant_profile(tenant_id, profile_updates)

        self._repo.write_audit_log(
            tenant_id=tenant_id,
            actor="merchant_admin",
            action="tenant.config_updated",
            target_id=tenant_id,
            result="SUCCESS",
            details={
                "peyApiKeyUpdated": req.peyApiKey is not None,
                "peyWebhookSecretUpdated": req.peyWebhookSecret is not None,
                "bankAccountMode": profile_updates.get("bank_account_mode"),
            },
        )

        return self.get_tenant_status(tenant_id, check_pey=req.peyApiKey is not None)

    def rotate_credentials(
        self, tenant_id: str, req: RotateCredentialsRequest
    ) -> RotateCredentialsResponse:
        if not (req.rotateClientSecret or req.rotateCallbackSecret or req.rotateWebhookToken):
            raise DomainError(
                400,
                "VALIDATION_ERROR",
                "At least one credential rotation flag must be true.",
            )

        profile = self._repo.get_tenant_profile(tenant_id)
        if not profile:
            raise DomainError(404, "TENANT_NOT_FOUND", "Tenant not found.")
        self._ensure_active_tenant(profile)

        secrets = self._secrets.get_tenant_secrets(tenant_id, force_refresh=True, respect_cooldown=False)
        if not secrets:
            raise DomainError(500, "SECRETS_MISSING", "Tenant secret record is missing.")

        now_epoch = utc_now_epoch()
        grace_until = now_epoch + req.gracePeriodHours * 3600

        new_client_secret: str | None = None
        new_callback_secret: str | None = None
        new_webhook_url: str | None = None

        updates: dict = {}
        if req.rotateClientSecret:
            new_client_secret = generate_secret("npcs_", 32)
            updates.update(
                {
                    "wp_client_secret_previous": secrets.wp_client_secret_current,
                    "wp_client_secret_previous_expires_at": grace_until,
                    "wp_client_secret_current": new_client_secret,
                }
            )

        if req.rotateCallbackSecret:
            new_callback_secret = generate_secret("npcb_", 32)
            updates.update(
                {
                    "wp_callback_secret_previous": secrets.wp_callback_secret_current,
                    "wp_callback_secret_previous_expires_at": grace_until,
                    "wp_callback_secret_current": new_callback_secret,
                }
            )

        if updates:
            updated_secrets = secrets.model_copy(update=updates)
            self._secrets.update_tenant_secrets(tenant_id, updated_secrets)

        if req.rotateWebhookToken:
            new_token = generate_secret("wh_", 24)
            new_webhook_url = self._build_webhook_url(new_token)
            self._repo.update_tenant_profile(
                tenant_id,
                {
                    "webhook_token_hash": sha256_hex(new_token),
                    "webhook_url": new_webhook_url,
                },
            )

        rotated_at = utc_now_iso()
        self._repo.write_audit_log(
            tenant_id=tenant_id,
            actor="merchant_admin",
            action="tenant.credentials_rotated",
            target_id=tenant_id,
            result="SUCCESS",
            details={
                "rotateClientSecret": req.rotateClientSecret,
                "rotateCallbackSecret": req.rotateCallbackSecret,
                "rotateWebhookToken": req.rotateWebhookToken,
                "gracePeriodHours": req.gracePeriodHours,
            },
        )

        return RotateCredentialsResponse(
            tenantId=tenant_id,
            clientSecret=new_client_secret,
            callbackSecret=new_callback_secret,
            webhookUrl=new_webhook_url,
            previousSecretExpiresAt=grace_until if updates else None,
            rotatedAt=rotated_at,
        )

    def register_bank_account(
        self, tenant_id: str, req: RegisterBankAccountRequest
    ) -> BankAccountDto:
        profile = self._repo.get_tenant_profile(tenant_id)
        if not profile:
            raise DomainError(404, "TENANT_NOT_FOUND", "Tenant not found.")
        self._ensure_active_tenant(profile)

        if not validate_clabe_checksum(req.clabe):
            raise DomainError(
                400,
                "INVALID_CLABE",
                "La CLABE de 18 dígitos no es válida (dígito verificador incorrecto).",
            )

        if not self._repo.consume_rate_limit(tenant_id, "register_bank_account", limit=5, window_seconds=3600):
            raise DomainError(
                429,
                "RATE_LIMITED",
                "Has realizado varios intentos de registro. Intenta de nuevo más tarde.",
            )

        secrets = self._secrets.get_tenant_secrets(tenant_id)
        if not secrets or not secrets.pey_api_key:
            raise DomainError(
                412,
                "PEY_API_KEY_REQUIRED",
                "Configura tu API Key de Pey antes de registrar una cuenta bancaria.",
            )

        alias = req.alias or req.bankName or f"Cuenta {mask_clabe(req.clabe)}"
        try:
            pey_resp = self._pey.register_bank_account(
                secrets.pey_api_key,
                PeyRegisterBankAccountRequest(
                    alias=alias,
                    name=req.legalName.strip(),
                    clabe=req.clabe,
                    entity=req.entityType,
                    taxId=req.taxId,
                ),
            )
        except PeyApiError as exc:
            self._repo.write_audit_log(
                tenant_id=tenant_id,
                actor="merchant_admin",
                action="bank_account.register_failed",
                target_id=None,
                result="FAILED",
                details={"status": exc.status_code, "errorType": exc.error_type, "clabe": mask_clabe(req.clabe)},
            )
            raise DomainError(
                502,
                "PEY_UNAVAILABLE" if exc.is_retryable else "PEY_REJECTED",
                exc.message,
            ) from exc

        now_iso = utc_now_iso()
        saved = self._repo.upsert_bank_account(
            tenant_id,
            {
                "pey_bank_account_id": pey_resp.id,
                "alias": alias,
                "legal_name": req.legalName.strip(),
                "clabe_last4": req.clabe[-4:],
                "bank_name": req.bankName,
                "entity": req.entityType.value,
                "codi_status": pey_resp.codiStatus.value,
                "error_message": None,
                "registered_at": now_iso,
                "activated_at": now_iso if pey_resp.codiStatus == BankAccountCodiStatus.ACTIVE else None,
            },
        )

        self._repo.update_tenant_profile(
            tenant_id,
            {
                "active_pey_bank_account_id": pey_resp.id,
                "bank_account_mode": BankAccountMode.REGISTERED_BANK_ACCOUNT.value,
            },
        )

        self._repo.write_audit_log(
            tenant_id=tenant_id,
            actor="merchant_admin",
            action="bank_account.registered",
            target_id=pey_resp.id,
            result="SUCCESS",
            details={"clabe": mask_clabe(req.clabe), "codiStatus": pey_resp.codiStatus.value},
        )
        return to_bank_account_dto(saved)

    def get_current_bank_account(self, tenant_id: str, sync: bool = False) -> BankAccountDto | None:
        current = self._repo.get_current_bank_account(tenant_id)
        if not current:
            return None

        if not sync:
            return to_bank_account_dto(current)

        if not self._repo.consume_rate_limit(tenant_id, "sync_bank_account", limit=10, window_seconds=60):
            raise DomainError(
                429,
                "RATE_LIMITED",
                "Espera unos segundos antes de volver a consultar el estatus bancario.",
            )

        secrets = self._secrets.get_tenant_secrets(tenant_id)
        if not secrets or not secrets.pey_api_key:
            raise DomainError(412, "PEY_API_KEY_REQUIRED", "API Key de Pey no configurada.")

        pey_ba_id = str(current["pey_bank_account_id"])
        try:
            remote = self._pey.get_bank_account(secrets.pey_api_key, pey_ba_id)
        except PeyApiError as exc:
            raise DomainError(
                502,
                "PEY_UNAVAILABLE" if exc.is_retryable else "PEY_REJECTED",
                exc.message,
            ) from exc

        updated = (
            self._repo.update_bank_account_status(
                tenant_id=tenant_id,
                pey_bank_account_id=pey_ba_id,
                codi_status=remote.codiStatus,
                error_message=remote.errorMessage,
            )
            or current
        )
        return to_bank_account_dto(updated)

    def get_tenant_status(self, tenant_id: str, check_pey: bool = True) -> TenantStatusDto:
        profile = self._repo.get_tenant_profile(tenant_id)
        if not profile:
            raise DomainError(404, "TENANT_NOT_FOUND", "Tenant not found.")
        self._ensure_active_tenant(profile)

        secrets = self._secrets.get_tenant_secrets(tenant_id)
        has_api_key = bool(secrets and secrets.pey_api_key)
        has_webhook_secret = bool(secrets and secrets.pey_webhook_secret)

        pey_ok = bool(profile.get("pey_connectivity_ok", False))
        pey_msg = str(
            profile.get("pey_connectivity_message")
            or ("API Key de Pey no configurada." if not has_api_key else "Conectividad pendiente de verificación.")
        )
        if not has_api_key:
            pey_ok = False
            pey_msg = "API Key de Pey no configurada."
        elif check_pey and secrets and secrets.pey_api_key:
            try:
                self._pey.get_api_key_transactions(secrets.pey_api_key)
                pey_ok = True
                pey_msg = "Conexión verificada con Pey CoDi API."
            except PeyApiError as exc:
                pey_ok = False
                pey_msg = f"Error al validar API Key en Pey ({exc.status_code}): {exc.message}"
            try:
                self._repo.update_tenant_profile(
                    tenant_id,
                    {
                        "pey_connectivity_ok": pey_ok,
                        "pey_connectivity_message": pey_msg,
                        "pey_connectivity_checked_at": utc_now_iso(),
                    },
                )
            except Exception:
                pass

        mode = BankAccountMode(
            str(profile.get("bank_account_mode") or BankAccountMode.API_KEY_DEFAULT.value)
        )
        bank_account_item = self._repo.get_current_bank_account(tenant_id, profile=profile)
        bank_dto: BankAccountDto | None = None
        if bank_account_item:
            if (
                check_pey
                and has_api_key
                and pey_ok
                and secrets
                and secrets.pey_api_key
                and bank_account_item.get("codi_status") != BankAccountCodiStatus.ACTIVE.value
            ):
                try:
                    remote = self._pey.get_bank_account(
                        secrets.pey_api_key, str(bank_account_item["pey_bank_account_id"])
                    )
                    bank_account_item = (
                        self._repo.update_bank_account_status(
                            tenant_id=tenant_id,
                            pey_bank_account_id=str(bank_account_item["pey_bank_account_id"]),
                            codi_status=remote.codiStatus,
                            error_message=remote.errorMessage,
                        )
                        or bank_account_item
                    )
                except PeyApiError:
                    pass
            bank_dto = to_bank_account_dto(bank_account_item)

        bank_ready = True
        if mode == BankAccountMode.REGISTERED_BANK_ACCOUNT:
            bank_ready = bank_dto is not None and bank_dto.codiStatus == BankAccountCodiStatus.ACTIVE

        ready = bool(has_api_key and has_webhook_secret and pey_ok and bank_ready)

        return TenantStatusDto(
            tenantId=tenant_id,
            siteUrl=str(profile["site_url"]),
            storeName=str(profile["store_name"]),
            webhookUrl=str(profile["webhook_url"]),
            peyApiKeyConfigured=has_api_key,
            peyWebhookSecretConfigured=has_webhook_secret,
            peyConnectivityOk=pey_ok,
            peyConnectivityMessage=pey_msg,
            bankAccountMode=mode,
            bankAccount=bank_dto,
            checkoutTtlSeconds=int(
                profile.get("checkout_ttl_seconds") or self._settings.default_checkout_ttl_seconds
            ),
            lastWebhookAt=profile.get("last_webhook_at"),
            readyForPayments=ready,
        )

    def list_audit_logs(self, tenant_id: str, limit: int = 50) -> list[AuditLogDto]:
        rows = self._repo.list_audit_logs(tenant_id, limit=limit)
        return [
            AuditLogDto(
                eventId=str(row["event_id"]),
                timestamp=str(row["timestamp"]),
                actor=str(row["actor"]),
                action=str(row["action"]),
                targetId=row.get("target_id"),
                result=str(row["result"]),
                details=dict(row.get("details") or {}),
            )
            for row in rows
        ]
