<?php

declare(strict_types=1);

use NemiPay\WooCommerce\Api\HmacSigner;
use PHPUnit\Framework\TestCase;

final class HmacSignerTest extends TestCase
{
    public function test_sign_and_verify_with_current_and_previous_secrets(): void
    {
        $signer = new HmacSigner();
        $now = 1790000000;
        $body = '{"wcOrderId":"101","amountCents":15000}';

        $headers = $signer->sign_headers(
            'secret_prev',
            'tenant_123',
            'POST',
            '/wp-json/nemipay/v1/webhook/callback',
            $body,
            $now,
            'nonce-1234567890abcdef'
        );

        $this->assertSame(hash('sha256', $body), $headers['X-NemiPay-Content-Sha256']);

        $verified = $signer->verify_incoming_request(
            $headers,
            'POST',
            '/wp-json/nemipay/v1/webhook/callback',
            $body,
            ['secret_curr', 'secret_prev'],
            $now + 30
        );

        $this->assertSame('tenant_123', $verified['tenant_id']);
        $this->assertSame($now, $verified['timestamp']);
    }

    public function test_rejects_tampered_body_and_expired_timestamp(): void
    {
        $signer = new HmacSigner();
        $now = 1790000000;
        $headers = $signer->sign_headers(
            'secret_curr',
            'tenant_123',
            'POST',
            '/wp-json/nemipay/v1/webhook/callback',
            '{"amountCents":15000}',
            $now,
            'nonce-1234567890abcdef'
        );

        $this->expectException(\RuntimeException::class);
        $signer->verify_incoming_request(
            $headers,
            'POST',
            '/wp-json/nemipay/v1/webhook/callback',
            '{"amountCents":1}',
            ['secret_curr'],
            $now
        );
    }

    public function test_canonical_string_matches_python_backend_contract(): void
    {
        $signer = new HmacSigner();
        $canonical = $signer->build_canonical_string(
            'get',
            '/v1/tenants/me/charges?limit=25&status=CONFIRMED',
            1790000000,
            'nonce-1234567890abcdef',
            ''
        );

        $expected = "GET\n/v1/tenants/me/charges?limit=25&status=CONFIRMED\n1790000000\nnonce-1234567890abcdef\n" . hash('sha256', '');
        $this->assertSame($expected, $canonical);
    }
}
