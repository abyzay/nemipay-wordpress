"""Pydantic v2 models matching Pey CoDi OpenAPI 3.1.1 (version 2026-10-20)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from models.common import BankAccountCodiStatus, BankAccountEntity

MetadataScalar = str | int | float | bool | None


class PeyCreateQrRequest(BaseModel):
    amount: float = Field(ge=0)
    concept: str | None = Field(default=None, max_length=40)
    expiration: int = Field(default=600, ge=0)
    numRef: str = Field(default="0", pattern=r"^[0-9]{1,7}$")
    generateImage: bool = False
    bankAccountId: str | None = None
    metadata: dict[str, MetadataScalar] | None = None

    @field_validator("expiration")
    @classmethod
    def validate_expiration(cls, value: int) -> int:
        if value != 0 and value < 360:
            raise ValueError("expiration must be 0 or at least 360 seconds")
        return value

    @field_validator("metadata")
    @classmethod
    def validate_metadata(
        cls, value: dict[str, MetadataScalar] | None
    ) -> dict[str, MetadataScalar] | None:
        if value is None:
            return None
        if len(value) > 50:
            raise ValueError("metadata supports at most 50 key/value pairs")
        for key, item_val in value.items():
            if len(key) > 40:
                raise ValueError("metadata keys must be at most 40 characters")
            if item_val is not None and len(str(item_val)) > 500:
                raise ValueError("metadata values must be at most 500 characters")
        return value


class PeyCreateQrResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1)
    qrString: str = Field(min_length=1)
    qrImage: str | None = None


class PeyAmountBreakdown(BaseModel):
    model_config = ConfigDict(extra="allow")

    base: float | None = None
    tip: float | None = None
    fee: float | None = None


class PeyTransactionMetadata(BaseModel):
    model_config = ConfigDict(extra="allow")

    clabe: str | None = None
    bankCode: int | str | None = None
    accountType: int | str | None = None
    description: str | None = None
    trackingKey: str | None = None
    externalMetadata: dict[str, str] | None = None


class PeyTransactionItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1)
    status: Literal["PENDING", "PAID"]
    amount: float | int | str
    amountBreakdown: PeyAmountBreakdown | None = None
    currency: str | None = None
    paymentMethod: str | None = None
    payableType: str | None = None
    payableId: str | None = None
    description: str | None = None
    applicationFee: float | None = None
    dateCreated: int | None = None
    datePaid: int | None = None
    metadata: PeyTransactionMetadata | None = None


class PeyTransactionPage(BaseModel):
    model_config = ConfigDict(extra="allow")

    items: list[PeyTransactionItem] = Field(default_factory=list)
    nextToken: str | None = None


class PeyRegisterBankAccountRequest(BaseModel):
    alias: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    clabe: str = Field(pattern=r"^[0-9]{18}$")
    entity: BankAccountEntity
    taxId: str | None = Field(default=None, min_length=12, max_length=13)


class PeyRegisterBankAccountResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1)
    codiStatus: BankAccountCodiStatus


class PeyBankAccountResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1)
    alias: str | None = None
    name: str | None = None
    clabe: str | None = None
    entity: BankAccountEntity | None = None
    taxId: str | None = None
    codiStatus: BankAccountCodiStatus
    errorMessage: str | None = None
    dateCreated: int | None = None


class PeyQrWebhookPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["codi.qr.payment_received"]
    amount: float | int | str
    apiKeyId: str | None = None
    bankAccountId: str | None = None
    codiQrId: str = Field(min_length=1)
    concept: str | None = None
    datePaid: int | None = None
    numRef: str | None = None
    transactionId: str = Field(min_length=1)
    metadata: PeyTransactionMetadata | None = None


class PeyBankAccountWebhookPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["bank.account.updated"]
    bankAccountId: str = Field(min_length=1)
    name: str | None = None
    ownerType: str | None = None
    ownerId: str | None = None
    taxId: str | None = None
    codiStatus: BankAccountCodiStatus
    clabe: str | None = None
    entity: BankAccountEntity | None = None
