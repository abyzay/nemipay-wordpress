<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Services;

use NemiPay\WooCommerce\Api\AwsApiClient;
use NemiPay\WooCommerce\Config\OptionsRepository;
use NemiPay\WooCommerce\Support\Logger;

defined('ABSPATH') || exit;

final class OrderPaymentService
{
    public const META_CHARGE_ID = '_nemipay_charge_id';
    public const META_CODI_QR_ID = '_nemipay_codi_qr_id';
    public const META_QR_STRING = '_nemipay_qr_string';
    public const META_QR_IMAGE = '_nemipay_qr_image';
    public const META_EXPIRES_AT = '_nemipay_expires_at';
    public const META_STATUS = '_nemipay_status';
    public const META_AMOUNT_CENTS = '_nemipay_amount_cents';
    public const META_PEY_TX_ID = '_nemipay_pey_transaction_id';
    public const META_TRACKING_KEY = '_nemipay_tracking_key';
    public const META_PAID_AT = '_nemipay_paid_at';
    public const META_TENANT_ID = '_nemipay_tenant_id';
    public const META_OVERPAY_TXS = '_nemipay_overpay_txs';

    private AwsApiClient $awsClient;
    private OptionsRepository $options;
    private Logger $logger;

    public function __construct(AwsApiClient $awsClient, OptionsRepository $options, Logger $logger)
    {
        $this->awsClient = $awsClient;
        $this->options = $options;
        $this->logger = $logger;
    }

    /**
     * Convert a decimal MXN string/number into exact integer centavos without float drift.
     */
    public static function decimal_to_cents(string|float|int $amount): int
    {
        $raw = trim((string) $amount);
        if ($raw === '' || !preg_match('/^-?\d+(?:\.\d+)?$/', $raw)) {
            throw new \InvalidArgumentException('Importe inválido.');
        }
        if (str_starts_with($raw, '-')) {
            throw new \InvalidArgumentException('El importe no puede ser negativo.');
        }

        $parts = explode('.', $raw, 2);
        $pesos = (int) $parts[0];
        $frac = $parts[1] ?? '';
        $fracPadded = str_pad($frac, 3, '0');
        $centsTwoDigits = (int) substr($fracPadded, 0, 2);
        $thirdDigit = (int) $fracPadded[2];
        $total = $pesos * 100 + $centsTwoDigits + ($thirdDigit >= 5 ? 1 : 0);

        return $total;
    }

    /**
     * @return array<string, mixed>
     */
    public function create_or_reuse_charge_for_order(\WC_Order $order, bool $forceNew = false): array
    {
        $currency = strtoupper((string) $order->get_currency());
        if ($currency !== 'MXN') {
            throw new \RuntimeException('NemiPay CoDi solo acepta pedidos en pesos mexicanos (MXN).');
        }

        $amountCents = self::decimal_to_cents($order->get_total());
        if ($amountCents <= 0) {
            throw new \RuntimeException('El total del pedido debe ser mayor a $0.00 MXN.');
        }

        $existingChargeId = (string) $order->get_meta(self::META_CHARGE_ID, true);
        $existingStatus = (string) $order->get_meta(self::META_STATUS, true);
        $existingExpiresAt = (string) $order->get_meta(self::META_EXPIRES_AT, true);
        $existingAmountCents = (int) $order->get_meta(self::META_AMOUNT_CENTS, true);
        $existingQrImage = (string) $order->get_meta(self::META_QR_IMAGE, true);
        $existingTenantId = (string) $order->get_meta(self::META_TENANT_ID, true);
        $currentTenantId = $this->options->get_tenant_id();

        if (
            !$forceNew &&
            $existingChargeId !== '' &&
            $existingStatus === 'AWAITING_PAYMENT' &&
            $existingAmountCents === $amountCents &&
            $existingQrImage !== '' &&
            $existingExpiresAt !== '' &&
            ($existingTenantId === '' || $currentTenantId === '' || hash_equals($existingTenantId, $currentTenantId))
        ) {
            $expTs = strtotime($existingExpiresAt);
            if ($expTs !== false && $expTs > (time() + 60)) {
                return [
                    'chargeId' => $existingChargeId,
                    'peyCodiQrId' => (string) $order->get_meta(self::META_CODI_QR_ID, true),
                    'qrString' => (string) $order->get_meta(self::META_QR_STRING, true),
                    'qrImage' => $existingQrImage,
                    'expiresAt' => $existingExpiresAt,
                    'status' => $existingStatus,
                    'amountCents' => $existingAmountCents,
                ];
            }
        }

        $settings = $this->options->get_settings();
        $ttlSeconds = max(360, min(86400, (int) ($settings['checkout_ttl_seconds'] ?? 600)));

        $orderNumber = (string) $order->get_order_number();
        $storeName = function_exists('get_bloginfo') ? (string) get_bloginfo('name') : 'Tienda';
        $concept = trim(sprintf('Pedido #%s %s', $orderNumber, $storeName));
        if (function_exists('mb_substr')) {
            $concept = mb_substr($concept, 0, 40);
        } else {
            $concept = substr($concept, 0, 40);
        }

        $charge = $this->awsClient->create_charge([
            'wcOrderId' => (string) $order->get_id(),
            'wcOrderNumber' => $orderNumber,
            'wcOrderKey' => (string) $order->get_order_key(),
            'amountCents' => $amountCents,
            'currency' => 'MXN',
            'concept' => $concept,
            'ttlSeconds' => $ttlSeconds,
        ]);

        $order->update_meta_data(self::META_CHARGE_ID, (string) ($charge['chargeId'] ?? ''));
        $order->update_meta_data(self::META_CODI_QR_ID, (string) ($charge['peyCodiQrId'] ?? ''));
        $order->update_meta_data(self::META_QR_STRING, (string) ($charge['qrString'] ?? ''));
        $order->update_meta_data(self::META_QR_IMAGE, (string) ($charge['qrImage'] ?? ''));
        $order->update_meta_data(self::META_EXPIRES_AT, (string) ($charge['expiresAt'] ?? ''));
        $order->update_meta_data(self::META_STATUS, (string) ($charge['status'] ?? 'AWAITING_PAYMENT'));
        $order->update_meta_data(self::META_AMOUNT_CENTS, $amountCents);
        if ($currentTenantId !== '') {
            $order->update_meta_data(self::META_TENANT_ID, $currentTenantId);
        }
        $order->save();

        $this->logger->info('Charge created for WooCommerce order', [
            'order_id' => $order->get_id(),
            'charge_id' => (string) ($charge['chargeId'] ?? ''),
            'amount_cents' => $amountCents,
        ]);

        return $charge;
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function apply_verified_payment_confirmation(\WC_Order $order, array $payload, string $source): array
    {
        $currency = strtoupper((string) $order->get_currency());
        $expectedCents = self::decimal_to_cents($order->get_total());
        $receivedCents = isset($payload['amountCents']) ? (int) $payload['amountCents'] : 0;
        $receivedCurrency = strtoupper((string) ($payload['currency'] ?? 'MXN'));
        $txId = (string) ($payload['peyTransactionId'] ?? '');
        $trackingKey = (string) ($payload['peyTrackingKey'] ?? '');
        $codiQrId = (string) ($payload['peyCodiQrId'] ?? '');
        $chargeId = (string) ($payload['chargeId'] ?? '');

        $storedChargeId = (string) $order->get_meta(self::META_CHARGE_ID, true);
        if ($chargeId === '' || $storedChargeId === '' || !hash_equals($storedChargeId, $chargeId)) {
            $this->logger->warning('Charge ID mismatch or missing on order confirmation', [
                'order_id' => $order->get_id(),
                'expected_charge_id' => $storedChargeId,
                'received_charge_id' => $chargeId,
            ]);
            return ['applied' => false, 'reason' => 'CHARGE_ID_MISMATCH'];
        }

        $currentTenantId = $this->options->get_tenant_id();
        $storedTenantId = (string) $order->get_meta(self::META_TENANT_ID, true);
        $payloadTenantId = (string) ($payload['tenantId'] ?? '');
        if (
            ($storedTenantId !== '' && $currentTenantId !== '' && !hash_equals($storedTenantId, $currentTenantId))
            || ($payloadTenantId !== '' && $currentTenantId !== '' && !hash_equals($currentTenantId, $payloadTenantId))
        ) {
            $this->logger->warning('Tenant ID mismatch on order confirmation', [
                'order_id' => $order->get_id(),
            ]);
            return ['applied' => false, 'reason' => 'TENANT_MISMATCH'];
        }

        if (method_exists($order, 'get_payment_method')) {
            $paymentMethod = (string) $order->get_payment_method();
            if ($paymentMethod !== '' && $paymentMethod !== 'nemipay_codi') {
                $this->logger->warning('Payment method mismatch on order confirmation', [
                    'order_id' => $order->get_id(),
                    'payment_method' => $paymentMethod,
                ]);
                return ['applied' => false, 'reason' => 'PAYMENT_METHOD_MISMATCH'];
            }
        }

        if ($currency !== 'MXN' || $receivedCurrency !== 'MXN' || $receivedCents !== $expectedCents) {
            $order->update_meta_data(self::META_STATUS, 'UNDER_REVIEW');
            $order->add_order_note(
                sprintf(
                    /* translators: 1: expected cents, 2: received cents */
                    __('NemiPay: discrepancia de importe/moneda detectada (esperado %1$d cts, recibido %2$d cts). Pedido retenido para revisión.', 'nemipay-wordpress'),
                    $expectedCents,
                    $receivedCents
                )
            );
            $order->update_status('on-hold');
            $order->save();

            $this->logger->warning('Order held due to amount mismatch', [
                'order_id' => $order->get_id(),
                'expected_cents' => $expectedCents,
                'received_cents' => $receivedCents,
            ]);
            return ['applied' => false, 'reason' => 'AMOUNT_MISMATCH'];
        }

        if ($order->is_paid()) {
            return ['applied' => false, 'reason' => 'ALREADY_PAID'];
        }

        if (!$this->acquire_order_lock($order->get_id())) {
            return ['applied' => false, 'reason' => 'LOCK_CONTENTION'];
        }

        try {
            if (function_exists('wc_get_order')) {
                $fresh = wc_get_order($order->get_id());
                if ($fresh instanceof \WC_Order && $fresh->is_paid()) {
                    return ['applied' => false, 'reason' => 'ALREADY_PAID'];
                }
            }

            $order->update_meta_data(self::META_STATUS, 'CONFIRMED');
            if ($txId !== '') {
                $order->update_meta_data(self::META_PEY_TX_ID, $txId);
            }
            if ($trackingKey !== '') {
                $order->update_meta_data(self::META_TRACKING_KEY, $trackingKey);
            }
            if (!empty($payload['paidAt'])) {
                $order->update_meta_data(self::META_PAID_AT, (string) $payload['paidAt']);
            }
            if ($codiQrId !== '') {
                $order->update_meta_data(self::META_CODI_QR_ID, $codiQrId);
            }

            $note = sprintf(
                /* translators: 1: source, 2: Pey transaction ID, 3: tracking key */
                __('Pago CoDi confirmado vía %1$s. Transacción Pey: %2$s | Clave de rastreo: %3$s', 'nemipay-wordpress'),
                $source,
                $txId !== '' ? $txId : 'N/A',
                $trackingKey !== '' ? $trackingKey : 'N/A'
            );
            $order->add_order_note($note);
            $order->payment_complete($txId);
            $order->save();

            $this->logger->info('WooCommerce order marked paid via verified NemiPay confirmation', [
                'order_id' => $order->get_id(),
                'source' => $source,
                'transaction_id' => $txId,
            ]);

            return ['applied' => true, 'status' => 'CONFIRMED'];
        } finally {
            $this->release_order_lock($order->get_id());
        }
    }

    /**
     * @param array<string, mixed> $payload
     */
    public function record_overpayment_alert(\WC_Order $order, array $payload): void
    {
        $chargeId = (string) ($payload['chargeId'] ?? '');
        $storedChargeId = (string) $order->get_meta(self::META_CHARGE_ID, true);
        if ($chargeId !== '' && $storedChargeId !== '' && !hash_equals($storedChargeId, $chargeId)) {
            $this->logger->warning('Ignored overpayment alert due to charge ID mismatch', [
                'order_id' => $order->get_id(),
                'expected_charge_id' => $storedChargeId,
                'received_charge_id' => $chargeId,
            ]);
            return;
        }

        $txId = (string) ($payload['peyTransactionId'] ?? '');
        $seenRaw = $order->get_meta(self::META_OVERPAY_TXS, true);
        $seen = is_array($seenRaw) ? $seenRaw : [];
        if ($txId !== '' && in_array($txId, $seen, true)) {
            return;
        }

        $cents = isset($payload['amountCents']) ? (int) $payload['amountCents'] : 0;
        $order->add_order_note(
            sprintf(
                /* translators: 1: transaction ID, 2: MXN amount */
                __('ALERTA NemiPay: se detectó un segundo pago sobre el mismo QR CoDi (Transacción: %1$s, Importe: $%2$.2f MXN). Requiere revisión/reembolso manual.', 'nemipay-wordpress'),
                $txId !== '' ? $txId : 'N/A',
                $cents / 100
            )
        );
        if ($txId !== '') {
            $seen[] = $txId;
            $order->update_meta_data(self::META_OVERPAY_TXS, array_slice($seen, -20));
        }
        $order->save();
    }

    /**
     * @return array<string, mixed>
     */
    public function sync_order_status(\WC_Order $order, bool $forceSync = false): array
    {
        if ($order->is_paid()) {
            return [
                'paid' => true,
                'status' => 'CONFIRMED',
                'redirectUrl' => $order->get_checkout_order_received_url(),
            ];
        }

        $chargeId = (string) $order->get_meta(self::META_CHARGE_ID, true);
        if ($chargeId === '') {
            return [
                'paid' => false,
                'status' => 'PENDING',
                'expiresAt' => '',
            ];
        }

        $localStatus = (string) ($order->get_meta(self::META_STATUS, true) ?: 'AWAITING_PAYMENT');
        $localExpiresAt = (string) $order->get_meta(self::META_EXPIRES_AT, true);
        $cooldownKey = 'nemipay_sync_cd_' . $order->get_id();

        if (!$forceSync && function_exists('get_transient') && get_transient($cooldownKey) !== false) {
            return [
                'paid' => false,
                'status' => $localStatus,
                'expiresAt' => $localExpiresAt,
            ];
        }

        $remote = $this->awsClient->get_charge($chargeId, true);
        if (function_exists('set_transient')) {
            set_transient($cooldownKey, '1', 10);
        }
        $remoteStatus = (string) ($remote['status'] ?? 'AWAITING_PAYMENT');

        if ($remoteStatus === 'CONFIRMED') {
            $this->apply_verified_payment_confirmation($order, $remote, 'AWS_SYNC');
            if ($order->is_paid()) {
                return [
                    'paid' => true,
                    'status' => 'CONFIRMED',
                    'redirectUrl' => $order->get_checkout_order_received_url(),
                ];
            }
        } elseif ($remoteStatus !== $localStatus) {
            $order->update_meta_data(self::META_STATUS, $remoteStatus);
            $order->save();
        }

        return [
            'paid' => false,
            'status' => $remoteStatus,
            'expiresAt' => (string) ($remote['expiresAt'] ?? $localExpiresAt),
        ];
    }

    public static function acquire_atomic_lock(string $lockKey, int $ttlSeconds = 15, string $group = 'nemipay_locks'): bool
    {
        $ttl = max(1, $ttlSeconds);
        if (function_exists('wp_using_ext_object_cache') && wp_using_ext_object_cache() && function_exists('wp_cache_add')) {
            return (bool) wp_cache_add($lockKey, '1', $group, $ttl);
        }

        if (isset($GLOBALS['wpdb']) && $GLOBALS['wpdb'] instanceof \wpdb) {
            $wpdb = $GLOBALS['wpdb'];
            $now = time();
            $optionName = '_transient_' . $lockKey;
            $timeoutName = '_transient_timeout_' . $lockKey;

            // Remove expired lock rows before atomic INSERT IGNORE
            // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
            $existingTimeout = $wpdb->get_var(
                $wpdb->prepare("SELECT option_value FROM {$wpdb->options} WHERE option_name = %s LIMIT 1", $timeoutName)
            );
            if ($existingTimeout !== null && (int) $existingTimeout < $now) {
                // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
                $wpdb->query(
                    $wpdb->prepare(
                        "DELETE FROM {$wpdb->options} WHERE option_name IN (%s, %s)",
                        $optionName,
                        $timeoutName
                    )
                );
            }

            // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
            $inserted = $wpdb->query(
                $wpdb->prepare(
                    "INSERT IGNORE INTO {$wpdb->options} (option_name, option_value, autoload) VALUES (%s, %s, 'no')",
                    $optionName,
                    '1'
                )
            );
            if ((int) $inserted !== 1) {
                return false;
            }

            // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
            $wpdb->query(
                $wpdb->prepare(
                    "INSERT INTO {$wpdb->options} (option_name, option_value, autoload) VALUES (%s, %s, 'no') ON DUPLICATE KEY UPDATE option_value = VALUES(option_value)",
                    $timeoutName,
                    (string) ($now + $ttl)
                )
            );
            return true;
        }

        if (function_exists('get_transient') && function_exists('set_transient')) {
            if (get_transient($lockKey) !== false) {
                return false;
            }
            return set_transient($lockKey, '1', $ttl);
        }
        return true;
    }

    public static function release_atomic_lock(string $lockKey, string $group = 'nemipay_locks'): void
    {
        if (function_exists('wp_using_ext_object_cache') && wp_using_ext_object_cache() && function_exists('wp_cache_delete')) {
            wp_cache_delete($lockKey, $group);
            return;
        }
        if (isset($GLOBALS['wpdb']) && $GLOBALS['wpdb'] instanceof \wpdb) {
            $wpdb = $GLOBALS['wpdb'];
            $optionName = '_transient_' . $lockKey;
            $timeoutName = '_transient_timeout_' . $lockKey;
            // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
            $wpdb->query(
                $wpdb->prepare(
                    "DELETE FROM {$wpdb->options} WHERE option_name IN (%s, %s)",
                    $optionName,
                    $timeoutName
                )
            );
            return;
        }
        if (function_exists('delete_transient')) {
            delete_transient($lockKey);
        }
    }

    private function acquire_order_lock(int $orderId): bool
    {
        return self::acquire_atomic_lock('nemipay_lock_ord_' . $orderId, 15, 'nemipay_locks');
    }

    private function release_order_lock(int $orderId): void
    {
        self::release_atomic_lock('nemipay_lock_ord_' . $orderId, 'nemipay_locks');
    }
}
