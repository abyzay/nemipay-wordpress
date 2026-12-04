<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Rest;

use NemiPay\WooCommerce\Services\OrderPaymentService;
use NemiPay\WooCommerce\Support\Logger;

defined('ABSPATH') || exit;

final class OrderStatusController
{
    public const ROUTE_NAMESPACE = 'nemipay/v1';

    private OrderPaymentService $paymentService;
    private Logger $logger;

    public function __construct(OrderPaymentService $paymentService, Logger $logger)
    {
        $this->paymentService = $paymentService;
        $this->logger = $logger;
    }

    public function register_routes(): void
    {
        register_rest_route(
            self::ROUTE_NAMESPACE,
            '/orders/(?P<order_id>\d+)/status',
            [
                'methods' => \WP_REST_Server::READABLE,
                'callback' => [$this, 'get_status'],
                'permission_callback' => [$this, 'verify_order_access'],
            ]
        );

        register_rest_route(
            self::ROUTE_NAMESPACE,
            '/orders/(?P<order_id>\d+)/regenerate-qr',
            [
                'methods' => \WP_REST_Server::CREATABLE,
                'callback' => [$this, 'regenerate_qr'],
                'permission_callback' => [$this, 'verify_order_access'],
            ]
        );
    }

    public function verify_order_access(\WP_REST_Request $request): bool|\WP_Error
    {
        $nonce = (string) ($request->get_header('X-WP-Nonce') ?: $request->get_param('_wpnonce'));
        if ($nonce === '' || !wp_verify_nonce($nonce, 'wp_rest')) {
            return new \WP_Error('rest_forbidden', __('Nonce de seguridad inválido.', 'nemipay-wordpress'), ['status' => 403]);
        }

        $orderId = absint($request->get_param('order_id'));
        $orderKey = sanitize_text_field((string) $request->get_param('key'));
        $order = $orderId > 0 ? wc_get_order($orderId) : false;

        if (!$order instanceof \WC_Order || $orderKey === '') {
            return new \WP_Error('rest_not_found', __('Pedido no encontrado.', 'nemipay-wordpress'), ['status' => 404]);
        }

        if (!hash_equals((string) $order->get_order_key(), $orderKey)) {
            return new \WP_Error('rest_forbidden', __('Clave de pedido inválida.', 'nemipay-wordpress'), ['status' => 403]);
        }

        if (method_exists($order, 'get_payment_method') && (string) $order->get_payment_method() !== 'nemipay_codi') {
            return new \WP_Error('rest_forbidden', __('Método de pago incompatible.', 'nemipay-wordpress'), ['status' => 403]);
        }

        return true;
    }

    public function get_status(\WP_REST_Request $request): \WP_REST_Response
    {
        $order = wc_get_order(absint($request->get_param('order_id')));
        if (!$order instanceof \WC_Order) {
            return new \WP_REST_Response(['error' => 'Pedido no encontrado'], 404);
        }

        $force = (string) $request->get_param('force') === '1';
        if ($force && function_exists('get_transient') && function_exists('set_transient')) {
            $manualCdKey = 'nemipay_manual_cd_' . $order->get_id();
            if (get_transient($manualCdKey) !== false) {
                $force = false;
            } else {
                set_transient($manualCdKey, '1', 3);
            }
        }

        try {
            $result = $this->paymentService->sync_order_status($order, $force);
            return new \WP_REST_Response($result, 200);
        } catch (\Throwable $e) {
            $this->logger->warning('Failed syncing order status', ['order_id' => $order->get_id(), 'error' => $e->getMessage()]);
            return new \WP_REST_Response(
                [
                    'paid' => $order->is_paid(),
                    'status' => (string) ($order->get_meta(OrderPaymentService::META_STATUS, true) ?: 'AWAITING_PAYMENT'),
                    'expiresAt' => (string) $order->get_meta(OrderPaymentService::META_EXPIRES_AT, true),
                ],
                200
            );
        }
    }

    public function regenerate_qr(\WP_REST_Request $request): \WP_REST_Response
    {
        $order = wc_get_order(absint($request->get_param('order_id')));
        if (!$order instanceof \WC_Order) {
            return new \WP_REST_Response(['error' => 'Pedido no encontrado'], 404);
        }

        if ($order->is_paid()) {
            return new \WP_REST_Response(
                [
                    'paid' => true,
                    'status' => 'CONFIRMED',
                    'redirectUrl' => $order->get_checkout_order_received_url(),
                ],
                200
            );
        }

        if (!in_array((string) $order->get_status(), ['pending', 'failed'], true)) {
            return new \WP_REST_Response(
                ['error' => __('El estado actual del pedido no permite generar un nuevo QR.', 'nemipay-wordpress')],
                409
            );
        }

        if (function_exists('get_transient') && function_exists('set_transient')) {
            $regenCdKey = 'nemipay_regen_cd_' . $order->get_id();
            if (get_transient($regenCdKey) !== false) {
                return new \WP_REST_Response(
                    ['error' => __('Espera unos segundos antes de generar otro código QR.', 'nemipay-wordpress')],
                    429
                );
            }
            set_transient($regenCdKey, '1', 15);
        }

        try {
            $charge = $this->paymentService->create_or_reuse_charge_for_order($order, true);
            return new \WP_REST_Response(
                [
                    'paid' => false,
                    'status' => (string) ($charge['status'] ?? 'AWAITING_PAYMENT'),
                    'qrImage' => (string) ($charge['qrImage'] ?? ''),
                    'qrString' => (string) ($charge['qrString'] ?? ''),
                    'expiresAt' => (string) ($charge['expiresAt'] ?? ''),
                ],
                200
            );
        } catch (\Throwable $e) {
            $this->logger->error('QR regeneration failed', ['order_id' => $order->get_id(), 'error' => $e->getMessage()]);
            return new \WP_REST_Response(
                ['error' => __('No pudimos generar un nuevo código QR CoDi en este momento.', 'nemipay-wordpress')],
                502
            );
        }
    }
}
