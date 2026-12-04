"""Integration tests verifying strict multitenant isolation, authorizer anti-replay, and secret rotation."""

from __future__ import annotations

import json
import time
import uuid

import httpx
import respx

from conftest import (
    make_apigw_event,
    make_signed_apigw_event,
    register_sample_tenant,
    sign_standard_webhook,
)
from handlers import authorizer, charges, pey_webhook, tenants
from models.api import RotateCredentialsRequest
from security.hmac_auth import sign_request


@respx.mock
def test_store_a_cannot_access_store_b_charges_or_receive_cross_webhooks(aws_env) -> None:
    respx.get("https://api.pey.mx/transaction/api-key").mock(
        return_value=httpx.Response(200, json={"items": [], "nextToken": None})
    )
    respx.post("https://api.pey.mx/codi/qr").mock(
        side_effect=[
            httpx.Response(201, json={"id": "qr_store_a", "qrString": '{"IDC":"qr_store_a"}'}),
            httpx.Response(201, json={"id": "qr_store_b", "qrString": '{"IDC":"qr_store_b"}'}),
        ]
    )

    tenant_a = register_sample_tenant(aws_env, "https://tienda-a.mx", "Tienda A", "pey_key_a_123456")
    tenant_b = register_sample_tenant(aws_env, "https://tienda-b.mx", "Tienda B", "pey_key_b_123456")

    # Tienda A creates a charge
    create_a = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant_a.tenant_id,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={"wcOrderId": "101", "wcOrderNumber": "101", "wcOrderKey": "wc_a", "amountCents": 15000},
        ),
        aws_env,
    )
    assert create_a["statusCode"] == 201
    charge_a_id = json.loads(create_a["body"])["chargeId"]

    # Tienda B tries to read Tienda A's charge -> 404 (isolated partition)
    cross_read = charges.dispatch(
        make_apigw_event(
            "GET",
            f"/v1/tenants/me/charges/{charge_a_id}",
            tenant_id=tenant_b.tenant_id,
            path_params={"charge_id": charge_a_id},
        ),
        aws_env,
    )
    assert cross_read["statusCode"] == 404

    # Tienda B lists its own charges -> empty
    list_b = charges.dispatch(
        make_apigw_event("GET", "/v1/tenants/me/charges", tenant_id=tenant_b.tenant_id),
        aws_env,
    )
    assert list_b["statusCode"] == 200
    assert json.loads(list_b["body"])["items"] == []

    # Spoofed tenantId inside body cannot override Authorizer tenant context
    spoofed = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant_b.tenant_id,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={
                "tenantId": tenant_a.tenant_id,
                "wcOrderId": "202",
                "wcOrderNumber": "202",
                "wcOrderKey": "wc_b",
                "amountCents": 20000,
            },
        ),
        aws_env,
    )
    assert spoofed["statusCode"] == 201
    charge_b_id = json.loads(spoofed["body"])["chargeId"]
    assert aws_env.repo.get_charge(tenant_a.tenant_id, charge_b_id) is None
    assert aws_env.repo.get_charge(tenant_b.tenant_id, charge_b_id) is not None

    # Webhook signed with Tienda A's secret sent to Tienda B's webhook URL -> 401
    now = int(time.time())
    wh_body = json.dumps(
        {
            "type": "codi.qr.payment_received",
            "amount": 150,
            "codiQrId": "qr_store_a",
            "transactionId": "tx_cross_1",
            "datePaid": now,
            "metadata": {"externalMetadata": {"chargeId": charge_a_id}},
        }
    )
    headers_signed_by_a = sign_standard_webhook(tenant_a.pey_webhook_secret, "msg_cross_1", now, wh_body)
    cross_wh = pey_webhook.dispatch(
        make_apigw_event(
            "POST",
            f"/v1/webhooks/pey/{tenant_b.webhook_token}",
            body=wh_body,
            headers=headers_signed_by_a,
            path_params={"webhook_token": tenant_b.webhook_token},
        ),
        aws_env,
    )
    assert cross_wh["statusCode"] == 401
    assert aws_env.repo.get_charge(tenant_a.tenant_id, charge_a_id)["status"] == "AWAITING_PAYMENT"


def test_authorizer_blocks_replay_nonces_and_supports_secret_rotation(aws_env) -> None:
    tenant = register_sample_tenant(aws_env, "https://tienda-rot.mx", "Tienda Rot", "pey_key_rot_123")

    event_1 = make_signed_apigw_event(
        "GET",
        "/v1/tenants/me/charges",
        tenant_id=tenant.tenant_id,
        client_secret=tenant.client_secret,
    )
    policy_1 = authorizer.authorize_event(event_1, aws_env)
    assert policy_1["policyDocument"]["Statement"][0]["Effect"] == "Allow"
    assert policy_1["context"]["tenantId"] == tenant.tenant_id

    # Exact same signed request (same nonce) must be denied as replay
    policy_replay = authorizer.authorize_event(event_1, aws_env)
    assert policy_replay["policyDocument"]["Statement"][0]["Effect"] == "Deny"

    # Rotate client secret with 24h grace window
    rotated = aws_env.tenant_service.rotate_credentials(
        tenant.tenant_id,
        RotateCredentialsRequest(rotateClientSecret=True, gracePeriodHours=24),
    )
    assert rotated.clientSecret is not None
    assert rotated.clientSecret != tenant.client_secret

    # Both old (within grace) and new secret authenticate with fresh nonces
    old_secret_headers = sign_request(
        secret=tenant.client_secret,
        tenant_id=tenant.tenant_id,
        method="GET",
        path_with_query="/v1/tenants/me/charges",
    )
    policy_old = authorizer.authorize_event(
        {
            "httpMethod": "GET",
            "path": "/v1/tenants/me/charges",
            "headers": old_secret_headers,
            "body": "",
            "methodArn": "arn:aws:execute-api:us-east-1:123:api/test/GET/v1/tenants/me/charges",
            "requestContext": {"stage": "test"},
        },
        aws_env,
    )
    assert policy_old["policyDocument"]["Statement"][0]["Effect"] == "Allow"

    new_secret_headers = sign_request(
        secret=rotated.clientSecret,
        tenant_id=tenant.tenant_id,
        method="GET",
        path_with_query="/v1/tenants/me/charges",
    )
    policy_new = authorizer.authorize_event(
        {
            "httpMethod": "GET",
            "path": "/v1/tenants/me/charges",
            "headers": new_secret_headers,
            "body": "",
            "methodArn": "arn:aws:execute-api:us-east-1:123:api/test/GET/v1/tenants/me/charges",
            "requestContext": {"stage": "test"},
        },
        aws_env,
    )
    assert policy_new["policyDocument"]["Statement"][0]["Effect"] == "Allow"


def test_apigw_request_authorizer_omits_body_and_handler_verifies_body_hash(aws_env) -> None:
    tenant = register_sample_tenant(aws_env, "https://tienda-bodyhash.mx", "Tienda Hash", "pey_key_hash_1")
    payload = {"storeName": "Tienda Hash Actualizada", "checkoutTtlSeconds": 900}
    raw_body = json.dumps(payload, separators=(",", ":"))
    headers = sign_request(
        secret=tenant.client_secret,
        tenant_id=tenant.tenant_id,
        method="PUT",
        path_with_query="/v1/tenants/me/pey-config",
        raw_body=raw_body,
    )

    # AWS API Gateway RequestAuthorizer never passes "body"
    apigw_auth_event = {
        "type": "REQUEST",
        "httpMethod": "PUT",
        "path": "/dev/v1/tenants/me/pey-config",
        "headers": headers,
        "queryStringParameters": None,
        "methodArn": "arn:aws:execute-api:us-east-2:868701002300:api123/dev/PUT/v1/tenants/me/pey-config",
        "requestContext": {"stage": "dev", "httpMethod": "PUT"},
    }
    policy = authorizer.authorize_event(apigw_auth_event, aws_env)
    assert policy["policyDocument"]["Statement"][0]["Effect"] == "Allow"
    assert policy["context"]["tenantId"] == tenant.tenant_id
    assert len(policy["context"]["contentSha256"]) == 64

    # Downstream Lambda with matching raw_body succeeds
    ok_resp = tenants.dispatch(
        {
            "httpMethod": "PUT",
            "path": "/v1/tenants/me/pey-config",
            "headers": headers,
            "body": raw_body,
            "isBase64Encoded": False,
            "requestContext": {"stage": "dev", "authorizer": policy["context"]},
        },
        aws_env,
    )
    assert ok_resp["statusCode"] == 200
    assert json.loads(ok_resp["body"])["storeName"] == "Tienda Hash Actualizada"

    # Downstream Lambda with tampered body after Authorizer approval MUST fail 401 BODY_HASH_MISMATCH
    tampered_resp = tenants.dispatch(
        {
            "httpMethod": "PUT",
            "path": "/v1/tenants/me/pey-config",
            "headers": headers,
            "body": '{"storeName":"Atacante","checkoutTtlSeconds":360}',
            "isBase64Encoded": False,
            "requestContext": {"stage": "dev", "authorizer": policy["context"]},
        },
        aws_env,
    )
    assert tampered_resp["statusCode"] == 401
    assert json.loads(tampered_resp["body"])["error"]["code"] == "BODY_HASH_MISMATCH"
