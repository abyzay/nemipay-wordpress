"""AWS Secrets Manager repository for per-tenant isolated credentials (BYOK)."""

from __future__ import annotations

import json
import time
from collections import OrderedDict
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from pydantic import BaseModel

from models.common import utc_now_epoch
from security.crypto_utils import is_valid_tenant_id


class TenantSecrets(BaseModel):
    pey_api_key: str | None = None
    pey_webhook_secret: str | None = None
    wp_client_secret_current: str
    wp_client_secret_previous: str | None = None
    wp_client_secret_previous_expires_at: int | None = None
    wp_callback_secret_current: str
    wp_callback_secret_previous: str | None = None
    wp_callback_secret_previous_expires_at: int | None = None

    def valid_client_secrets(self, now_epoch: int | None = None) -> list[str]:
        now = now_epoch if now_epoch is not None else utc_now_epoch()
        candidates = [self.wp_client_secret_current]
        if (
            self.wp_client_secret_previous
            and self.wp_client_secret_previous_expires_at is not None
            and now <= self.wp_client_secret_previous_expires_at
        ):
            candidates.append(self.wp_client_secret_previous)
        return candidates

    def valid_callback_secrets(self, now_epoch: int | None = None) -> list[str]:
        now = now_epoch if now_epoch is not None else utc_now_epoch()
        candidates = [self.wp_callback_secret_current]
        if (
            self.wp_callback_secret_previous
            and self.wp_callback_secret_previous_expires_at is not None
            and now <= self.wp_callback_secret_previous_expires_at
        ):
            candidates.append(self.wp_callback_secret_previous)
        return candidates


class SecretsRepository:
    """Stores and caches one KMS-encrypted Secrets Manager secret per tenant."""

    def __init__(
        self,
        env: str,
        region_name: str = "us-east-1",
        kms_key_id: str | None = None,
        endpoint_url: str | None = None,
        cache_ttl_seconds: int = 60,
        max_cache_entries: int = 256,
        refresh_cooldown_seconds: int = 15,
        client: Any | None = None,
    ) -> None:
        self._env = env
        self._kms_key_id = kms_key_id
        self._cache_ttl = max(0, cache_ttl_seconds)
        self._max_cache_entries = max(1, max_cache_entries)
        self._refresh_cooldown = max(0, refresh_cooldown_seconds)
        self._cache: OrderedDict[str, tuple[float, TenantSecrets]] = OrderedDict()
        self._last_forced_refresh: dict[str, float] = {}
        self._raw_cache: dict[str, tuple[float, str]] = {}
        self._client = client or boto3.client(
            "secretsmanager",
            region_name=region_name,
            endpoint_url=endpoint_url,
            config=Config(
                connect_timeout=3,
                read_timeout=10,
                max_pool_connections=20,
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )

    def secret_name(self, tenant_id: str) -> str:
        if not is_valid_tenant_id(tenant_id):
            raise ValueError("Invalid tenant_id format")
        return f"nemipay/{self._env}/tenants/{tenant_id}"

    def _cache_set(self, tenant_id: str, secrets_data: TenantSecrets) -> None:
        if self._cache_ttl <= 0:
            return
        now_mono = time.monotonic()
        expired_keys = [k for k, (exp, _) in self._cache.items() if now_mono >= exp]
        for k in expired_keys:
            self._cache.pop(k, None)
        if tenant_id in self._cache:
            self._cache.move_to_end(tenant_id)
        self._cache[tenant_id] = (now_mono + self._cache_ttl, secrets_data)
        while len(self._cache) > self._max_cache_entries:
            self._cache.popitem(last=False)

    def invalidate(self, tenant_id: str) -> None:
        self._cache.pop(tenant_id, None)
        self._last_forced_refresh.pop(tenant_id, None)

    def create_tenant_secrets(self, tenant_id: str, secrets_data: TenantSecrets) -> str:
        name = self.secret_name(tenant_id)
        kwargs: dict[str, Any] = {
            "Name": name,
            "SecretString": secrets_data.model_dump_json(),
            "Description": f"NemiPay tenant credentials for {tenant_id}",
        }
        if self._kms_key_id:
            kwargs["KmsKeyId"] = self._kms_key_id

        try:
            resp = self._client.create_secret(**kwargs)
            arn = str(resp["ARN"])
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceExistsException":
                resp = self._client.put_secret_value(
                    SecretId=name,
                    SecretString=secrets_data.model_dump_json(),
                )
                arn = str(resp["ARN"])
            else:
                raise

        self._cache_set(tenant_id, secrets_data)
        return arn

    def get_tenant_secrets(
        self,
        tenant_id: str,
        force_refresh: bool = False,
        respect_cooldown: bool = True,
    ) -> TenantSecrets | None:
        now_mono = time.monotonic()
        if self._cache_ttl > 0:
            cached = self._cache.get(tenant_id)
            if cached and now_mono < cached[0]:
                if not force_refresh:
                    self._cache.move_to_end(tenant_id)
                    return cached[1]
                last_forced = self._last_forced_refresh.get(tenant_id, 0.0)
                if (
                    respect_cooldown
                    and self._refresh_cooldown > 0
                    and (now_mono - last_forced) < self._refresh_cooldown
                ):
                    self._cache.move_to_end(tenant_id)
                    return cached[1]
            elif cached and now_mono >= cached[0]:
                self._cache.pop(tenant_id, None)

        if force_refresh:
            self._last_forced_refresh[tenant_id] = now_mono

        name = self.secret_name(tenant_id)
        try:
            resp = self._client.get_secret_value(SecretId=name)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in ("ResourceNotFoundException", "InvalidRequestException"):
                self._cache.pop(tenant_id, None)
                return None
            raise

        raw_str = resp.get("SecretString")
        if not raw_str:
            return None

        parsed = TenantSecrets.model_validate(json.loads(raw_str))
        self._cache_set(tenant_id, parsed)
        return parsed

    def update_tenant_secrets(self, tenant_id: str, updated: TenantSecrets) -> TenantSecrets:
        name = self.secret_name(tenant_id)
        self._client.put_secret_value(
            SecretId=name,
            SecretString=updated.model_dump_json(),
        )
        self._cache_set(tenant_id, updated)
        return updated

    def delete_tenant_secrets(self, tenant_id: str, force_delete: bool = False) -> None:
        name = self.secret_name(tenant_id)
        self.invalidate(tenant_id)
        kwargs: dict[str, Any] = {"SecretId": name}
        if force_delete:
            kwargs["ForceDeleteWithoutRecovery"] = True
        try:
            self._client.delete_secret(**kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code != "ResourceNotFoundException":
                raise

    def get_raw_secret_value(self, secret_id: str) -> str | None:
        now_mono = time.monotonic()
        if self._cache_ttl > 0:
            cached = self._raw_cache.get(secret_id)
            if cached and now_mono < cached[0]:
                return cached[1]
        try:
            resp = self._client.get_secret_value(SecretId=secret_id)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in ("ResourceNotFoundException", "InvalidRequestException"):
                return None
            raise
        raw = resp.get("SecretString")
        if raw and self._cache_ttl > 0:
            self._raw_cache[secret_id] = (now_mono + self._cache_ttl, str(raw))
        return str(raw) if raw else None
