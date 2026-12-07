<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Admin;

use NemiPay\WooCommerce\Api\AwsApiClient;
use NemiPay\WooCommerce\Config\OptionsRepository;

defined('ABSPATH') || exit;

final class AdminMenu
{
    public const MENU_SLUG = 'nemipay';

    /** @var array<string, string> */
    private const PAGE_TO_TAB = [
        'nemipay' => 'overview',
        'nemipay-transactions' => 'transactions',
        'nemipay-settings' => 'settings',
        'nemipay-tools' => 'tools',
        'nemipay-wizard' => 'wizard',
    ];

    private OptionsRepository $options;
    private AwsApiClient $awsClient;

    public function __construct(OptionsRepository $options, AwsApiClient $awsClient)
    {
        $this->options = $options;
        $this->awsClient = $awsClient;
    }

    public function register(): void
    {
        add_action('admin_menu', [$this, 'register_menu']);
        add_action('admin_enqueue_scripts', [$this, 'enqueue_assets']);
    }

    public function register_menu(): void
    {
        $iconSvg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
            . '<rect x="2" y="2" width="20" height="20" rx="6" fill="#7200D9"/>'
            . '<path d="M7 16V8L13.5 14V8M17 8V16" stroke="#FFFFFF" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
            . '</svg>';
        $iconUri = 'data:image/svg+xml;base64,' . base64_encode($iconSvg);

        add_menu_page(
            __('NemiPay', 'nemipay-wordpress'),
            __('NemiPay', 'nemipay-wordpress'),
            'manage_woocommerce',
            self::MENU_SLUG,
            [$this, 'render_page'],
            $iconUri,
            56
        );

        $submenus = [
            [self::MENU_SLUG, __('Resumen', 'nemipay-wordpress')],
            ['nemipay-transactions', __('Transacciones', 'nemipay-wordpress')],
            ['nemipay-settings', __('Configuración', 'nemipay-wordpress')],
            ['nemipay-tools', __('Herramientas', 'nemipay-wordpress')],
            ['nemipay-wizard', __('Asistente', 'nemipay-wordpress')],
        ];

        foreach ($submenus as [$slug, $title]) {
            add_submenu_page(
                self::MENU_SLUG,
                sprintf('NemiPay — %s', $title),
                $title,
                'manage_woocommerce',
                $slug,
                [$this, 'render_page']
            );
        }
    }

    public function enqueue_assets(string $hookSuffix): void
    {
        if (strpos($hookSuffix, 'nemipay') === false) {
            return;
        }

        $cssPath = NEMIPAY_WC_DIR . 'assets/css/admin-app.css';
        $jsPath = NEMIPAY_WC_DIR . 'assets/js/admin-app.js';
        $cssVersion = file_exists($cssPath) ? NEMIPAY_WC_VERSION . '.' . (string) filemtime($cssPath) : NEMIPAY_WC_VERSION;
        $jsVersion = file_exists($jsPath) ? NEMIPAY_WC_VERSION . '.' . (string) filemtime($jsPath) : NEMIPAY_WC_VERSION;

        wp_enqueue_style(
            'nemipay-admin-app',
            NEMIPAY_WC_URL . 'assets/css/admin-app.css',
            [],
            $cssVersion
        );

        wp_enqueue_script(
            'nemipay-admin-app',
            NEMIPAY_WC_URL . 'assets/js/admin-app.js',
            [],
            $jsVersion,
            true
        );

        // phpcs:ignore WordPress.Security.NonceVerification.Recommended
        $pageSlug = isset($_GET['page']) ? sanitize_key((string) wp_unslash($_GET['page'])) : 'nemipay';
        $initialTab = self::PAGE_TO_TAB[$pageSlug] ?? 'overview';

        $wpEnvType = function_exists('wp_get_environment_type') ? (string) wp_get_environment_type() : '';
        $isDevEnv = ($wpEnvType !== '' && in_array($wpEnvType, ['local', 'development'], true))
            || (defined('WP_DEBUG') && WP_DEBUG);

        wp_localize_script(
            'nemipay-admin-app',
            'nemipayAdminConfig',
            [
                'restBase' => esc_url_raw(rtrim(rest_url('nemipay/v1/admin'), '/')),
                'nonce' => wp_create_nonce('wp_rest'),
                'initialTab' => $initialTab,
                'logoUrl' => NEMIPAY_WC_URL . 'assets/images/nemipay-logo.svg',
                'codiBadgeUrl' => NEMIPAY_WC_URL . 'assets/images/codi-badge.svg',
                'wcSettingsUrl' => admin_url('admin.php?page=wc-settings&tab=checkout&section=nemipay_codi'),
                'adminBaseUrl' => admin_url('admin.php'),
                'pluginVersion' => NEMIPAY_WC_VERSION,
                'testClabe' => $isDevEnv ? '012180015826225713' : '',
                'testLegalName' => $isDevEnv ? 'Ramón Orraca Lascurain' : '',
                'initialBootstrap' => \NemiPay\WooCommerce\Rest\AdminRestController::build_local_bootstrap($this->options),
                'initialAnalytics' => \NemiPay\WooCommerce\Rest\AdminRestController::get_cached_analytics_snapshot($this->options, 14),
            ]
        );
    }

    public function render_page(): void
    {
        if (!current_user_can('manage_woocommerce')) {
            wp_die(esc_html__('No tienes permisos para acceder a NemiPay.', 'nemipay-wordpress'));
        }

        include NEMIPAY_WC_DIR . 'admin/views/app-shell.php';
    }

    public function options(): OptionsRepository
    {
        return $this->options;
    }

    public function aws_client(): AwsApiClient
    {
        return $this->awsClient;
    }
}
