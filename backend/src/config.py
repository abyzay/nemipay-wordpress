"""Environment configuration for NemiPay backend."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _optional_env(name: str) -> str | None:
    value = os.getenv(name)
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _int_env(name: str, default: int) -> int:
    raw = _optional_env(name)
    if raw is None:
        return default
    return int(raw)


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings loaded from environment variables."""

    env: str
    dynamodb_table_name: str
    aws_region: str
    kms_key_id: str | None
    pey_base_url: str
    api_public_base_url: str
    wp_callback_queue_url: str | None
    registration_token: str | None
    registration_token_secret_arn: str | None
    min_charge_cents: int
    max_charge_cents: int
    default_checkout_ttl_seconds: int
    min_check_interval_seconds: int
    secret_cache_ttl_seconds: int
    allow_insecure_local_callbacks: bool
    dynamodb_endpoint_url: str | None
    secrets_endpoint_url: str | None
    sqs_endpoint_url: str | None

    @classmethod
    def from_env(cls) -> Settings:
        env_name = _optional_env("ENV") or "dev"
        allow_insecure_raw = (_optional_env("ALLOW_INSECURE_LOCAL_CALLBACKS") or "false").lower()
        allow_insecure = env_name == "local" and allow_insecure_raw == "true"

        return cls(
            env=env_name,
            dynamodb_table_name=_optional_env("DYNAMODB_TABLE_NAME") or f"nemipay-core-{env_name}",
            aws_region=_optional_env("AWS_REGION") or "us-east-1",
            kms_key_id=_optional_env("KMS_KEY_ID"),
            pey_base_url=(_optional_env("PEY_BASE_URL") or "https://api.pey.mx").rstrip("/"),
            api_public_base_url=(
                _optional_env("API_PUBLIC_BASE_URL") or "http://localhost:8001"
            ).rstrip("/"),
            wp_callback_queue_url=_optional_env("WP_CALLBACK_QUEUE_URL"),
            registration_token=_optional_env("REGISTRATION_TOKEN"),
            registration_token_secret_arn=_optional_env("REGISTRATION_TOKEN_SECRET_ARN"),
            min_charge_cents=_int_env("MIN_CHARGE_CENTS", 1),
            max_charge_cents=_int_env("MAX_CHARGE_CENTS", 1_250_000),
            default_checkout_ttl_seconds=_int_env("DEFAULT_CHECKOUT_TTL_SECONDS", 600),
            min_check_interval_seconds=_int_env("MIN_CHECK_INTERVAL_SECONDS", 10),
            secret_cache_ttl_seconds=_int_env("SECRET_CACHE_TTL_SECONDS", 60),
            allow_insecure_local_callbacks=allow_insecure,
            dynamodb_endpoint_url=_optional_env("DYNAMODB_ENDPOINT_URL"),
            secrets_endpoint_url=_optional_env("SECRETS_ENDPOINT_URL"),
            sqs_endpoint_url=_optional_env("SQS_ENDPOINT_URL"),
        )
