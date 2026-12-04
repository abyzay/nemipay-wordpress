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

        if (
            !$forceNew &&
            $existingChargeId !== '' &&
            $existingStatus === 'AWAITING_PAYMENT' &&
            $existingAmountCents === $amountCents &&
            $existingQrImage !== '' &&
            $existingExpiresAt !== ''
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
        if ($storedChargeId !== '' && $chargeId !== '' && $storedChargeId !== $chargeId) {
            $this->logger->warning('Charge ID mismatch on order confirmation', [
                'order_id' => $order->get_id(),
                'expected_charge_id' => $storedChargeId,
                'received_charge_id' => $chargeId,
            ]);
            return ['applied' => false, 'reason' => 'CHARGE_ID_MISMATCH'];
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
    }

    /**
     * @param array<string, mixed> $payload
     */
    public function record_overpayment_alert(\WC_Order $order, array $payload): void
    {
        $txId = (string) ($payload['peyTransactionId'] ?? '');
        $cents = isset($payload['amountCents']) ? (int) $payload['amountCents'] : 0;
        $order->add_order_note(
            sprintf(
                /* translators: 1: transaction ID, 2: MXN amount */
                __('ALERTA NemiPay: se detectó un segundo pago sobre el mismo QR CoDi (Transacción: %1$s, Importe: $%2$.2f MXN). Requiere revisión/reembolso manual.', 'nemipay-wordpress'),
                $txId !== '' ? $txId : 'N/A',
                $cents / 100
            )
        );
        $order->save();
    }

    /**
     * @return array<string, mixed>
     */
    public function sync_order_status(\WC_Order $order): array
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

        $remote = $this->awsClient->get_charge($chargeId, true);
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
        } elseif ($remoteStatus !== (string) $order->get_meta(self::META_STATUS, true)) {
            $order->update_meta_data(self::META_STATUS, $remoteStatus);
            $order->save();
        }

        return [
            'paid' => false,
            'status' => $remoteStatus,
            'expiresAt' => (string) ($remote['expiresAt'] ?? $order->get_meta(self::META_EXPIRES_AT, true)),
        ];
    }
}
