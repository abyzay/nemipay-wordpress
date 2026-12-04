"""Pytest fixtures providing isolated moto DynamoDB, Secrets Manager, SQS, and two tenants."""

from __future__ import annotations

import base64
import json
import os
import secrets
import socket
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws
from standardwebhooks.webhooks import Webhook

from config import Settings
from handlers.container import AppContainer
from models.api import RegisterTenantRequest, UpdatePeyConfigRequest
from models.common import BankAccountMode
from security.hmac_auth import sign_request


@dataclass
class RegisteredTenantFixture:
    tenant_id: str
    client_secret: str
    callback_secret: str
    webhook_url: str
    webhook_token: str
    pey_api_key: str
    pey_webhook_secret: str
    site_url: str


def generate_whsec() -> str:
    raw = secrets.token_bytes(32)
    return "whsec_" + base64.b64encode(raw).decode("ascii")


def sign_standard_webhook(secret: str, webhook_id: str, timestamp: int, raw_body: str) -> dict[str, str]:
    wh = Webhook(secret)
    sig = wh.sign(webhook_id, datetime.fromtimestamp(timestamp, tz=UTC), raw_body)
    return {
        "webhook-id": webhook_id,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": sig,
    }


def make_apigw_event(
    method: str,
    path: str,
    tenant_id: str | None = None,
    body: dict | str | None = None,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    path_params: dict[str, str] | None = None,
) -> dict:
    raw_body = ""
    if isinstance(body, dict):
        raw_body = json.dumps(body, separators=(",", ":"))
    elif isinstance(body, str):
        raw_body = body

    req_context: dict = {"stage": "test"}
    if tenant_id:
        req_context["authorizer"] = {"tenantId": tenant_id, "principalId": tenant_id}

    return {
        "httpMethod": method.upper(),
        "path": path,
        "headers": headers or {},
        "queryStringParameters": query,
        "pathParameters": path_params,
        "body": raw_body,
        "isBase64Encoded": False,
        "requestContext": req_context,
    }


def make_signed_apigw_event(
    method: str,
    path: str,
    tenant_id: str,
    client_secret: str,
    body: dict | None = None,
    query: dict[str, str] | None = None,
) -> dict:
    raw_body = json.dumps(body, separators=(",", ":")) if body is not None else ""
    path_with_query = path
    if query:
        from urllib.parse import urlencode

        path_with_query = f"{path}?{urlencode(sorted(query.items()))}"

    hmac_headers = sign_request(
        secret=client_secret,
        tenant_id=tenant_id,
        method=method,
        path_with_query=path_with_query,
        raw_body=raw_body,
    )
    return {
        "httpMethod": method.upper(),
        "path": path,
        "headers": hmac_headers,
        "queryStringParameters": query,
        "body": raw_body,
        "isBase64Encoded": False,
        "methodArn": f"arn:aws:execute-api:us-east-1:123456789012:api123/test/{method.upper()}{path}",
        "requestContext": {"stage": "test", "httpMethod": method.upper()},
    }


@pytest.fixture()
def aws_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[AppContainer]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("ENV", "test")
    monkeypatch.setenv("DYNAMODB_TABLE_NAME", "nemipay-core-test")
    monkeypatch.setenv("API_PUBLIC_BASE_URL", "https://api.nemipay.test")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(port or 443)))
        ],
    )

    with mock_aws():
        sqs = boto3.client("sqs", region_name="us-east-1")
        queue_url = sqs.create_queue(QueueName="nemipay-wp-callbacks-test")["QueueUrl"]
        monkeypatch.setenv("WP_CALLBACK_QUEUE_URL", queue_url)

        settings = Settings.from_env()
        container = AppContainer.build(settings=settings)
        container.repo.ensure_table_exists()
        yield container


def register_sample_tenant(
    container: AppContainer,
    site_url: str,
    store_name: str,
    pey_api_key: str,
) -> RegisteredTenantFixture:
    reg = container.tenant_service.register_tenant(
        RegisterTenantRequest(siteUrl=site_url, storeName=store_name)
    )
    whsec = generate_whsec()
    container.tenant_service.update_pey_config(
        reg.tenantId,
        UpdatePeyConfigRequest(
            peyApiKey=pey_api_key,
            peyWebhookSecret=whsec,
            bankAccountMode=BankAccountMode.API_KEY_DEFAULT,
        ),
    )
    webhook_token = reg.webhookUrl.rsplit("/", 1)[-1]
    return RegisteredTenantFixture(
        tenant_id=reg.tenantId,
        client_secret=reg.clientSecret,
        callback_secret=reg.callbackSecret,
        webhook_url=reg.webhookUrl,
        webhook_token=webhook_token,
        pey_api_key=pey_api_key,
        pey_webhook_secret=whsec,
        site_url=site_url,
    )
