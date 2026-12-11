<?php
/**
 * Plugin Name: NemiPay para WooCommerce
 * Plugin URI: https://github.com/abyzay/nemipay
 * Description: Pasarela de pagos que permite a cualquier comercio con WordPress y WooCommerce aceptar pagos CoDi mediante códigos QR generados por Pey.
 * Version: 1.1.1
 * Author: NemiPay
 * Author URI: https://nemipay.netlify.app/
 * Text Domain: nemipay-wordpress
 * Domain Path: /languages
 * Requires at least: 6.2
 * Requires PHP: 8.1
 * WC requires at least: 8.0
 * WC tested up to: 9.6
 * License: MIT
 * License URI: https://opensource.org/licenses/MIT
 */

defined('ABSPATH') || exit;

define('NEMIPAY_WC_VERSION', '1.1.1');
define('NEMIPAY_WC_FILE', __FILE__);
define('NEMIPAY_WC_DIR', plugin_dir_path(__FILE__));
define('NEMIPAY_WC_URL', plugin_dir_url(__FILE__));
define('NEMIPAY_WC_BASENAME', plugin_basename(__FILE__));
if (!defined('NEMIPAY_WC_DEFAULT_API_URL')) {
    define('NEMIPAY_WC_DEFAULT_API_URL', 'https://f0hxiy9wm1.execute-api.us-east-2.amazonaws.com/dev');
}

require_once NEMIPAY_WC_DIR . 'includes/Autoloader.php';
\NemiPay\WooCommerce\Autoloader::register();

register_activation_hook(__FILE__, [\NemiPay\WooCommerce\Activator::class, 'activate']);
register_deactivation_hook(__FILE__, [\NemiPay\WooCommerce\Deactivator::class, 'deactivate']);

add_action(
    'before_woocommerce_init',
    static function (): void {
        if (class_exists(\Automattic\WooCommerce\Utilities\FeaturesUtil::class)) {
            \Automattic\WooCommerce\Utilities\FeaturesUtil::declare_compatibility(
                'custom_order_tables',
                __FILE__,
                true
            );
            \Automattic\WooCommerce\Utilities\FeaturesUtil::declare_compatibility(
                'cart_checkout_blocks',
                __FILE__,
                true
            );
        }
    }
);

add_action(
    'woocommerce_blocks_loaded',
    static function (): void {
        if (!class_exists('WooCommerce')) {
            return;
        }

        \NemiPay\WooCommerce\Plugin::instance()->register_blocks_support();
    }
);

add_action(
    'plugins_loaded',
    static function (): void {
        if (!class_exists('WooCommerce') || !class_exists('WC_Payment_Gateway')) {
            add_action(
                'admin_notices',
                static function (): void {
                    if (!current_user_can('activate_plugins')) {
                        return;
                    }
                    echo '<div class="notice notice-error"><p>';
                    echo esc_html__(
                        'NemiPay para WooCommerce requiere que WooCommerce esté instalado y activo.',
                        'nemipay-wordpress'
                    );
                    echo '</p></div>';
                }
            );
            return;
        }

        \NemiPay\WooCommerce\Plugin::instance()->boot();
    },
    20
);
