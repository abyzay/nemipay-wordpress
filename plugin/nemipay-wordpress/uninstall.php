<?php
/**
 * Uninstall cleanup for NemiPay para WooCommerce.
 */

defined('WP_UNINSTALL_PLUGIN') || exit;

$settings = get_option('nemipay_settings', []);
$should_remove = is_array($settings) && !empty($settings['remove_data_on_uninstall']);

if ($should_remove) {
    delete_option('nemipay_settings');
    delete_option('nemipay_secrets_enc');
    delete_option('nemipay_onboarding_state');
    delete_option('nemipay_recent_logs');
    delete_option('woocommerce_nemipay_codi_settings');

    global $wpdb;
    if ($wpdb instanceof wpdb) {
        $like_transient = $wpdb->esc_like('_transient_nemipay_') . '%';
        $like_timeout = $wpdb->esc_like('_transient_timeout_nemipay_') . '%';
        // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
        $wpdb->query(
            $wpdb->prepare(
                "DELETE FROM {$wpdb->options} WHERE option_name LIKE %s OR option_name LIKE %s",
                $like_transient,
                $like_timeout
            )
        );
    }
}
