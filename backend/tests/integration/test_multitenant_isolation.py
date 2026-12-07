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
from handlers import analytics, authorizer, charges, pey_webhook, tenants
from models.api import RegisterTenantRequest, RotateCredentialsRequest, UpdatePeyConfigRequest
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
        "methodArn": "arn:aws:execute-api:us-east-2:123456789012:api123/dev/PUT/v1/tenants/me/pey-config",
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


@respx.mock
def test_cross_tenant_cursor_idor_invalid_params_and_qr_omission(aws_env) -> None:
    respx.get("https://api.pey.mx/transaction/api-key").mock(
        return_value=httpx.Response(200, json={"items": [], "nextToken": None})
    )
    respx.post("https://api.pey.mx/codi/qr").mock(
        side_effect=[
            httpx.Response(201, json={"id": "qr_cur_a", "qrString": '{"IDC":"qr_cur_a"}', "qrImage": "QUFB"}),
            httpx.Response(201, json={"id": "qr_cur_b1", "qrString": '{"IDC":"qr_cur_b1"}', "qrImage": "QkJC"}),
            httpx.Response(201, json={"id": "qr_cur_b2", "qrString": '{"IDC":"qr_cur_b2"}', "qrImage": "Q0ND"}),
        ]
    )

    tenant_a = register_sample_tenant(aws_env, "https://tienda-cur-a.mx", "Tienda Cur A", "pey_cur_a")
    tenant_b = register_sample_tenant(aws_env, "https://tienda-cur-b.mx", "Tienda Cur B", "pey_cur_b")

    create_a = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant_a.tenant_id,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={"wcOrderId": "11", "wcOrderNumber": "11", "wcOrderKey": "k11", "amountCents": 1000},
        ),
        aws_env,
    )
    assert create_a["statusCode"] == 201
    assert json.loads(create_a["body"])["qrImage"] == "QUFB"

    for oid in ("21", "22"):
        r = charges.dispatch(
            make_apigw_event(
                "POST",
                "/v1/tenants/me/charges",
                tenant_id=tenant_b.tenant_id,
                headers={"Idempotency-Key": str(uuid.uuid4())},
                body={"wcOrderId": oid, "wcOrderNumber": oid, "wcOrderKey": f"k{oid}", "amountCents": 2000},
            ),
            aws_env,
        )
        assert r["statusCode"] == 201

    # Tenant B page 1 (limit=1) produces cursor belonging to Tenant B
    page1_b = charges.dispatch(
        make_apigw_event("GET", "/v1/tenants/me/charges", tenant_id=tenant_b.tenant_id, query={"limit": "1"}),
        aws_env,
    )
    assert page1_b["statusCode"] == 200
    body_b = json.loads(page1_b["body"])
    assert len(body_b["items"]) == 1
    assert body_b["items"][0]["qrImage"] is None
    assert body_b["items"][0]["qrString"] is None
    cursor_b = body_b["nextCursor"]
    assert cursor_b

    # Tenant A attempting to replay Tenant B's cursor MUST be rejected with 400 INVALID_CURSOR
    forged_cursor_resp = charges.dispatch(
        make_apigw_event(
            "GET",
            "/v1/tenants/me/charges",
            tenant_id=tenant_a.tenant_id,
            query={"cursor": cursor_b},
        ),
        aws_env,
    )
    assert forged_cursor_resp["statusCode"] == 400
    assert json.loads(forged_cursor_resp["body"])["error"]["code"] == "INVALID_CURSOR"

    # Invalid query params return 400 instead of 500
    bad_limit = charges.dispatch(
        make_apigw_event("GET", "/v1/tenants/me/charges", tenant_id=tenant_a.tenant_id, query={"limit": "abc"}),
        aws_env,
    )
    assert bad_limit["statusCode"] == 400
    bad_status = charges.dispatch(
        make_apigw_event("GET", "/v1/tenants/me/charges", tenant_id=tenant_a.tenant_id, query={"status": "HACKED"}),
        aws_env,
    )
    assert bad_status["statusCode"] == 400
    bad_days = analytics.dispatch(
        make_apigw_event("GET", "/v1/tenants/me/analytics/summary", tenant_id=tenant_a.tenant_id, query={"days": "xyz"}),
        aws_env,
    )
    assert bad_days["statusCode"] == 400

    # Authorizer rejects path traversal tenant_id before touching Secrets Manager
    denied_traversal = authorizer.authorize_event(
        {
            "httpMethod": "GET",
            "path": "/v1/tenants/me/charges",
            "headers": {"X-NemiPay-Tenant-Id": "../other"},
            "methodArn": "arn:aws:execute-api:us-east-1:123:api/test/GET/v1/tenants/me/charges",
        },
        aws_env,
    )
    assert denied_traversal["policyDocument"]["Statement"][0]["Effect"] == "Deny"


@respx.mock
def test_suspended_tenant_webhook_mismatch_secret_refresh_and_status_fast_path(aws_env) -> None:
    api_key_route = respx.get("https://api.pey.mx/transaction/api-key").mock(
        return_value=httpx.Response(200, json={"items": [], "nextToken": None})
    )
    respx.post("https://api.pey.mx/codi/qr").mock(
        return_value=httpx.Response(201, json={"id": "qr_susp_1", "qrString": '{"IDC":"qr_susp_1"}'})
    )
    tenant = register_sample_tenant(aws_env, "https://tienda-susp.mx", "Tienda Susp", "pey_susp_key")
    other = register_sample_tenant(aws_env, "https://tienda-other.mx", "Tienda Other", "pey_other_key")

    calls_before_fast = api_key_route.call_count
    # Fast status check with check_pey=0 does NOT call Pey API
    fast_status = tenants.dispatch(
        make_apigw_event(
            "GET",
            "/v1/tenants/me/status",
            tenant_id=tenant.tenant_id,
            query={"check_pey": "0"},
        ),
        aws_env,
    )
    assert fast_status["statusCode"] == 200
    assert json.loads(fast_status["body"])["tenantId"] == tenant.tenant_id
    assert api_key_route.call_count == calls_before_fast

    c_resp = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={"wcOrderId": "401", "wcOrderNumber": "401", "wcOrderKey": "k401", "amountCents": 5000},
        ),
        aws_env,
    )
    charge_id = json.loads(c_resp["body"])["chargeId"]

    # Webhook signed by tenant but claiming externalMetadata.tenantId of another tenant is ignored
    now = int(time.time())
    mismatch_wh_body = json.dumps(
        {
            "type": "codi.qr.payment_received",
            "amount": 50,
            "codiQrId": "qr_susp_1",
            "transactionId": "tx_mismatch_tenant",
            "datePaid": now,
            "metadata": {"externalMetadata": {"chargeId": charge_id, "tenantId": other.tenant_id}},
        }
    )
    mismatch_headers = sign_standard_webhook(tenant.pey_webhook_secret, "msg_mismatch_tid", now, mismatch_wh_body)
    mismatch_resp = pey_webhook.dispatch(
        make_apigw_event(
            "POST",
            f"/v1/webhooks/pey/{tenant.webhook_token}",
            body=mismatch_wh_body,
            headers=mismatch_headers,
            path_params={"webhook_token": tenant.webhook_token},
        ),
        aws_env,
    )
    assert mismatch_resp["statusCode"] == 200
    assert json.loads(mismatch_resp["body"])["matched"] is False
    assert aws_env.repo.get_charge(tenant.tenant_id, charge_id)["status"] == "AWAITING_PAYMENT"

    # Suspend tenant -> creating charges and receiving webhooks return 403 TENANT_SUSPENDED
    aws_env.repo.update_tenant_profile(tenant.tenant_id, {"status": "SUSPENDED"})
    blocked_charge = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={"wcOrderId": "402", "wcOrderNumber": "402", "wcOrderKey": "k402", "amountCents": 5000},
        ),
        aws_env,
    )
    assert blocked_charge["statusCode"] == 403
    assert json.loads(blocked_charge["body"])["error"]["code"] == "TENANT_SUSPENDED"

    blocked_wh = pey_webhook.dispatch(
        make_apigw_event(
            "POST",
            f"/v1/webhooks/pey/{tenant.webhook_token}",
            body=mismatch_wh_body,
            headers=mismatch_headers,
            path_params={"webhook_token": tenant.webhook_token},
        ),
        aws_env,
    )
    assert blocked_wh["statusCode"] == 403


def test_registration_ip_rate_limit(aws_env) -> None:
    for idx in range(10):
        resp = tenants.dispatch(
            {
                "httpMethod": "POST",
                "path": "/v1/tenants/register",
                "headers": {},
                "body": json.dumps({"siteUrl": f"https://shop-{idx}.example.com", "storeName": f"Shop {idx}"}),
                "isBase64Encoded": False,
                "requestContext": {"stage": "test", "identity": {"sourceIp": "203.0.113.55"}},
            },
            aws_env,
        )
        assert resp["statusCode"] == 201

    limited = tenants.dispatch(
        {
            "httpMethod": "POST",
            "path": "/v1/tenants/register",
            "headers": {},
            "body": json.dumps({"siteUrl": "https://shop-11.example.com", "storeName": "Shop 11"}),
            "isBase64Encoded": False,
            "requestContext": {"stage": "test", "identity": {"sourceIp": "203.0.113.55"}},
        },
        aws_env,
    )
    assert limited["statusCode"] == 429
    assert json.loads(limited["body"])["error"]["code"] == "RATE_LIMITED"


def test_lightweight_authorizer_container_authenticates_without_app_container(aws_env) -> None:
    tenant = register_sample_tenant(aws_env, "https://tienda-auth-lite.mx", "Tienda Lite", "pey_lite_key")
    auth_container = authorizer.AuthorizerContainer(
        repo=aws_env.repo,
        secrets_repo=aws_env.secrets_repo,
    )
    signed_event = make_signed_apigw_event(
        "GET",
        "/v1/tenants/me/status",
        tenant_id=tenant.tenant_id,
        client_secret=tenant.client_secret,
    )
    policy = authorizer.authorize_event(signed_event, auth_container)
    assert policy["policyDocument"]["Statement"][0]["Effect"] == "Allow"
    assert policy["context"]["tenantId"] == tenant.tenant_id

    built = authorizer.get_authorizer_container()
    assert isinstance(built, authorizer.AuthorizerContainer)
    authorizer.reset_authorizer_container()


def test_prod_registration_closed_without_token_and_secrets_refresh_cooldown(aws_env) -> None:
    from dataclasses import replace

    from handlers.container import AppContainer

    prod_settings = replace(aws_env.settings, env="prod", registration_token=None, registration_token_secret_arn=None)
    prod_container = AppContainer.build(settings=prod_settings)
    blocked_reg = tenants.dispatch(
        {
            "httpMethod": "POST",
            "path": "/v1/tenants/register",
            "headers": {},
            "body": json.dumps({"siteUrl": "https://prod-no-token.example.com", "storeName": "Prod"}),
            "isBase64Encoded": False,
            "requestContext": {"stage": "prod", "identity": {"sourceIp": "203.0.113.10"}},
        },
        prod_container,
    )
    assert blocked_reg["statusCode"] == 503
    assert json.loads(blocked_reg["body"])["error"]["code"] == "REGISTRATION_DISABLED"

    # SecretsRepository cooldown limits force_refresh calls
    tenant = register_sample_tenant(aws_env, "https://tienda-cd.mx", "Tienda CD", "pey_cd_key")
    calls = {"count": 0}
    orig_get = aws_env.secrets_repo._client.get_secret_value

    def counting_get(**kwargs):
        calls["count"] += 1
        return orig_get(**kwargs)

    aws_env.secrets_repo._client.get_secret_value = counting_get
    aws_env.secrets_repo.invalidate(tenant.tenant_id)
    assert aws_env.secrets_repo.get_tenant_secrets(tenant.tenant_id, force_refresh=True) is not None
    assert aws_env.secrets_repo.get_tenant_secrets(tenant.tenant_id, force_refresh=True) is not None
    assert calls["count"] == 1
