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

        // Shop Manager (manage_woocommerce without manage_options) must be blocked on sensitive routes
        $GLOBALS['nemipay_test_caps'] = ['manage_woocommerce' => true, 'manage_options' => false];
        $this->assertTrue($controller->check_admin_permission($request));
        $sensitiveDenied = $controller->check_sensitive_admin_permission($request);
        $this->assertInstanceOf(WP_Error::class, $sensitiveDenied);
        $this->assertSame(403, $sensitiveDenied->data['status'] ?? null);

        $GLOBALS['nemipay_test_caps'] = ['manage_woocommerce' => true, 'manage_options' => true];
        $this->assertTrue($controller->check_sensitive_admin_permission($request));
        unset($GLOBALS['nemipay_test_caps']);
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

        foreach (['http://169.254.169.254/latest/meta-data', 'https://10.0.0.5', 'https://192.168.1.10'] as $badUrl) {
            try {
                OptionsRepository::validate_api_base_url($badUrl);
                $this->fail('Expected InvalidArgumentException for ' . $badUrl);
            } catch (\InvalidArgumentException $e) {
                $this->assertNotEmpty($e->getMessage());
            }
        }
    }

    public function test_build_local_bootstrap_returns_zero_http_hydration_payload(): void
    {
        $vault = new SecretVault('unit-test-key');
        $options = new OptionsRepository($vault);
        $options->update_settings([
            'tenant_id' => '01TESTTENANT123',
            'api_base_url' => 'https://api.nemipay.test',
        ]);
        $options->save_secrets([
            'client_secret' => 'npcs_test_secret',
            'callback_secret' => 'npcb_test_secret',
        ]);

        $bootstrap = AdminRestController::build_local_bootstrap($options);
        $this->assertTrue($bootstrap['connected']);
        $this->assertSame('01TESTTENANT123', $bootstrap['settings']['tenantId']);
        $this->assertIsArray($bootstrap['woocommerce']);
        $this->assertIsArray($bootstrap['wizard']);
        $this->assertCount(6, $bootstrap['wizard']);
    }
}
