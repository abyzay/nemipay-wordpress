<?php

declare(strict_types=1);

use NemiPay\WooCommerce\Plugin;
use NemiPay\WooCommerce\Services\OrderPaymentService;

defined('ABSPATH') || exit;

final class WC_Gateway_NemiPay extends \WC_Payment_Gateway
{
    public function __construct()
    {
        $this->id = 'nemipay_codi';
        $this->icon = NEMIPAY_WC_URL . 'assets/images/codi-badge.svg';
        $this->has_fields = false;
        $this->method_title = __('NemiPay CoDi (QR)', 'nemipay-wordpress');
        $this->method_description = __(
            'Acepta pagos instantáneos sin comisiones por transacción mediante códigos QR CoDi generados por Pey.',
            'nemipay-wordpress'
        );
        $this->supports = ['products'];

        $this->init_form_fields();
        $this->init_settings();

        $this->title = (string) $this->get_option('title', __('Pago con CoDi (QR)', 'nemipay-wordpress'));
        $this->description = (string) $this->get_option(
            'description',
            __('Escanea el código QR CoDi desde la app de tu banco en México y paga al instante.', 'nemipay-wordpress')
        );
        $this->enabled = (string) $this->get_option('enabled', 'no');

        add_action('woocommerce_update_options_payment_gateways_' . $this->id, [$this, 'process_admin_options']);
        add_action('woocommerce_receipt_' . $this->id, [$this, 'receipt_page']);
        add_action('woocommerce_admin_order_data_after_order_details', [$this, 'render_admin_order_meta']);
    }

    public function init_form_fields(): void
    {
        $wizardUrl = admin_url('admin.php?page=nemipay-wizard');
        $panelUrl = admin_url('admin.php?page=nemipay');

        $this->form_fields = [
            'enabled' => [
                'title' => __('Habilitar / Deshabilitar', 'nemipay-wordpress'),
                'type' => 'checkbox',
                'label' => __('Habilitar NemiPay CoDi en el checkout', 'nemipay-wordpress'),
                'default' => 'no',
            ],
            'title' => [
                'title' => __('Título en Checkout', 'nemipay-wordpress'),
                'type' => 'text',
                'description' => __('Nombre que verá el cliente al seleccionar el método de pago.', 'nemipay-wordpress'),
                'default' => __('Pago con CoDi (QR)', 'nemipay-wordpress'),
                'desc_tip' => true,
            ],
            'description' => [
                'title' => __('Descripción', 'nemipay-wordpress'),
                'type' => 'textarea',
                'description' => __('Texto explicativo mostrado debajo del método de pago en el checkout.', 'nemipay-wordpress'),
                'default' => __('Escanea el código QR CoDi desde la app de tu banco en México y confirma en segundos.', 'nemipay-wordpress'),
                'desc_tip' => true,
            ],
            'setup_notice' => [
                'title' => __('Panel y Credenciales Pey', 'nemipay-wordpress'),
                'type' => 'title',
                'description' => sprintf(
                    /* translators: 1: wizard URL, 2: dashboard URL */
                    __('Configura tu API Key de Pey, webhook y cuenta CLABE desde el <a href="%1$s">Asistente de NemiPay</a> o consulta tus movimientos en el <a href="%2$s">Panel NemiPay</a>.', 'nemipay-wordpress'),
                    esc_url($wizardUrl),
                    esc_url($panelUrl)
                ),
            ],
        ];
    }

    public function is_available(): bool
    {
        if (!parent::is_available()) {
            return false;
        }

        if (strtoupper((string) get_woocommerce_currency()) !== 'MXN') {
            return false;
        }

        $plugin = Plugin::instance();
        if (!$plugin->options()->is_connected()) {
            return false;
        }

        return true;
    }

    /**
     * @param int $order_id
     * @return array{result: string, redirect?: string}
     */
    public function process_payment($order_id): array
    {
        $order = wc_get_order($order_id);
        if (!$order instanceof \WC_Order) {
            wc_add_notice(__('No se pudo encontrar el pedido.', 'nemipay-wordpress'), 'error');
            return ['result' => 'failure'];
        }

        try {
            $plugin = Plugin::instance();
            $order->update_status('pending', __('Esperando pago mediante código QR CoDi (NemiPay / Pey).', 'nemipay-wordpress'));
            $plugin->payment_service()->create_or_reuse_charge_for_order($order);

            if (function_exists('WC') && WC()->cart) {
                WC()->cart->empty_cart();
            }

            return [
                'result' => 'success',
                'redirect' => $order->get_checkout_payment_url(true),
            ];
        } catch (\Throwable $e) {
            Plugin::instance()->logger()->error('process_payment failed', [
                'order_id' => $order_id,
                'error' => $e->getMessage(),
            ]);
            wc_add_notice(
                __('No pudimos generar el código QR CoDi en este momento. Por favor intenta de nuevo.', 'nemipay-wordpress'),
                'error'
            );
            return ['result' => 'failure'];
        }
    }

    public function receipt_page(int $order_id): void
    {
        $order = wc_get_order($order_id);
        if (!$order instanceof \WC_Order) {
            return;
        }

        if ($order->is_paid()) {
            wp_safe_redirect($order->get_checkout_order_received_url());
            exit;
        }

        $plugin = Plugin::instance();
        $charge = [];
        $errorMessage = '';

        try {
            $charge = $plugin->payment_service()->create_or_reuse_charge_for_order($order);
        } catch (\Throwable $e) {
            $plugin->logger()->error('receipt_page QR generation failed', [
                'order_id' => $order->get_id(),
                'error' => $e->getMessage(),
            ]);
            $errorMessage = __('No pudimos generar el código QR CoDi en este momento. Haz clic en "Generar nuevo QR" o intenta más tarde.', 'nemipay-wordpress');
        }

        wp_enqueue_style(
            'nemipay-checkout-qr',
            NEMIPAY_WC_URL . 'assets/css/checkout-qr.css',
            [],
            NEMIPAY_WC_VERSION
        );
        wp_enqueue_script(
            'nemipay-checkout-qr',
            NEMIPAY_WC_URL . 'assets/js/checkout-qr.js',
            [],
            NEMIPAY_WC_VERSION,
            true
        );

        $orderKey = (string) $order->get_order_key();
        wp_localize_script(
            'nemipay-checkout-qr',
            'nemipayCheckoutConfig',
            [
                'orderId' => $order->get_id(),
                'orderNumber' => (string) $order->get_order_number(),
                'orderKey' => $orderKey,
                'statusUrl' => esc_url_raw(
                    rest_url('nemipay/v1/orders/' . $order->get_id() . '/status')
                ),
                'regenerateUrl' => esc_url_raw(
                    rest_url('nemipay/v1/orders/' . $order->get_id() . '/regenerate-qr')
                ),
                'nonce' => wp_create_nonce('wp_rest'),
                'expiresAt' => (string) ($charge['expiresAt'] ?? ''),
                'pollIntervalMs' => 5000,
                'i18n' => [
                    'waiting' => __('Esperando confirmación del banco...', 'nemipay-wordpress'),
                    'checking' => __('Verificando pago con Pey...', 'nemipay-wordpress'),
                    'confirmed' => __('¡Pago CoDi confirmado! Redirigiendo...', 'nemipay-wordpress'),
                    'expired' => __('El código QR expiró. Genera uno nuevo para completar tu pago.', 'nemipay-wordpress'),
                    'regenerating' => __('Generando nuevo QR CoDi...', 'nemipay-wordpress'),
                    'error' => __('No pudimos verificar el estado. Reintentando...', 'nemipay-wordpress'),
                ],
            ]
        );

        $qrImage = (string) ($charge['qrImage'] ?? '');
        $codiQrId = (string) ($charge['peyCodiQrId'] ?? '');
        $expiresAt = (string) ($charge['expiresAt'] ?? '');
        $amountFormatted = $order->get_formatted_order_total();
        $logoUrl = NEMIPAY_WC_URL . 'assets/images/nemipay-logo.svg';

        include NEMIPAY_WC_DIR . 'public/templates/codi-qr-checkout.php';
    }

    public function render_admin_order_meta(\WC_Order $order): void
    {
        if ($order->get_payment_method() !== $this->id) {
            return;
        }

        $chargeId = (string) $order->get_meta(OrderPaymentService::META_CHARGE_ID, true);
        $qrId = (string) $order->get_meta(OrderPaymentService::META_CODI_QR_ID, true);
        $txId = (string) $order->get_meta(OrderPaymentService::META_PEY_TX_ID, true);
        $trackingKey = (string) $order->get_meta(OrderPaymentService::META_TRACKING_KEY, true);
        $status = (string) $order->get_meta(OrderPaymentService::META_STATUS, true);

        if ($chargeId === '' && $qrId === '') {
            return;
        }

        $rowStyle = 'margin:0 0 6px;float:none;width:100%;';
        $codeStyle = 'display:inline-block;max-width:100%;word-break:break-all;overflow-wrap:anywhere;box-sizing:border-box;';

        echo '<div class="nemipay-admin-order-meta" style="width:100%;box-sizing:border-box;clear:both;margin-top:12px;padding:12px;border:1px solid #DCC7FA;border-radius:8px;background:#FAF7FF;">';
        echo '<h4 style="margin:0 0 8px;color:#7200D9;">' . esc_html__('Detalles NemiPay CoDi', 'nemipay-wordpress') . '</h4>';
        echo '<p style="' . esc_attr($rowStyle) . '"><strong>' . esc_html__('Estado:', 'nemipay-wordpress') . '</strong> ' . esc_html($status !== '' ? $status : 'PENDING') . '</p>';

        $codeFields = [
            __('Charge ID:', 'nemipay-wordpress') => $chargeId,
            __('QR CoDi (IDC):', 'nemipay-wordpress') => $qrId,
            __('Transacción Pey:', 'nemipay-wordpress') => $txId,
            __('Clave de rastreo Banxico:', 'nemipay-wordpress') => $trackingKey,
        ];

        foreach ($codeFields as $label => $value) {
            if ($value === '') {
                continue;
            }
            echo '<p style="' . esc_attr($rowStyle) . '"><strong>' . esc_html($label) . '</strong> <code style="' . esc_attr($codeStyle) . '">' . esc_html($value) . '</code></p>';
        }
        echo '</div>';
    }
}
