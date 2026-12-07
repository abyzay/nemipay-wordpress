<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce;

use NemiPay\WooCommerce\Api\AwsApiClient;
use NemiPay\WooCommerce\Api\HmacSigner;
use NemiPay\WooCommerce\Config\OptionsRepository;
use NemiPay\WooCommerce\Crypto\SecretVault;
use NemiPay\WooCommerce\Rest\OrderStatusController;
use NemiPay\WooCommerce\Rest\WebhookCallbackController;
use NemiPay\WooCommerce\Services\OrderPaymentService;
use NemiPay\WooCommerce\Support\Logger;

defined('ABSPATH') || exit;

final class Plugin
{
    private static ?self $instance = null;

    private bool $booted = false;
    private bool $blocksRegistered = false;
    private ?Logger $logger = null;
    private ?SecretVault $vault = null;
    private ?OptionsRepository $options = null;
    private ?HmacSigner $signer = null;
    private ?AwsApiClient $awsClient = null;
    private ?OrderPaymentService $paymentService = null;

    private function __construct()
    {
    }

    public static function instance(): self
    {
        if (self::$instance === null) {
            self::$instance = new self();
        }
        return self::$instance;
    }

    public function boot(): void
    {
        if ($this->booted) {
            return;
        }
        $this->booted = true;

        add_action('init', [$this, 'load_textdomain']);
        add_filter('woocommerce_payment_gateways', [$this, 'register_gateway']);
        if (did_action('woocommerce_blocks_loaded')) {
            $this->register_blocks_support();
        } else {
            add_action('woocommerce_blocks_loaded', [$this, 'register_blocks_support']);
        }
        add_action('rest_api_init', [$this, 'register_rest_routes']);
        add_filter('plugin_action_links_' . NEMIPAY_WC_BASENAME, [$this, 'add_plugin_action_links']);
        add_action('nemipay_cleanup_expired_nonces', [HmacSigner::class, 'cleanup_expired_nonces']);
        if (
            function_exists('wp_next_scheduled')
            && function_exists('wp_schedule_event')
            && !wp_next_scheduled('nemipay_cleanup_expired_nonces')
        ) {
            wp_schedule_event(time() + 3600, 'daily', 'nemipay_cleanup_expired_nonces');
        }

        if (is_admin() && class_exists(\NemiPay\WooCommerce\Admin\AdminMenu::class)) {
            $adminMenu = new \NemiPay\WooCommerce\Admin\AdminMenu($this->options(), $this->aws_client());
            $adminMenu->register();
        }
    }

    public function load_textdomain(): void
    {
        load_plugin_textdomain(
            'nemipay-wordpress',
            false,
            dirname(NEMIPAY_WC_BASENAME) . '/languages'
        );
    }

    /**
     * @param array<int, string> $gateways
     * @return array<int, string>
     */
    public function register_gateway(array $gateways): array
    {
        require_once NEMIPAY_WC_DIR . 'gateways/class-wc-gateway-nemipay.php';
        $gateways[] = \WC_Gateway_NemiPay::class;
        return $gateways;
    }

    public function register_blocks_support(): void
    {
        if ($this->blocksRegistered) {
            return;
        }

        if (!class_exists(\Automattic\WooCommerce\Blocks\Payments\Integrations\AbstractPaymentMethodType::class)) {
            return;
        }

        $this->blocksRegistered = true;

        require_once NEMIPAY_WC_DIR . 'gateways/class-wc-gateway-nemipay-blocks.php';
        add_action(
            'woocommerce_blocks_payment_method_type_registration',
            static function (\Automattic\WooCommerce\Blocks\Payments\PaymentMethodRegistry $registry): void {
                $registry->register(new \WC_Gateway_NemiPay_Blocks());
            }
        );
    }

    public function register_rest_routes(): void
    {
        (new WebhookCallbackController($this->options(), $this->signer(), $this->payment_service(), $this->logger()))
            ->register_routes();
        (new OrderStatusController($this->payment_service(), $this->logger()))
            ->register_routes();

        if (class_exists(\NemiPay\WooCommerce\Rest\AdminRestController::class)) {
            (new \NemiPay\WooCommerce\Rest\AdminRestController(
                $this->options(),
                $this->aws_client(),
                $this->logger()
            ))->register_routes();
        }
    }

    /**
     * @param array<int, string> $links
     * @return array<int, string>
     */
    public function add_plugin_action_links(array $links): array
    {
        $wizard_url = admin_url('admin.php?page=nemipay-wizard');
        $settings_url = admin_url('admin.php?page=wc-settings&tab=checkout&section=nemipay_codi');

        $custom = [
            '<a href="' . esc_url($wizard_url) . '">' . esc_html__('Asistente', 'nemipay-wordpress') . '</a>',
            '<a href="' . esc_url($settings_url) . '">' . esc_html__('WooCommerce', 'nemipay-wordpress') . '</a>',
        ];
        return array_merge($custom, $links);
    }

    public function logger(): Logger
    {
        if ($this->logger === null) {
            $this->logger = new Logger();
        }
        return $this->logger;
    }

    public function options(): OptionsRepository
    {
        if ($this->options === null) {
            if ($this->vault === null) {
                $this->vault = new SecretVault();
            }
            $this->options = new OptionsRepository($this->vault);
        }
        return $this->options;
    }

    public function signer(): HmacSigner
    {
        if ($this->signer === null) {
            $this->signer = new HmacSigner();
        }
        return $this->signer;
    }

    public function aws_client(): AwsApiClient
    {
        if ($this->awsClient === null) {
            $this->awsClient = new AwsApiClient($this->options(), $this->signer(), $this->logger());
        }
        return $this->awsClient;
    }

    public function payment_service(): OrderPaymentService
    {
        if ($this->paymentService === null) {
            $this->paymentService = new OrderPaymentService($this->aws_client(), $this->options(), $this->logger());
        }
        return $this->paymentService;
    }
}
