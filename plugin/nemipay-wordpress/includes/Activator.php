<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce;

defined('ABSPATH') || exit;

final class Activator
{
    public static function activate(): void
    {
        if (version_compare(PHP_VERSION, '8.1', '<')) {
            deactivate_plugins(NEMIPAY_WC_BASENAME);
            wp_die(
                esc_html__(
                    'NemiPay para WooCommerce requiere PHP 8.1 o superior.',
                    'nemipay-wordpress'
                )
            );
        }

        $defaults = [
            'api_base_url' => NEMIPAY_WC_DEFAULT_API_URL,
            'tenant_id' => '',
            'webhook_url' => '',
            'bank_account_mode' => 'API_KEY_DEFAULT',
            'checkout_ttl_seconds' => 600,
            'debug_logging' => false,
            'onboarding_step' => 1,
            'webhook_verified_at' => '',
            'remove_data_on_uninstall' => false,
        ];

        $existing = get_option('nemipay_settings', null);
        if (!is_array($existing)) {
            add_option('nemipay_settings', $defaults, '', 'no');
        } else {
            update_option('nemipay_settings', array_merge($defaults, $existing), false);
        }

        set_transient('nemipay_activation_redirect', 1, 60);
    }
}
