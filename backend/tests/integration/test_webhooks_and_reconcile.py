"""Integration tests for webhook deduplication, amount mismatch, overpayment, and scheduled reconcile."""

from __future__ import annotations

import json
import time
import uuid

import httpx
import respx

from conftest import make_apigw_event, register_sample_tenant, sign_standard_webhook
from handlers import analytics, charges, pey_webhook
from models.common import ChargeStatus, iso_from_epoch, utc_now_epoch, utc_now_iso


@respx.mock
def test_webhook_idempotency_amount_mismatch_and_overpayment(aws_env) -> None:
    respx.get("https://api.pey.mx/transaction/api-key").mock(
        return_value=httpx.Response(200, json={"items": [], "nextToken": None})
    )
    respx.post("https://api.pey.mx/codi/qr").mock(
        side_effect=[
            httpx.Response(201, json={"id": "qr_dup_01", "qrString": '{"IDC":"qr_dup_01"}'}),
            httpx.Response(201, json={"id": "qr_mis_01", "qrString": '{"IDC":"qr_mis_01"}'}),
        ]
    )

    tenant = register_sample_tenant(aws_env, "https://tienda-wh.mx", "Tienda WH", "pey_wh_key")

    c1_resp = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={"wcOrderId": "701", "wcOrderNumber": "701", "wcOrderKey": "k701", "amountCents": 10000},
        ),
        aws_env,
    )
    c1 = json.loads(c1_resp["body"])

    now = int(time.time())
    valid_body = json.dumps(
        {
            "type": "codi.qr.payment_received",
            "amount": 100,
            "codiQrId": "qr_dup_01",
            "transactionId": "tx_valid_1",
            "datePaid": now,
            "metadata": {"externalMetadata": {"chargeId": c1["chargeId"]}},
        }
    )
    valid_headers = sign_standard_webhook(tenant.pey_webhook_secret, "msg_dup_same", now, valid_body)

    first = pey_webhook.dispatch(
        make_apigw_event(
            "POST",
            f"/v1/webhooks/pey/{tenant.webhook_token}",
            body=valid_body,
            headers=valid_headers,
            path_params={"webhook_token": tenant.webhook_token},
        ),
        aws_env,
    )
    assert first["statusCode"] == 200
    assert json.loads(first["body"])["status"] == "CONFIRMED"

    # Duplicate delivery with same webhook-id is deduplicated
    second = pey_webhook.dispatch(
        make_apigw_event(
            "POST",
            f"/v1/webhooks/pey/{tenant.webhook_token}",
            body=valid_body,
            headers=valid_headers,
            path_params={"webhook_token": tenant.webhook_token},
        ),
        aws_env,
    )
    assert second["statusCode"] == 200
    assert json.loads(second["body"])["deduplicated"] is True

    # Second payment on the same QR with a different transactionId records OVERPAYMENT
    overpay_body = json.dumps(
        {
            "type": "codi.qr.payment_received",
            "amount": 100,
            "codiQrId": "qr_dup_01",
            "transactionId": "tx_second_payment",
            "datePaid": now + 5,
            "metadata": {"externalMetadata": {"chargeId": c1["chargeId"]}},
        }
    )
    overpay_headers = sign_standard_webhook(tenant.pey_webhook_secret, "msg_overpay_1", now, overpay_body)
    overpay_resp = pey_webhook.dispatch(
        make_apigw_event(
            "POST",
            f"/v1/webhooks/pey/{tenant.webhook_token}",
            body=overpay_body,
            headers=overpay_headers,
            path_params={"webhook_token": tenant.webhook_token},
        ),
        aws_env,
    )
    assert overpay_resp["statusCode"] == 200
    assert json.loads(overpay_resp["body"])["overpayment"] is True
    assert aws_env.repo.get_charge(tenant.tenant_id, c1["chargeId"])["overpayment_count"] == 1

    # Amount mismatch puts charge into UNDER_REVIEW (never CONFIRMED)
    c2_resp = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            body={"wcOrderId": "702", "wcOrderNumber": "702", "wcOrderKey": "k702", "amountCents": 25000},
        ),
        aws_env,
    )
    c2 = json.loads(c2_resp["body"])
    mis_body = json.dumps(
        {
            "type": "codi.qr.payment_received",
            "amount": 10.0,
            "codiQrId": "qr_mis_01",
            "transactionId": "tx_mis_1",
            "datePaid": now,
            "metadata": {"externalMetadata": {"chargeId": c2["chargeId"]}},
        }
    )
    mis_headers = sign_standard_webhook(tenant.pey_webhook_secret, "msg_mis_1", now, mis_body)
    mis_resp = pey_webhook.dispatch(
        make_apigw_event(
            "POST",
            f"/v1/webhooks/pey/{tenant.webhook_token}",
            body=mis_body,
            headers=mis_headers,
            path_params={"webhook_token": tenant.webhook_token},
        ),
        aws_env,
    )
    assert mis_resp["statusCode"] == 200
    assert json.loads(mis_resp["body"])["status"] == "UNDER_REVIEW"


@respx.mock
def test_scheduled_reconcile_confirms_paid_and_expires_unpaid(aws_env) -> None:
    respx.get("https://api.pey.mx/transaction/api-key").mock(
        return_value=httpx.Response(200, json={"items": [], "nextToken": None})
    )
    respx.post("https://api.pey.mx/codi/qr").mock(
        side_effect=[
            httpx.Response(201, json={"id": "qr_rec_paid", "qrString": '{"IDC":"qr_rec_paid"}'}),
            httpx.Response(201, json={"id": "qr_rec_exp", "qrString": '{"IDC":"qr_rec_exp"}'}),
        ]
    )
    respx.get("https://api.pey.mx/transaction/codi/qr/qr_rec_paid").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [{"id": "tx_rec_1", "status": "PAID", "amount": 50.0, "datePaid": int(time.time())}],
                "nextToken": None,
            },
        )
    )
    respx.get("https://api.pey.mx/transaction/codi/qr/qr_rec_exp").mock(
        return_value=httpx.Response(200, json={"items": [], "nextToken": None})
    )

    tenant = register_sample_tenant(aws_env, "https://tienda-rec.mx", "Tienda Rec", "pey_rec_key")

    c_paid = json.loads(
        charges.dispatch(
            make_apigw_event(
                "POST",
                "/v1/tenants/me/charges",
                tenant_id=tenant.tenant_id,
                headers={"Idempotency-Key": str(uuid.uuid4())},
                body={"wcOrderId": "801", "wcOrderNumber": "801", "wcOrderKey": "k801", "amountCents": 5000},
            ),
            aws_env,
        )["body"]
    )
    c_exp = json.loads(
        charges.dispatch(
            make_apigw_event(
                "POST",
                "/v1/tenants/me/charges",
                tenant_id=tenant.tenant_id,
                headers={"Idempotency-Key": str(uuid.uuid4())},
                body={"wcOrderId": "802", "wcOrderNumber": "802", "wcOrderKey": "k802", "amountCents": 3000},
            ),
            aws_env,
        )["body"]
    )

    # Backdate expiration of c_exp beyond grace period
    past_iso = iso_from_epoch(utc_now_epoch() - 120)
    aws_env.repo._table.update_item(
        Key={"PK": f"TENANT#{tenant.tenant_id}", "SK": f"CHARGE#{c_exp['chargeId']}"},
        UpdateExpression="SET expires_at = :exp, GSI2SK = :gsi2sk",
        ExpressionAttributeValues={
            ":exp": past_iso,
            ":gsi2sk": f"EXPIRES#{past_iso}#{c_exp['chargeId']}",
        },
    )

    stats = aws_env.reconcile_service.run_scheduled_reconciliation(batch_size=25)
    assert stats["scanned"] == 2
    assert stats["transitioned"] == 2
    assert stats["errors"] == 0

    assert aws_env.repo.get_charge(tenant.tenant_id, c_paid["chargeId"])["status"] == ChargeStatus.CONFIRMED.value
    assert aws_env.repo.get_charge(tenant.tenant_id, c_exp["chargeId"])["status"] == ChargeStatus.EXPIRED.value

    # Corrupt historical DailyMetrics pending_count to prove AnalyticsSummary stays exact from GSI3
    aws_env.repo.increment_daily_metric(tenant.tenant_id, utc_now_iso()[:10], pending_delta=5)
    summary_resp = analytics.dispatch(
        make_apigw_event("GET", "/v1/tenants/me/analytics/summary", tenant_id=tenant.tenant_id),
        aws_env,
    )
    assert summary_resp["statusCode"] == 200
    summary = json.loads(summary_resp["body"])
    assert summary["totalConfirmedCount"] == 1
    assert summary["totalPendingCount"] == 0
    assert summary["totalExpiredCount"] == 1
    assert summary["totalFailedCount"] == 0


def test_webhook_retry_after_failed_and_creating_charge_idempotency_recovery(aws_env) -> None:
    tenant = register_sample_tenant(aws_env, "https://tienda-retry.mx", "Tienda Retry", "pey_retry_key")

    # Failed webhook claim must allow retry on the same webhook_id
    assert aws_env.repo.claim_webhook_event(tenant.tenant_id, "wh_retry_1", "codi.qr.payment_received", {"a": 1}) is True
    aws_env.repo.mark_webhook_event_processed(tenant.tenant_id, "wh_retry_1", error="SQS_ERROR")
    assert aws_env.repo.claim_webhook_event(tenant.tenant_id, "wh_retry_1", "codi.qr.payment_received", {"a": 1}) is True
    aws_env.repo.mark_webhook_event_processed(tenant.tenant_id, "wh_retry_1", error=None)
    assert aws_env.repo.claim_webhook_event(tenant.tenant_id, "wh_retry_1", "codi.qr.payment_received", {"a": 1}) is False

    # Replay on a CREATING charge without QR returns 503 CHARGE_CREATION_IN_PROGRESS
    idem_key = str(uuid.uuid4())
    with respx.mock:
        respx.post("https://api.pey.mx/codi/qr").mock(
            return_value=httpx.Response(504, json={"error": {"type": "TIMEOUT", "message": "Timeout"}})
        )
        first = charges.dispatch(
            make_apigw_event(
                "POST",
                "/v1/tenants/me/charges",
                tenant_id=tenant.tenant_id,
                headers={"Idempotency-Key": idem_key},
                body={"wcOrderId": "950", "wcOrderNumber": "950", "wcOrderKey": "k950", "amountCents": 1500},
            ),
            aws_env,
        )
        assert first["statusCode"] == 502

    replay = charges.dispatch(
        make_apigw_event(
            "POST",
            "/v1/tenants/me/charges",
            tenant_id=tenant.tenant_id,
            headers={"Idempotency-Key": idem_key},
            body={"wcOrderId": "950", "wcOrderNumber": "950", "wcOrderKey": "k950", "amountCents": 1500},
        ),
        aws_env,
    )
    assert replay["statusCode"] == 503
    assert json.loads(replay["body"])["error"]["code"] == "CHARGE_CREATION_IN_PROGRESS"
