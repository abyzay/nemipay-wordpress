<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Rest;

use NemiPay\WooCommerce\Api\HmacSigner;
use NemiPay\WooCommerce\Config\OptionsRepository;
use NemiPay\WooCommerce\Services\OrderPaymentService;
use NemiPay\WooCommerce\Support\Logger;

defined('ABSPATH') || exit;

final class WebhookCallbackController
{
    public const ROUTE_NAMESPACE = 'nemipay/v1';
    public const ROUTE_PATH = '/webhook/callback';

    private OptionsRepository $options;
    private HmacSigner $signer;
    private OrderPaymentService $paymentService;
    private Logger $logger;

    public function __construct(
        OptionsRepository $options,
        HmacSigner $signer,
        OrderPaymentService $paymentService,
        Logger $logger
    ) {
        $this->options = $options;
        $this->signer = $signer;
        $this->paymentService = $paymentService;
        $this->logger = $logger;
    }

    public function register_routes(): void
    {
        register_rest_route(
            self::ROUTE_NAMESPACE,
            self::ROUTE_PATH,
            [
                'methods' => \WP_REST_Server::CREATABLE,
                'callback' => [$this, 'handle_callback'],
                'permission_callback' => '__return_true',
            ]
        );
    }

    public function handle_callback(\WP_REST_Request $request): \WP_REST_Response
    {
        $rawBody = $request->get_body();
        $headers = $request->get_headers();
        $expectedTenantId = $this->options->get_tenant_id();
        $secrets = $this->options->get_valid_callback_secrets();

        if ($expectedTenantId === '' || $secrets === []) {
            return new \WP_REST_Response(['error' => 'Tenant not configured'], 503);
        }

        try {
            $verified = $this->signer->verify_incoming_request(
                $headers,
                'POST',
                '/wp-json/' . self::ROUTE_NAMESPACE . self::ROUTE_PATH,
                $rawBody,
                $secrets
            );
        } catch (\Throwable $e) {
            $this->logger->warning('Rejected callback with invalid HMAC signature', ['reason' => $e->getMessage()]);
            return new \WP_REST_Response(['error' => 'Invalid signature'], 401);
        }

        if (!hash_equals($expectedTenantId, $verified['tenant_id'])) {
            $this->logger->warning('Rejected callback with mismatched tenant ID');
            return new \WP_REST_Response(['error' => 'Tenant mismatch'], 403);
        }

        if (!$this->signer->claim_nonce($verified['tenant_id'], $verified['nonce'])) {
            return new \WP_REST_Response(['error' => 'Replay detected'], 401);
        }

        $payload = json_decode($rawBody, true);
        if (!is_array($payload)) {
            return new \WP_REST_Response(['error' => 'Invalid JSON'], 400);
        }

        $payloadTenantId = (string) ($payload['tenantId'] ?? '');
        if ($payloadTenantId === '' || !hash_equals($expectedTenantId, $payloadTenantId)) {
            $this->logger->warning('Rejected callback with mismatched payload tenantId');
            return new \WP_REST_Response(['error' => 'Tenant mismatch'], 403);
        }

        $orderId = absint($payload['wcOrderId'] ?? 0);
        $order = $orderId > 0 ? wc_get_order($orderId) : false;
        if (!$order instanceof \WC_Order) {
            $this->logger->warning('Callback order not found', ['order_id' => $orderId]);
            return new \WP_REST_Response(['received' => true, 'matched' => false], 200);
        }

        if (method_exists($order, 'get_payment_method')) {
            $paymentMethod = (string) $order->get_payment_method();
            if ($paymentMethod !== '' && $paymentMethod !== 'nemipay_codi') {
                $this->logger->warning('Rejected callback for non-NemiPay order', ['order_id' => $orderId]);
                return new \WP_REST_Response(['received' => true, 'matched' => false], 200);
            }
        }

        $settings = $this->options->get_settings();
        $lastVerified = (string) ($settings['webhook_verified_at'] ?? '');
        $lastVerifiedTs = $lastVerified !== '' ? strtotime($lastVerified) : false;
        if ($lastVerifiedTs === false || $lastVerifiedTs < (time() - 1800)) {
            $this->options->update_settings(['webhook_verified_at' => gmdate('c')]);
        }

        $eventType = (string) ($payload['eventType'] ?? '');
        if ($eventType === 'payment.confirmed') {
            $res = $this->paymentService->apply_verified_payment_confirmation($order, $payload, 'AWS_WEBHOOK');
            return new \WP_REST_Response(['received' => true, 'result' => $res], 200);
        }

        $payloadChargeId = (string) ($payload['chargeId'] ?? '');
        $storedChargeId = (string) $order->get_meta(OrderPaymentService::META_CHARGE_ID, true);
        $storedTenantId = (string) $order->get_meta(OrderPaymentService::META_TENANT_ID, true);
        if (
            $payloadChargeId === ''
            || $storedChargeId === ''
            || !hash_equals($storedChargeId, $payloadChargeId)
            || ($storedTenantId !== '' && !hash_equals($storedTenantId, $expectedTenantId))
        ) {
            $this->logger->warning('Rejected callback event due to charge/tenant mismatch', ['order_id' => $orderId]);
            return new \WP_REST_Response(['received' => true, 'matched' => false], 200);
        }

        if ($eventType === 'payment.overpayment') {
            $this->paymentService->record_overpayment_alert($order, $payload);
            return new \WP_REST_Response(['received' => true, 'overpaymentRecorded' => true], 200);
        }

        if ($eventType === 'payment.under_review') {
            $order->update_meta_data(OrderPaymentService::META_STATUS, 'UNDER_REVIEW');
            $order->update_status('on-hold', __('NemiPay: pago marcado en revisión por AWS.', 'nemipay-wordpress'));
            $order->save();
            return new \WP_REST_Response(['received' => true, 'underReview' => true], 200);
        }

        return new \WP_REST_Response(['received' => true, 'ignored' => true], 200);
    }
}
