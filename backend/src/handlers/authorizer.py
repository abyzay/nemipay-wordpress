"""API Gateway Lambda Request Authorizer validating HMAC signatures and anti-replay nonces."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from aws_lambda_powertools import Logger

from config import Settings
from repositories.dynamodb_repo import DynamoDBRepository
from repositories.secrets_repo import SecretsRepository
from security.crypto_utils import is_valid_tenant_id
from security.hmac_auth import HEADER_TENANT_ID, HmacAuthError, verify_hmac_request

logger = Logger(service="nemipay-authorizer")


@dataclass
class AuthorizerContainer:
    """Minimal dependency container for AuthorizerFn (avoids importing HTTP/service layers)."""

    repo: DynamoDBRepository
    secrets_repo: SecretsRepository

    @classmethod
    def build(cls, settings: Settings | None = None) -> AuthorizerContainer:
        cfg = settings or Settings.from_env()
        return cls(
            repo=DynamoDBRepository(
                table_name=cfg.dynamodb_table_name,
                region_name=cfg.aws_region,
                endpoint_url=cfg.dynamodb_endpoint_url,
            ),
            secrets_repo=SecretsRepository(
                env=cfg.env,
                region_name=cfg.aws_region,
                kms_key_id=cfg.kms_key_id,
                endpoint_url=cfg.secrets_endpoint_url,
                cache_ttl_seconds=cfg.secret_cache_ttl_seconds,
            ),
        )


_AUTH_CONTAINER: AuthorizerContainer | None = None


def get_authorizer_container() -> AuthorizerContainer:
    global _AUTH_CONTAINER
    if _AUTH_CONTAINER is None:
        _AUTH_CONTAINER = AuthorizerContainer.build()
    return _AUTH_CONTAINER


def reset_authorizer_container() -> None:
    global _AUTH_CONTAINER
    _AUTH_CONTAINER = None


def _build_policy(
    principal_id: str,
    effect: str,
    resource: str,
    tenant_id: str | None = None,
    content_sha256: str | None = None,
) -> dict[str, Any]:
    policy: dict[str, Any] = {
        "principalId": principal_id,
        "policyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Action": "execute-api:Invoke",
                    "Effect": effect,
                    "Resource": resource,
                }
            ],
        },
    }
    if tenant_id:
        ctx: dict[str, str] = {"tenantId": tenant_id}
        if content_sha256:
            ctx["contentSha256"] = content_sha256
        policy["context"] = ctx
    return policy


def _extract_path_with_query(event: dict[str, Any]) -> str:
    path = str(event.get("path") or "/")
    stage = (event.get("requestContext") or {}).get("stage")
    if stage and path.startswith(f"/{stage}/"):
        path = path[len(f"/{stage}") :]

    query_params = event.get("queryStringParameters") or {}
    if query_params:
        sorted_items = sorted((str(k), str(v)) for k, v in query_params.items() if v is not None)
        if sorted_items:
            return f"{path}?{urlencode(sorted_items)}"
    return path


def authorize_event(event: dict[str, Any], container: Any, now_epoch: int | None = None) -> dict[str, Any]:
    method_arn = str(event.get("methodArn") or "*")
    headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items() if v is not None}
    tenant_id = headers.get(HEADER_TENANT_ID, "").strip()

    if not tenant_id or not is_valid_tenant_id(tenant_id):
        return _build_policy("anonymous", "Deny", method_arn)

    secrets = container.secrets_repo.get_tenant_secrets(tenant_id)
    if not secrets:
        return _build_policy(tenant_id, "Deny", method_arn)

    method = str(event.get("httpMethod") or (event.get("requestContext") or {}).get("httpMethod") or "GET")
    path_with_query = _extract_path_with_query(event)
    raw_body = event["body"] if ("body" in event and event["body"] is not None) else None

    try:
        verified = verify_hmac_request(
            headers=headers,
            method=method,
            path_with_query=path_with_query,
            raw_body=raw_body,
            candidate_secrets=secrets.valid_client_secrets(now_epoch=now_epoch),
            now_epoch=now_epoch,
        )
    except HmacAuthError as exc:
        if exc.code == "INVALID_SIGNATURE":
            # Retry once with forced Secrets Manager refresh in case credentials were just rotated
            refreshed = container.secrets_repo.get_tenant_secrets(tenant_id, force_refresh=True)
            if refreshed:
                try:
                    verified = verify_hmac_request(
                        headers=headers,
                        method=method,
                        path_with_query=path_with_query,
                        raw_body=raw_body,
                        candidate_secrets=refreshed.valid_client_secrets(now_epoch=now_epoch),
                        now_epoch=now_epoch,
                    )
                except HmacAuthError:
                    logger.warning("HMAC authorization denied", extra={"tenant_id": tenant_id, "code": exc.code})
                    return _build_policy(tenant_id, "Deny", method_arn)
            else:
                return _build_policy(tenant_id, "Deny", method_arn)
        else:
            logger.warning("HMAC authorization denied", extra={"tenant_id": tenant_id, "code": exc.code})
            return _build_policy(tenant_id, "Deny", method_arn)

    if not container.repo.claim_request_nonce(verified.tenant_id, verified.nonce):
        logger.warning("Replay nonce rejected", extra={"tenant_id": verified.tenant_id})
        return _build_policy(verified.tenant_id, "Deny", method_arn)

    return _build_policy(
        verified.tenant_id,
        "Allow",
        method_arn,
        tenant_id=verified.tenant_id,
        content_sha256=verified.content_sha256,
    )


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return authorize_event(event, get_authorizer_container())
