<?php

declare(strict_types=1);

use NemiPay\WooCommerce\Api\AwsApiClient;
use NemiPay\WooCommerce\Api\HmacSigner;
use NemiPay\WooCommerce\Config\OptionsRepository;
use NemiPay\WooCommerce\Crypto\SecretVault;
use NemiPay\WooCommerce\Services\OrderPaymentService;
use NemiPay\WooCommerce\Support\Logger;
use PHPUnit\Framework\TestCase;

final class OrderPaymentServiceTest extends TestCase
{
    private function makeService(): OrderPaymentService
    {
        $vault = new SecretVault('unit-test-key');
        $options = new OptionsRepository($vault);
        $logger = new Logger();
        $client = new AwsApiClient($options, new HmacSigner(), $logger);
        return new OrderPaymentService($client, $options, $logger);
    }

    public function test_decimal_to_cents_exact_without_float_drift(): void
    {
        $this->assertSame(1, OrderPaymentService::decimal_to_cents('0.01'));
        $this->assertSame(2, OrderPaymentService::decimal_to_cents('0.02'));
        $this->assertSame(1999, OrderPaymentService::decimal_to_cents('19.99'));
        $this->assertSame(15050, OrderPaymentService::decimal_to_cents('150.5'));
        $this->assertSame(10024, OrderPaymentService::decimal_to_cents('100.235'));
    }

    public function test_confirms_order_only_when_exact_amount_and_currency_match(): void
    {
        $service = $this->makeService();
        $order = new WC_Order(501, '199.00', 'MXN');
        $order->update_meta_data(OrderPaymentService::META_CHARGE_ID, 'chg_1');

        $res = $service->apply_verified_payment_confirmation(
            $order,
            [
                'chargeId' => 'chg_1',
                'amountCents' => 19900,
                'currency' => 'MXN',
                'peyTransactionId' => '01TX123',
                'peyTrackingKey' => 'TK9988',
                'peyCodiQrId' => 'qr_1',
                'paidAt' => '2026-12-03T16:00:00Z',
            ],
            'AWS_WEBHOOK'
        );

        $this->assertTrue($res['applied']);
        $this->assertTrue($order->is_paid());
        $this->assertSame('01TX123', $order->get_transaction_id());
        $this->assertSame('CONFIRMED', $order->get_meta(OrderPaymentService::META_STATUS));

        // Second confirmation attempt must be idempotent
        $res2 = $service->apply_verified_payment_confirmation(
            $order,
            ['chargeId' => 'chg_1', 'amountCents' => 19900, 'currency' => 'MXN', 'peyTransactionId' => '01TX123'],
            'AWS_SYNC'
        );
        $this->assertFalse($res2['applied']);
        $this->assertSame('ALREADY_PAID', $res2['reason']);
    }

    public function test_holds_order_on_amount_mismatch_and_never_marks_paid(): void
    {
        $service = $this->makeService();
        $order = new WC_Order(502, '250.00', 'MXN');
        $order->update_meta_data(OrderPaymentService::META_CHARGE_ID, 'chg_2');

        $res = $service->apply_verified_payment_confirmation(
            $order,
            [
                'chargeId' => 'chg_2',
                'amountCents' => 1000,
                'currency' => 'MXN',
                'peyTransactionId' => '01TX999',
            ],
            'AWS_WEBHOOK'
        );

        $this->assertFalse($res['applied']);
        $this->assertSame('AMOUNT_MISMATCH', $res['reason']);
        $this->assertFalse($order->is_paid());
        $this->assertSame('on-hold', $order->get_status());
    }

    public function test_records_overpayment_alert_without_recompleting_order(): void
    {
        $service = $this->makeService();
        $order = new WC_Order(503, '100.00', 'MXN');
        $order->payment_complete('01TX_FIRST');

        $service->record_overpayment_alert($order, [
            'peyTransactionId' => '01TX_SECOND',
            'amountCents' => 10000,
        ]);

        // Duplicate overpayment transaction ID must not add duplicate notes
        $service->record_overpayment_alert($order, [
            'peyTransactionId' => '01TX_SECOND',
            'amountCents' => 10000,
        ]);

        $this->assertCount(1, $order->notes);
        $this->assertStringContainsString('01TX_SECOND', $order->notes[0]);
    }

    public function test_rejects_missing_charge_id_and_tenant_mismatch(): void
    {
        $vault = new SecretVault('unit-test-key');
        $options = new OptionsRepository($vault);
        $options->update_settings(['tenant_id' => 'tenant_store_a']);
        $logger = new Logger();
        $client = new AwsApiClient($options, new HmacSigner(), $logger);
        $service = new OrderPaymentService($client, $options, $logger);

        $order = new WC_Order(504, '100.00', 'MXN');
        $order->update_meta_data(OrderPaymentService::META_CHARGE_ID, 'chg_504');
        $order->update_meta_data(OrderPaymentService::META_TENANT_ID, 'tenant_store_a');

        $missingCharge = $service->apply_verified_payment_confirmation(
            $order,
            ['amountCents' => 10000, 'currency' => 'MXN'],
            'AWS_WEBHOOK'
        );
        $this->assertFalse($missingCharge['applied']);
        $this->assertSame('CHARGE_ID_MISMATCH', $missingCharge['reason']);

        $tenantMismatch = $service->apply_verified_payment_confirmation(
            $order,
            ['chargeId' => 'chg_504', 'tenantId' => 'tenant_store_b', 'amountCents' => 10000, 'currency' => 'MXN'],
            'AWS_WEBHOOK'
        );
        $this->assertFalse($tenantMismatch['applied']);
        $this->assertSame('TENANT_MISMATCH', $tenantMismatch['reason']);
        $this->assertFalse($order->is_paid());
    }
}
