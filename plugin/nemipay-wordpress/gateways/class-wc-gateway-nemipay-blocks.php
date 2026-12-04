<?php

declare(strict_types=1);

use Automattic\WooCommerce\Blocks\Payments\Integrations\AbstractPaymentMethodType;
use NemiPay\WooCommerce\Plugin;

defined('ABSPATH') || exit;

final class WC_Gateway_NemiPay_Blocks extends AbstractPaymentMethodType
{
    /**
     * @var string
     */
    protected $name = 'nemipay_codi';

    public function initialize(): void
    {
        $this->settings = get_option('woocommerce_nemipay_codi_settings', []);
        if (!is_array($this->settings)) {
            $this->settings = [];
        }
    }

    public function is_active(): bool
    {
        $enabled = ($this->settings['enabled'] ?? 'no') === 'yes';
        if (!$enabled) {
            return false;
        }

        if (function_exists('get_woocommerce_currency') && strtoupper((string) get_woocommerce_currency()) !== 'MXN') {
            return false;
        }

        return Plugin::instance()->options()->is_connected();
    }

    /**
     * @return array<int, string>
     */
    public function get_payment_method_script_handles(): array
    {
        wp_register_script(
            'nemipay-blocks-checkout',
            NEMIPAY_WC_URL . 'assets/js/blocks-checkout.js',
            ['wc-blocks-registry', 'wc-settings', 'wp-element', 'wp-html-entities', 'wp-i18n'],
            NEMIPAY_WC_VERSION,
            true
        );

        return ['nemipay-blocks-checkout'];
    }

    /**
     * @return array<int, string>
     */
    public function get_payment_method_script_handles_for_admin(): array
    {
        return $this->get_payment_method_script_handles();
    }

    /**
     * @return array<int, string>
     */
    public function get_supported_features(): array
    {
        return ['products'];
    }

    /**
     * @return array<string, mixed>
     */
    public function get_payment_method_data(): array
    {
        return [
            'title' => (string) ($this->settings['title'] ?? __('Pago con CoDi (QR)', 'nemipay-wordpress')),
            'description' => (string) (
                $this->settings['description']
                ?? __('Escanea el código QR CoDi desde la app de tu banco en México y confirma en segundos.', 'nemipay-wordpress')
            ),
            'icon' => NEMIPAY_WC_URL . 'assets/images/codi-badge.svg',
            'supports' => $this->get_supported_features(),
        ];
    }
}
