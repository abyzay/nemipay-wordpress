"""API request/response and internal message Pydantic v2 models."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from models.common import (
    BankAccountCodiStatus,
    BankAccountEntity,
    BankAccountMode,
    CallbackDeliveryStatus,
    ChargeStatus,
)


class RegisterTenantRequest(BaseModel):
    siteUrl: str = Field(min_length=8, max_length=255)
    storeName: str = Field(min_length=1, max_length=120)
    wpVersion: str | None = Field(default=None, max_length=32)
    wcVersion: str | None = Field(default=None, max_length=32)
    pluginVersion: str | None = Field(default=None, max_length=32)


class RegisterTenantResponse(BaseModel):
    tenantId: str
    clientSecret: str
    callbackSecret: str
    webhookUrl: str
    createdAt: str


class UpdatePeyConfigRequest(BaseModel):
    peyApiKey: str | None = Field(default=None, min_length=8, max_length=512)
    peyWebhookSecret: str | None = Field(default=None, min_length=8, max_length=512)
    bankAccountMode: BankAccountMode | None = None
    siteUrl: str | None = Field(default=None, min_length=8, max_length=255)
    storeName: str | None = Field(default=None, min_length=1, max_length=120)
    checkoutTtlSeconds: int | None = Field(default=None, ge=360, le=86400)


class RotateCredentialsRequest(BaseModel):
    rotateClientSecret: bool = False
    rotateCallbackSecret: bool = False
    rotateWebhookToken: bool = False
    gracePeriodHours: int = Field(default=24, ge=1, le=168)


class RotateCredentialsResponse(BaseModel):
    tenantId: str
    clientSecret: str | None = None
    callbackSecret: str | None = None
    webhookUrl: str | None = None
    previousSecretExpiresAt: int | None = None
    rotatedAt: str


class RegisterBankAccountRequest(BaseModel):
    clabe: str = Field(pattern=r"^[0-9]{18}$")
    legalName: str = Field(min_length=3, max_length=120)
    entityType: BankAccountEntity
    taxId: str | None = Field(default=None, pattern=r"^[A-ZÑ&]{3,4}[0-9]{6}[A-Z0-9]{3}$")
    alias: str | None = Field(default=None, min_length=1, max_length=60)
    bankName: str | None = Field(default=None, min_length=1, max_length=40)

    @field_validator("taxId", mode="before")
    @classmethod
    def normalize_tax_id(cls, value: Any) -> str | None:
        if value is None:
            return None
        trimmed = str(value).strip().upper()
        return trimmed or None

    @field_validator("alias", "bankName", mode="before")
    @classmethod
    def normalize_optional_text(cls, value: Any) -> str | None:
        if value is None:
            return None
        trimmed = str(value).strip()
        return trimmed or None


class BankAccountDto(BaseModel):
    peyBankAccountId: str
    alias: str
    legalName: str
    clabeLast4: str
    bankName: str | None = None
    entityType: BankAccountEntity
    codiStatus: BankAccountCodiStatus
    errorMessage: str | None = None
    registeredAt: str
    activatedAt: str | None = None
    updatedAt: str


class CreateChargeRequest(BaseModel):
    wcOrderId: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    wcOrderNumber: str = Field(min_length=1, max_length=64)
    wcOrderKey: str = Field(min_length=1, max_length=128)
    amountCents: int = Field(gt=0)
    currency: Literal["MXN"] = "MXN"
    concept: str | None = Field(default=None, max_length=120)
    customerName: str | None = Field(default=None, max_length=120)
    customerEmail: str | None = Field(default=None, max_length=160)
    ttlSeconds: int | None = Field(default=None, ge=360, le=86400)


class ChargeDto(BaseModel):
    chargeId: str
    wcOrderId: str
    wcOrderNumber: str
    amountCents: int
    currency: str
    concept: str
    numRef: str
    status: ChargeStatus
    peyCodiQrId: str | None = None
    peyTransactionId: str | None = None
    peyTrackingKey: str | None = None
    qrString: str | None = None
    qrImage: str | None = None
    expiresAt: str
    paidAt: str | None = None
    paidAfterExpiry: bool = False
    failureReason: str | None = None
    overpaymentCount: int = 0
    wpCallbackStatus: CallbackDeliveryStatus = CallbackDeliveryStatus.NOT_QUEUED
    createdAt: str
    updatedAt: str


class TenantStatusDto(BaseModel):
    tenantId: str
    siteUrl: str
    storeName: str
    webhookUrl: str
    peyApiKeyConfigured: bool
    peyWebhookSecretConfigured: bool
    peyConnectivityOk: bool
    peyConnectivityMessage: str
    bankAccountMode: BankAccountMode
    bankAccount: BankAccountDto | None = None
    checkoutTtlSeconds: int
    lastWebhookAt: str | None = None
    readyForPayments: bool


class DailySeriesPointDto(BaseModel):
    date: str
    confirmedCount: int
    confirmedCents: int
    pendingCount: int
    failedCount: int
    expiredCount: int


class AnalyticsSummaryDto(BaseModel):
    todayCents: int
    todayCount: int
    weekCents: int
    weekCount: int
    monthCents: int
    monthCount: int
    totalConfirmedCount: int
    totalPendingCount: int
    totalFailedCount: int
    totalExpiredCount: int
    series: list[DailySeriesPointDto]
    recentCharges: list[ChargeDto]


class AuditLogDto(BaseModel):
    eventId: str
    timestamp: str
    actor: str
    action: str
    targetId: str | None = None
    result: str
    details: dict[str, Any] = Field(default_factory=dict)


class WpCallbackMessage(BaseModel):
    eventType: Literal["payment.confirmed", "payment.overpayment", "payment.under_review"]
    tenantId: str
    chargeId: str
    wcOrderId: str
    wcOrderNumber: str
    amountCents: int
    currency: Literal["MXN"] = "MXN"
    peyCodiQrId: str
    peyTransactionId: str
    peyTrackingKey: str | None = None
    paidAt: str | None = None
    paidAfterExpiry: bool = False
    overpaymentCount: int = 0
