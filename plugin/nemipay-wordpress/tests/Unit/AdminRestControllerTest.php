<?php

declare(strict_types=1);

use NemiPay\WooCommerce\Admin\AdminMenu;
use NemiPay\WooCommerce\Api\AwsApiClient;
use NemiPay\WooCommerce\Api\HmacSigner;
use NemiPay\WooCommerce\Config\OptionsRepository;
use NemiPay\WooCommerce\Crypto\SecretVault;
use NemiPay\WooCommerce\Rest\AdminRestController;
use NemiPay\WooCommerce\Support\Logger;
use PHPUnit\Framework\TestCase;

final class AdminRestControllerTest extends TestCase
{
    public function test_autoloader_loads_admin_menu_class(): void
    {
        $this->assertTrue(class_exists(AdminMenu::class));
    }

    public function test_check_admin_permission_enforces_manage_woocommerce_capability(): void
    {
        $vault = new SecretVault('unit-test-key');
        $options = new OptionsRepository($vault);
        $logger = new Logger();
        $client = new AwsApiClient($options, new HmacSigner(), $logger);
        $controller = new AdminRestController($options, $client, $logger);
        $request = new WP_REST_Request();

        $GLOBALS['nemipay_test_cap'] = false;
        $denied = $controller->check_admin_permission($request);
        $this->assertInstanceOf(WP_Error::class, $denied);
        $this->assertSame(403, $denied->data['status'] ?? null);

        $GLOBALS['nemipay_test_cap'] = true;
        $allowed = $controller->check_admin_permission($request);
        $this->assertTrue($allowed);
    }

    public function test_validate_api_base_url_enforces_https_and_blocks_metadata(): void
    {
        $this->assertSame(
            'https://api.nemipay.example.com',
            OptionsRepository::validate_api_base_url('https://api.nemipay.example.com/')
        );
        $this->assertSame(
            'http://localhost:8001',
            OptionsRepository::validate_api_base_url('http://localhost:8001/')
        );

        $this->expectException(\InvalidArgumentException::class);
        OptionsRepository::validate_api_base_url('http://169.254.169.254/latest/meta-data');
    }
}
