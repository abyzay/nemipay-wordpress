"""Unit tests for cryptographic security, Standard Webhooks, anti-SSRF, CLABE, and money math."""

from __future__ import annotations

import base64
import json
import secrets
import time
from datetime import UTC, datetime

import pytest
from standardwebhooks.webhooks import Webhook

from models.common import (
    cents_to_pesos,
    normalize_codi_concept,
    normalize_num_ref,
    pesos_to_cents,
)
from security.crypto_utils import (
    is_valid_resource_id,
    is_valid_tenant_id,
    is_valid_webhook_token,
    validate_clabe_checksum,
)
from security.hmac_auth import HmacAuthError, sign_request, verify_hmac_request
from security.sanitizer import mask_clabe, sanitize_for_log
from security.ssrf import SsrfBlockedError, resolve_and_validate_callback_url, validate_callback_url
from security.standard_webhooks import WebhookSignatureError, verify_pey_webhook


def test_clabe_checksum_official_pey_test_account_and_invalid_digits() -> None:
    # Official test CLABE documented in docs.pey.mx
    assert validate_clabe_checksum("012180015826225713") is True
    assert validate_clabe_checksum("012180001234567899") is True
    assert validate_clabe_checksum("012180015826225714") is False
    assert validate_clabe_checksum("12345") is False
    assert validate_clabe_checksum("01218001582622571A") is False


def test_money_conversions_without_float_drift() -> None:
    assert cents_to_pesos(1) == 0.01
    assert cents_to_pesos(2) == 0.02
    assert cents_to_pesos(15050) == 150.5
    assert pesos_to_cents(0.01) == 1
    assert pesos_to_cents("19.99") == 1999
    assert pesos_to_cents(150) == 15000
    assert pesos_to_cents(100.235) == 10024

    with pytest.raises(ValueError):
        pesos_to_cents(-5)
    with pytest.raises(ValueError):
        pesos_to_cents(float("nan"))


def test_codi_concept_and_num_ref_normalizers() -> None:
    long_concept = "Pedido #998877 - Tienda Oficial México con descripción demasiado larga"
    normalized = normalize_codi_concept(long_concept)
    assert len(normalized) <= 40
    assert "\n" not in normalize_codi_concept("Pedido\n#12\tOK")

    assert normalize_num_ref("WC-1042") == "1042"
    assert normalize_num_ref("123456789") == "3456789"
    assert normalize_num_ref("ABC") == "0"
    assert normalize_num_ref(None) == "0"


def test_hmac_signing_verification_and_dual_rotation() -> None:
    now = int(time.time())
    headers = sign_request(
        secret="secret_prev",
        tenant_id="tenant_1",
        method="POST",
        path_with_query="/v1/tenants/me/charges",
        raw_body='{"amountCents":15000}',
        timestamp=now,
        nonce="nonce-1234567890abcdef",
    )

    verified = verify_hmac_request(
        headers=headers,
        method="POST",
        path_with_query="/v1/tenants/me/charges",
        raw_body='{"amountCents":15000}',
        candidate_secrets=["secret_curr", "secret_prev"],
        now_epoch=now,
    )
    assert verified.tenant_id == "tenant_1"

    # Tampered body fails
    with pytest.raises(HmacAuthError) as exc_info:
        verify_hmac_request(
            headers=headers,
            method="POST",
            path_with_query="/v1/tenants/me/charges",
            raw_body='{"amountCents":1}',
            candidate_secrets=["secret_curr", "secret_prev"],
            now_epoch=now,
        )
    assert exc_info.value.code == "INVALID_SIGNATURE"

    # Expired timestamp (> 300s) fails
    with pytest.raises(HmacAuthError) as expired_exc:
        verify_hmac_request(
            headers=headers,
            method="POST",
            path_with_query="/v1/tenants/me/charges",
            raw_body='{"amountCents":15000}',
            candidate_secrets=["secret_curr", "secret_prev"],
            now_epoch=now + 400,
        )
    assert expired_exc.value.code == "EXPIRED_TIMESTAMP"


def test_standard_webhooks_verification() -> None:
    secret = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    wh = Webhook(secret)
    ts = int(time.time())
    wh_id = "msg_test_001"
    raw_body = json.dumps({"type": "codi.qr.payment_received", "amount": 150, "codiQrId": "qr1", "transactionId": "tx1"})
    sig = wh.sign(wh_id, datetime.fromtimestamp(ts, tz=UTC), raw_body)

    verified_id, payload = verify_pey_webhook(
        secret,
        raw_body,
        {"Webhook-Id": wh_id, "Webhook-Timestamp": str(ts), "Webhook-Signature": sig},
    )
    assert verified_id == wh_id
    assert payload["codiQrId"] == "qr1"

    # Tampered body fails
    with pytest.raises(WebhookSignatureError):
        verify_pey_webhook(
            secret,
            raw_body.replace("150", "1"),
            {"webhook-id": wh_id, "webhook-timestamp": str(ts), "webhook-signature": sig},
        )

    # Expired timestamp fails
    old_ts = ts - 600
    old_sig = wh.sign(wh_id, datetime.fromtimestamp(old_ts, tz=UTC), raw_body)
    with pytest.raises(WebhookSignatureError):
        verify_pey_webhook(
            secret,
            raw_body,
            {"webhook-id": wh_id, "webhook-timestamp": str(old_ts), "webhook-signature": old_sig},
        )


def test_ssrf_blocks_private_loopback_and_http_urls() -> None:
    public_resolver = lambda h, p: [(2, 1, 6, "", ("93.184.216.34", p))]
    assert (
        validate_callback_url("https://tienda.example.com/", resolver=public_resolver)
        == "https://tienda.example.com"
    )

    blocked_urls = [
        "http://tienda.example.com",
        "https://localhost/wp",
        "https://127.0.0.1/wp",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/wp",
        "https://192.168.1.10/wp",
        "https://[::1]/wp",
        "https://user:pass@tienda.example.com",
        "https://tienda.example.com:8443",
    ]
    for bad in blocked_urls:
        with pytest.raises(SsrfBlockedError):
            validate_callback_url(bad, resolver=public_resolver)

    private_dns = lambda h, p: [(2, 1, 6, "", ("10.20.30.40", p))]
    with pytest.raises(SsrfBlockedError):
        validate_callback_url("https://rebind.attacker.com", resolver=private_dns)

    # IPv4-mapped IPv6 private address must be blocked
    mapped_dns = lambda h, p: [(10, 1, 6, "", ("::ffff:169.254.169.254", p, 0, 0))]
    with pytest.raises(SsrfBlockedError):
        validate_callback_url("https://rebind6.attacker.com", resolver=mapped_dns)


def test_sanitizer_redacts_secrets_and_masks_clabe() -> None:
    assert mask_clabe("012180015826225713") == "••••5713"
    cleaned = sanitize_for_log(
        {
            "peyApiKey": "pey_live_secret_abc",
            "webhookSecret": "whsec_abc",
            "clabe": "012180015826225713",
            "nested": {"authorization": "Bearer xyz", "orderId": "101"},
        }
    )
    assert cleaned["peyApiKey"] == "[REDACTED]"
    assert cleaned["webhookSecret"] == "[REDACTED]"
    assert cleaned["clabe"] == "••••5713"
    assert cleaned["nested"]["authorization"] == "[REDACTED]"
    assert cleaned["nested"]["orderId"] == "101"


def test_hmac_body_hash_authorizer_mode_without_raw_body() -> None:
    import hashlib

    now = int(time.time())
    body = '{"amountCents":15000,"currency":"MXN"}'
    headers = sign_request(
        secret="secret_live",
        tenant_id="tenant_apigw",
        method="POST",
        path_with_query="/v1/tenants/me/charges",
        raw_body=body,
        timestamp=now,
        nonce="nonce-apigw-bodyhash-1",
    )
    expected_sha256 = hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert headers["X-NemiPay-Content-Sha256"] == expected_sha256

    # Real AWS API Gateway RequestAuthorizer omits body (`raw_body=None`)
    verified = verify_hmac_request(
        headers=headers,
        method="POST",
        path_with_query="/v1/tenants/me/charges",
        raw_body=None,
        candidate_secrets=["secret_live"],
        now_epoch=now,
    )
    assert verified.content_sha256 == expected_sha256

    # Missing content sha256 on POST in authorizer mode fails
    headers_missing_hash = {k: v for k, v in headers.items() if k != "X-NemiPay-Content-Sha256"}
    with pytest.raises(HmacAuthError) as exc_missing:
        verify_hmac_request(
            headers=headers_missing_hash,
            method="POST",
            path_with_query="/v1/tenants/me/charges",
            raw_body=None,
            candidate_secrets=["secret_live"],
            now_epoch=now,
        )
    assert exc_missing.value.code == "INVALID_CONTENT_HASH"


def test_ssrf_blocks_cgnat_arpa_query_fragment_and_traversal() -> None:
    public_resolver = lambda h, p: [(2, 1, 6, "", ("93.184.216.34", p))]
    cgnat_dns = lambda h, p: [(2, 1, 6, "", ("100.64.0.1", p))]

    with pytest.raises(SsrfBlockedError):
        validate_callback_url("https://cgnat.attacker.com", resolver=cgnat_dns)

    for bad in (
        "https://tienda.example.com?redirect=1",
        "https://tienda.example.com#frag",
        "https://tienda.example.com/../admin",
        "https://1.168.192.in-addr.arpa",
        "https://100.64.10.20",
    ):
        with pytest.raises(SsrfBlockedError):
            validate_callback_url(bad, resolver=public_resolver)


def test_identifier_validators_and_extended_sanitizer() -> None:
    assert is_valid_tenant_id("01JDEMO1234567890ABCDEFGHJ") is True
    assert is_valid_tenant_id("tenant_1") is True
    for bad_id in ("", "../secret", "tenant#1", "tenant/sub", "tenant*"):
        assert is_valid_tenant_id(bad_id) is False
        assert is_valid_resource_id(bad_id) is False

    assert is_valid_webhook_token("wh_AbCdEf0123456789_xyz") is True
    assert is_valid_webhook_token("short") is False
    assert is_valid_webhook_token("wh_../traversal_12345678") is False

    cleaned = sanitize_for_log(
        {
            "clientSecret": "npcs_abc123",
            "callback": "npcb_xyz789",
            "orderKey": "wc_order_secret_key",
            "msg": "Header Bearer tok_secret_123 rejected",
        }
    )
    assert cleaned["clientSecret"] == "[REDACTED]"
    assert cleaned["callback"] == "[REDACTED]"
    assert cleaned["orderKey"] == "[REDACTED]"
    assert cleaned["msg"] == "Header Bearer [REDACTED] rejected"


def test_resolve_and_validate_callback_url_returns_pinned_public_ip() -> None:
    public_resolver = lambda h, p: [(2, 1, 6, "", ("93.184.216.34", p))]
    url, pinned_ip = resolve_and_validate_callback_url(
        "https://tienda.example.com/",
        resolver=public_resolver,
    )
    assert url == "https://tienda.example.com"
    assert pinned_ip == "93.184.216.34"

    local_url, local_ip = resolve_and_validate_callback_url(
        "http://localhost:8080/",
        allow_insecure_local=True,
    )
    assert local_url == "http://localhost:8080"
    assert local_ip is None
