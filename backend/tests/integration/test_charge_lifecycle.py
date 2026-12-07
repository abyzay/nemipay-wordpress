"""Integration tests for full charge lifecycle, idempotency, bank gating, analytics, and SQS callback."""

from __future__ import annotations

import json
import time
import uuid

import boto3
import httpx
import respx

from conftest import make_apigw_event, register_sample_tenant, sign_standard_webhook
from handlers import analytics, charges, pey_webhook, tenants, wp_callback_dispatcher
from models.api import UpdatePeyConfigRequest
from models.common import BankAccountMode
from security.hmac_auth import verify_hmac_request


@respx.mock
def test_full_checkout_payment_flow_to_wp_callback_and_analytics(aws_env) -> None:
    respx.get("https://api.pey.mx/transaction/api-key").mock(
        return_value=httpx.Response(200, json={"items": [], "nextToken": None})
    )
    respx.post("https://api.pey.mx/codi/qr").mock(
        return_value=httpx.Response(
            201,
            json={
                "id": "qr_flow_01",
                "qrString": '{"IDC":"qr_flow_01"}',
                "qrImage": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
            },
        )
    )
    wp_route = respx.post("https://tienda-flow.mx/wp-json/nemipay/v1/webhook/callback").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )

    tenant = register_sample_tenant(aws_env, "https://tienda-flow.mx", "Tienda Flow", "pey_flow_key")
    idem_key = str(uuid.uuid4())
    body = {
        "wcOrderId": "5001",
        "wcOrderNumber": "5001",
        "wcOrderKey": "wc_order_abc",
        "amountCents": 19900,
        "concept": "Pedido #5001 Tienda Flow",
    }

    # 1. Create charge -> 201
    resp1 = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": idem_key},
            body=body,
        ),
        aws_env,
    )
    assert resp1["statusCode"] == 201
    charge_data = json.loads(resp1["body"])
    assert charge_data["status"] == "AWAITING_PAYMENT"
    assert charge_data["peyCodiQrId"] == "qr_flow_01"
    assert charge_data["qrImage"].startswith("iVBORw0KGgo")

    # Verify qr_image is stored outside CHARGE# item (never replicated to GSIs) and hydrated on GET
    raw_charge_item = aws_env.repo.get_charge(tenant.tenant_id, charge_data["chargeId"])
    assert raw_charge_item is not None
    assert "qr_image" not in raw_charge_item
    fetched_resp = charges.dispatch(
        make_apigw_event(
            "GET",
            f"/v1/tenants/me/charges/{charge_data['chargeId']}",
            tenant_id=tenant.tenant_id,
            path_params={"charge_id": charge_data["chargeId"]},
        ),
        aws_env,
    )
    assert fetched_resp["statusCode"] == 200
    assert json.loads(fetched_resp["body"])["qrImage"] == charge_data["qrImage"]

    # 2. Idempotent replay -> 200 same chargeId
    resp2 = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": idem_key},
            body=body,
        ),
        aws_env,
    )
    assert resp2["statusCode"] == 200
    assert json.loads(resp2["body"])["chargeId"] == charge_data["chargeId"]

    # 3. Idempotency conflict -> 409
    resp_conflict = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": idem_key},
            body={**body, "amountCents": 100},
        ),
        aws_env,
    )
    assert resp_conflict["statusCode"] == 409

    # 4. Signed Pey webhook arrives
    now = int(time.time())
    wh_body = json.dumps(
        {
            "type": "codi.qr.payment_received",
            "amount": 199.0,
            "codiQrId": "qr_flow_01",
            "transactionId": "01TXFLOW0001",
            "datePaid": now,
            "metadata": {"trackingKey": "TK9988", "externalMetadata": {"chargeId": charge_data["chargeId"]}},
        }
    )
    wh_headers = sign_standard_webhook(tenant.pey_webhook_secret, "msg_flow_01", now, wh_body)
    wh_resp = pey_webhook.dispatch(
        make_apigw_event(
            "POST",
            f"/v1/webhooks/pey/{tenant.webhook_token}",
            body=wh_body,
            headers=wh_headers,
            path_params={"webhook_token": tenant.webhook_token},
        ),
        aws_env,
    )
    assert wh_resp["statusCode"] == 200
    assert json.loads(wh_resp["body"])["status"] == "CONFIRMED"

    # 5. SQS queue receives message and dispatcher sends HMAC-signed callback to WordPress
    sqs = boto3.client("sqs", region_name="us-east-1")
    msgs = sqs.receive_message(QueueUrl=aws_env.settings.wp_callback_queue_url, MaxNumberOfMessages=5)["Messages"]
    assert len(msgs) == 1

    batch_result = wp_callback_dispatcher.dispatch_sqs_batch(
        {"Records": [{"messageId": msgs[0]["MessageId"], "body": msgs[0]["Body"]}]},
        aws_env,
    )
    assert batch_result == {"batchItemFailures": []}
    assert wp_route.called

    sent_req = wp_route.calls[0].request
    verified_cb = verify_hmac_request(
        headers=dict(sent_req.headers),
        method="POST",
        path_with_query="/wp-json/nemipay/v1/webhook/callback",
        raw_body=sent_req.content,
        candidate_secrets=[tenant.callback_secret],
    )
    assert verified_cb.tenant_id == tenant.tenant_id
    cb_json = json.loads(sent_req.content.decode("utf-8"))
    assert cb_json["amountCents"] == 19900
    assert cb_json["wcOrderId"] == "5001"

    # 6. Analytics summary reflects the confirmed sale without stale pending count
    summary_resp = analytics.dispatch(
        make_apigw_event("GET", "/v1/tenants/me/analytics/summary", tenant_id=tenant.tenant_id),
        aws_env,
    )
    assert summary_resp["statusCode"] == 200
    summary = json.loads(summary_resp["body"])
    assert summary["todayCount"] == 1
    assert summary["todayCents"] == 19900
    assert summary["totalConfirmedCount"] == 1
    assert summary["totalPendingCount"] == 0
    assert summary["totalFailedCount"] == 0
    assert summary["totalExpiredCount"] == 0


@respx.mock
def test_pending_bank_account_blocks_charges_until_webhook_activates(aws_env) -> None:
    respx.get("https://api.pey.mx/transaction/api-key").mock(
        return_value=httpx.Response(200, json={"items": [], "nextToken": None})
    )
    respx.post("https://api.pey.mx/bank-account").mock(
        return_value=httpx.Response(200, json={"id": "01BA_PENDING_01", "codiStatus": "PENDING"})
    )
    respx.post("https://api.pey.mx/codi/qr").mock(
        return_value=httpx.Response(201, json={"id": "qr_after_active", "qrString": '{"IDC":"qr_after_active"}'})
    )

    tenant = register_sample_tenant(aws_env, "https://tienda-ba.mx", "Tienda BA", "pey_ba_key")

    ba_resp = tenants.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/bank-accounts",
            tenant_id=tenant.tenant_id,
            body={
                "clabe": "012180015826225713",
                "legalName": "Comercio Demo SA de CV",
                "entityType": "BUSINESS",
                "alias": "Cuenta BBVA",
            },
        ),
        aws_env,
    )
    assert ba_resp["statusCode"] == 201
    assert json.loads(ba_resp["body"])["bankAccount"]["codiStatus"] == "PENDING"

    # Attempting to charge while PENDING returns 412 BANK_ACCOUNT_NOT_ACTIVE
    blocked = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={"wcOrderId": "901", "wcOrderNumber": "901", "wcOrderKey": "k901", "amountCents": 100},
        ),
        aws_env,
    )
    assert blocked["statusCode"] == 412
    assert json.loads(blocked["body"])["error"]["code"] == "BANK_ACCOUNT_NOT_ACTIVE"

    # Pey emits bank.account.updated -> ACTIVE
    now = int(time.time())
    wh_body = json.dumps(
        {
            "type": "bank.account.updated",
            "bankAccountId": "01BA_PENDING_01",
            "name": "Comercio Demo SA de CV",
            "ownerType": "API_KEY",
            "ownerId": "01APIKEY",
            "codiStatus": "ACTIVE",
            "clabe": "012180015826225713",
            "entity": "BUSINESS",
        }
    )
    wh_headers = sign_standard_webhook(tenant.pey_webhook_secret, "msg_ba_active", now, wh_body)
    wh_resp = pey_webhook.dispatch(
        make_apigw_event(
            "POST",
            f"/v1/webhooks/pey/{tenant.webhook_token}",
            body=wh_body,
            headers=wh_headers,
            path_params={"webhook_token": tenant.webhook_token},
        ),
        aws_env,
    )
    assert wh_resp["statusCode"] == 200
    assert json.loads(wh_resp["body"])["bankAccountUpdated"] is True

    # Now charge creation succeeds
    allowed = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={"wcOrderId": "902", "wcOrderNumber": "902", "wcOrderKey": "k902", "amountCents": 2},
        ),
        aws_env,
    )
    assert allowed["statusCode"] == 201
