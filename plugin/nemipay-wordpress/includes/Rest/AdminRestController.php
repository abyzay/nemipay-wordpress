<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Rest;

use NemiPay\WooCommerce\Api\AwsApiClient;
use NemiPay\WooCommerce\Config\OptionsRepository;
use NemiPay\WooCommerce\Crypto\SecretVault;
use NemiPay\WooCommerce\Plugin;
use NemiPay\WooCommerce\Support\Logger;

defined('ABSPATH') || exit;

final class AdminRestController
{
    public const ROUTE_NAMESPACE = 'nemipay/v1';

    private OptionsRepository $options;
    private AwsApiClient $awsClient;
    private Logger $logger;

    public function __construct(OptionsRepository $options, AwsApiClient $awsClient, Logger $logger)
    {
        $this->options = $options;
        $this->awsClient = $awsClient;
        $this->logger = $logger;
    }

    public function register_routes(): void
    {
        $routes = [
            ['/admin/bootstrap', \WP_REST_Server::READABLE, 'get_bootstrap', 'check_admin_permission'],
            ['/admin/connect', \WP_REST_Server::CREATABLE, 'connect_tenant', 'check_sensitive_admin_permission'],
            ['/admin/pey-config', \WP_REST_Server::EDITABLE, 'update_pey_config', 'check_sensitive_admin_permission'],
            ['/admin/bank-account', \WP_REST_Server::CREATABLE, 'register_bank_account', 'check_sensitive_admin_permission'],
            ['/admin/bank-account', \WP_REST_Server::READABLE, 'get_bank_account', 'check_admin_permission'],
            ['/admin/test-connection', \WP_REST_Server::CREATABLE, 'test_connection', 'check_admin_permission'],
            ['/admin/gateway', \WP_REST_Server::CREATABLE, 'update_gateway_settings', 'check_sensitive_admin_permission'],
            ['/admin/credentials/rotate', \WP_REST_Server::CREATABLE, 'rotate_credentials', 'check_sensitive_admin_permission'],
            ['/admin/analytics', \WP_REST_Server::READABLE, 'get_analytics', 'check_admin_permission'],
            ['/admin/charges', \WP_REST_Server::READABLE, 'list_charges', 'check_admin_permission'],
            ['/admin/charges/(?P<charge_id>[A-Za-z0-9_-]+)', \WP_REST_Server::READABLE, 'get_charge', 'check_admin_permission'],
            ['/admin/charges/(?P<charge_id>[A-Za-z0-9_-]+)/cancel', \WP_REST_Server::CREATABLE, 'cancel_charge', 'check_admin_permission'],
            ['/admin/diagnostics', \WP_REST_Server::READABLE, 'get_diagnostics', 'check_admin_permission'],
            ['/admin/logs/clear', \WP_REST_Server::CREATABLE, 'clear_logs', 'check_sensitive_admin_permission'],
        ];

        foreach ($routes as [$route, $methods, $callback, $permCallback]) {
            register_rest_route(
                self::ROUTE_NAMESPACE,
                $route,
                [
                    'methods' => $methods,
                    'callback' => [$this, $callback],
                    'permission_callback' => [$this, $permCallback],
                ]
            );
        }
    }

    public function check_admin_permission(\WP_REST_Request $request): bool|\WP_Error
    {
        if (!function_exists('current_user_can') || !current_user_can('manage_woocommerce')) {
            return new \WP_Error(
                'nemipay_forbidden',
                __('No tienes permisos para administrar NemiPay.', 'nemipay-wordpress'),
                ['status' => 403]
            );
        }

        return true;
    }

    public function check_sensitive_admin_permission(\WP_REST_Request $request): bool|\WP_Error
    {
        if (!function_exists('current_user_can') || !current_user_can('manage_options')) {
            return new \WP_Error(
                'nemipay_forbidden',
                __('Solo un administrador del sitio puede modificar credenciales o configuración crítica de NemiPay.', 'nemipay-wordpress'),
                ['status' => 403]
            );
        }

        return true;
    }

    public function get_bootstrap(\WP_REST_Request $request): \WP_REST_Response
    {
        $connected = $this->options->is_connected();
        $refresh = (string) $request->get_param('refresh') === '1';
        $status = null;
        $statusError = null;

        if ($connected) {
            try {
                $status = $this->get_cached_tenant_status($refresh, $refresh);
            } catch (\Throwable $e) {
                $this->logger->warning('Bootstrap tenant status refresh failed', ['error' => $e->getMessage()]);
                $statusError = __('No se pudo actualizar el estado desde AWS en este momento.', 'nemipay-wordpress');
            }
        }

        $settings = $this->sanitize_settings_for_client($this->options->get_settings());
        $wcContext = $this->get_woocommerce_context();

        return new \WP_REST_Response(
            [
                'connected' => $connected,
                'settings' => $settings,
                'woocommerce' => $wcContext,
                'status' => $status,
                'statusError' => $statusError,
                'wizard' => $this->build_wizard_steps($connected, $settings, $status, $wcContext),
            ],
            200
        );
    }

    public function connect_tenant(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $body = $this->get_json_params($request);
            if ($this->options->is_connected() && empty($body['forceReconnect'])) {
                return new \WP_REST_Response(
                    ['error' => ['message' => __('La tienda ya está conectada. Usa forceReconnect para reemplazar la conexión.', 'nemipay-wordpress')]],
                    409
                );
            }

            $apiBaseUrl = isset($body['apiBaseUrl']) ? trim((string) $body['apiBaseUrl']) : '';
            if ($apiBaseUrl !== '') {
                $validatedUrl = OptionsRepository::validate_api_base_url($apiBaseUrl);
                $this->options->update_settings(['api_base_url' => $validatedUrl]);
            }

            $storeName = sanitize_text_field((string) ($body['storeName'] ?? get_bloginfo('name')));
            if ($storeName === '') {
                $storeName = 'Tienda WooCommerce';
            }

            $payload = [
                'siteUrl' => function_exists('home_url') ? home_url('/') : 'https://localhost',
                'storeName' => $storeName,
                'wpVersion' => (string) ($GLOBALS['wp_version'] ?? ''),
                'wcVersion' => defined('WC_VERSION') ? (string) WC_VERSION : '',
                'pluginVersion' => defined('NEMIPAY_WC_VERSION') ? (string) NEMIPAY_WC_VERSION : '1.1.0',
            ];

            $res = $this->awsClient->register_tenant($payload);
            $tenantId = (string) ($res['tenantId'] ?? '');
            $clientSecret = (string) ($res['clientSecret'] ?? '');
            $callbackSecret = (string) ($res['callbackSecret'] ?? '');
            $webhookUrl = (string) ($res['webhookUrl'] ?? '');

            if ($tenantId === '' || $clientSecret === '' || $callbackSecret === '') {
                throw new \RuntimeException('La respuesta de registro de AWS no incluyó credenciales completas.');
            }

            $this->options->save_secrets([
                'client_secret' => $clientSecret,
                'callback_secret' => $callbackSecret,
            ]);

            $settings = $this->options->get_settings();
            $this->options->update_settings([
                'tenant_id' => $tenantId,
                'webhook_url' => $webhookUrl,
                'onboarding_step' => max(2, (int) ($settings['onboarding_step'] ?? 1)),
            ]);
            $this->invalidate_tenant_status_cache();
            $this->invalidate_analytics_cache();

            $this->logger->info('Tenant registered in NemiPay AWS backend', [
                'tenant_id' => $tenantId,
            ]);

            return new \WP_REST_Response(
                [
                    'connected' => true,
                    'tenantId' => $tenantId,
                    'webhookUrl' => $webhookUrl,
                    'createdAt' => (string) ($res['createdAt'] ?? ''),
                ],
                201
            );
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function update_pey_config(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $body = $this->get_json_params($request);
            $localUpdates = [];

            if (isset($body['apiBaseUrl']) && trim((string) $body['apiBaseUrl']) !== '') {
                $localUpdates['api_base_url'] = OptionsRepository::validate_api_base_url((string) $body['apiBaseUrl']);
            }
            if (isset($body['bankAccountMode'])) {
                $mode = strtoupper(sanitize_text_field((string) $body['bankAccountMode']));
                if (in_array($mode, ['API_KEY_DEFAULT', 'REGISTERED_BANK_ACCOUNT'], true)) {
                    $localUpdates['bank_account_mode'] = $mode;
                }
            }
            if (isset($body['checkoutTtlSeconds'])) {
                $localUpdates['checkout_ttl_seconds'] = max(360, min(86400, (int) $body['checkoutTtlSeconds']));
            }
            if (array_key_exists('debugLogging', $body)) {
                $localUpdates['debug_logging'] = (bool) $body['debugLogging'];
            }
            if (array_key_exists('removeDataOnUninstall', $body)) {
                $localUpdates['remove_data_on_uninstall'] = (bool) $body['removeDataOnUninstall'];
            }

            if ($localUpdates !== []) {
                $this->options->update_settings($localUpdates);
            }

            $status = null;
            if ($this->options->is_connected()) {
                $awsPayload = [];
                if (isset($body['peyApiKey']) && trim((string) $body['peyApiKey']) !== '') {
                    $awsPayload['peyApiKey'] = trim((string) $body['peyApiKey']);
                }
                if (isset($body['peyWebhookSecret']) && trim((string) $body['peyWebhookSecret']) !== '') {
                    $awsPayload['peyWebhookSecret'] = trim((string) $body['peyWebhookSecret']);
                }
                if (isset($localUpdates['bank_account_mode'])) {
                    $awsPayload['bankAccountMode'] = $localUpdates['bank_account_mode'];
                }
                if (isset($localUpdates['checkout_ttl_seconds'])) {
                    $awsPayload['checkoutTtlSeconds'] = $localUpdates['checkout_ttl_seconds'];
                }
                if (isset($body['storeName']) && trim((string) $body['storeName']) !== '') {
                    $awsPayload['storeName'] = sanitize_text_field((string) $body['storeName']);
                }
                if (isset($body['siteUrl']) && trim((string) $body['siteUrl']) !== '') {
                    $awsPayload['siteUrl'] = esc_url_raw(trim((string) $body['siteUrl']));
                }

                if ($awsPayload !== []) {
                    $status = $this->awsClient->update_pey_config($awsPayload);
                    $this->cache_tenant_status($status);
                } else {
                    $status = $this->get_cached_tenant_status(true, false);
                }

                $currentStep = (int) ($this->options->get_settings()['onboarding_step'] ?? 1);
                $nextStep = $currentStep;
                if (!empty($status['peyApiKeyConfigured'])) {
                    $nextStep = max($nextStep, 3);
                }
                if (!empty($status['peyWebhookSecretConfigured'])) {
                    $nextStep = max($nextStep, 4);
                }
                if ($nextStep !== $currentStep) {
                    $this->options->update_settings(['onboarding_step' => $nextStep]);
                }
            }

            return new \WP_REST_Response(
                [
                    'status' => $status,
                    'settings' => $this->sanitize_settings_for_client($this->options->get_settings()),
                ],
                200
            );
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function register_bank_account(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $body = $this->get_json_params($request);
            $clabe = preg_replace('/\D+/', '', (string) ($body['clabe'] ?? '')) ?? '';
            $legalName = sanitize_text_field((string) ($body['legalName'] ?? ''));
            $entityType = strtoupper(sanitize_text_field((string) ($body['entityType'] ?? 'PERSON')));
            $taxId = strtoupper(sanitize_text_field((string) ($body['taxId'] ?? '')));
            $alias = sanitize_text_field((string) ($body['alias'] ?? ''));
            $bankName = sanitize_text_field((string) ($body['bankName'] ?? ''));

            if (!preg_match('/^[0-9]{18}$/', $clabe)) {
                return new \WP_REST_Response(
                    ['error' => ['message' => __('La CLABE interbancaria debe tener exactamente 18 dígitos numéricos.', 'nemipay-wordpress')]],
                    400
                );
            }
            if (strlen($legalName) < 3) {
                return new \WP_REST_Response(
                    ['error' => ['message' => __('El nombre o razón social del titular es obligatorio.', 'nemipay-wordpress')]],
                    400
                );
            }
            if (!in_array($entityType, ['PERSON', 'BUSINESS'], true)) {
                return new \WP_REST_Response(
                    ['error' => ['message' => __('Tipo de persona inválido (PERSON o BUSINESS).', 'nemipay-wordpress')]],
                    400
                );
            }

            $payload = [
                'clabe' => $clabe,
                'legalName' => $legalName,
                'entityType' => $entityType,
            ];
            if ($taxId !== '') {
                $payload['taxId'] = $taxId;
            }
            if ($alias !== '') {
                $payload['alias'] = $alias;
            }
            if ($bankName !== '') {
                $payload['bankName'] = $bankName;
            }

            $res = $this->awsClient->register_bank_account($payload);
            $this->options->update_settings(['bank_account_mode' => 'REGISTERED_BANK_ACCOUNT']);
            $this->invalidate_tenant_status_cache();
            $this->invalidate_analytics_cache();

            return new \WP_REST_Response($res, 201);
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function get_bank_account(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $sync = (string) $request->get_param('sync') === '1';
            $res = $this->awsClient->get_current_bank_account($sync);
            if ($sync) {
                $this->invalidate_tenant_status_cache();
            $this->invalidate_analytics_cache();
            }
            return new \WP_REST_Response($res, 200);
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function test_connection(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $status = $this->get_cached_tenant_status(true, true);
            $updates = [];
            if (!empty($status['lastWebhookAt'])) {
                $updates['webhook_verified_at'] = (string) $status['lastWebhookAt'];
            }
            if (!empty($status['peyConnectivityOk'])) {
                $currentStep = (int) ($this->options->get_settings()['onboarding_step'] ?? 1);
                $updates['onboarding_step'] = max($currentStep, 5);
            }
            if ($updates !== []) {
                $this->options->update_settings($updates);
            }

            return new \WP_REST_Response(['status' => $status], 200);
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function update_gateway_settings(\WP_REST_Request $request): \WP_REST_Response
    {
        $body = $this->get_json_params($request);
        $optionKey = 'woocommerce_nemipay_codi_settings';
        $current = get_option($optionKey, []);
        if (!is_array($current)) {
            $current = [];
        }

        if (array_key_exists('enabled', $body)) {
            $enabled = (bool) $body['enabled'];
            $current['enabled'] = $enabled ? 'yes' : 'no';
        }
        if (isset($body['title'])) {
            $current['title'] = sanitize_text_field((string) $body['title']);
        }
        if (isset($body['description'])) {
            $current['description'] = sanitize_textarea_field((string) $body['description']);
        }

        update_option($optionKey, $current, false);

        if (($current['enabled'] ?? 'no') === 'yes') {
            $step = (int) ($this->options->get_settings()['onboarding_step'] ?? 1);
            $this->options->update_settings(['onboarding_step' => max($step, 6)]);
        }

        return new \WP_REST_Response(
            [
                'gatewayEnabled' => ($current['enabled'] ?? 'no') === 'yes',
                'gatewayTitle' => (string) ($current['title'] ?? __('Pago con CoDi (QR)', 'nemipay-wordpress')),
                'gatewayDescription' => (string) ($current['description'] ?? ''),
            ],
            200
        );
    }

    public function rotate_credentials(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $body = $this->get_json_params($request);
            $rotateClient = !empty($body['rotateClientSecret']);
            $rotateCallback = !empty($body['rotateCallbackSecret']);
            $rotateWebhook = !empty($body['rotateWebhookToken']);
            $graceHours = max(1, min(168, (int) ($body['gracePeriodHours'] ?? 24)));

            if (!$rotateClient && !$rotateCallback && !$rotateWebhook) {
                return new \WP_REST_Response(
                    ['error' => ['message' => __('Selecciona al menos una credencial para rotar.', 'nemipay-wordpress')]],
                    400
                );
            }

            $res = $this->awsClient->rotate_credentials([
                'rotateClientSecret' => $rotateClient,
                'rotateCallbackSecret' => $rotateCallback,
                'rotateWebhookToken' => $rotateWebhook,
                'gracePeriodHours' => $graceHours,
            ]);

            if (!empty($res['clientSecret'])) {
                $this->options->save_secrets(['client_secret' => (string) $res['clientSecret']]);
            }
            if (!empty($res['callbackSecret'])) {
                $graceExp = isset($res['previousSecretExpiresAt'])
                    ? (int) $res['previousSecretExpiresAt']
                    : (time() + $graceHours * 3600);
                $this->options->rotate_local_callback_secret((string) $res['callbackSecret'], $graceExp);
            }
            if (!empty($res['webhookUrl'])) {
                $this->options->update_settings(['webhook_url' => (string) $res['webhookUrl']]);
            }
            $this->invalidate_tenant_status_cache();
            $this->invalidate_analytics_cache();

            return new \WP_REST_Response(
                [
                    'rotatedAt' => (string) ($res['rotatedAt'] ?? gmdate('c')),
                    'webhookUrl' => (string) ($res['webhookUrl'] ?? $this->options->get_settings()['webhook_url']),
                    'rotatedClientSecret' => !empty($res['clientSecret']),
                    'rotatedCallbackSecret' => !empty($res['callbackSecret']),
                    'rotatedWebhookToken' => !empty($res['webhookUrl']),
                    'previousSecretExpiresAt' => $res['previousSecretExpiresAt'] ?? null,
                ],
                200
            );
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function get_analytics(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $days = max(1, min(30, (int) ($request->get_param('days') ?: 14)));
            $refresh = (string) $request->get_param('refresh') === '1';
            if (!$refresh) {
                $cached = self::get_cached_analytics_snapshot($this->options, $days);
                if ($cached !== null) {
                    return new \WP_REST_Response($cached, 200);
                }
            }
            $summary = $this->awsClient->get_analytics_summary($days);
            if (!empty($summary['recentCharges']) && is_array($summary['recentCharges'])) {
                $summary['recentCharges'] = $this->enrich_charge_items($summary['recentCharges']);
            }
            if (function_exists('set_transient')) {
                set_transient(self::get_analytics_cache_key($this->options, $days), $summary, 45);
            }
            return new \WP_REST_Response($summary, 200);
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function list_charges(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $filters = [
                'status' => sanitize_text_field((string) $request->get_param('status')),
                'from' => sanitize_text_field((string) $request->get_param('from')),
                'to' => sanitize_text_field((string) $request->get_param('to')),
                'q' => sanitize_text_field((string) $request->get_param('q')),
                'limit' => max(1, min(100, (int) ($request->get_param('limit') ?: 25))),
                'cursor' => sanitize_text_field((string) $request->get_param('cursor')),
            ];
            $res = $this->awsClient->list_charges($filters);
            if (!empty($res['items']) && is_array($res['items'])) {
                $res['items'] = $this->enrich_charge_items($res['items']);
            }
            return new \WP_REST_Response($res, 200);
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function get_charge(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $chargeId = sanitize_text_field((string) $request->get_param('charge_id'));
            $sync = (string) $request->get_param('sync') === '1';
            $charge = $this->awsClient->get_charge($chargeId, $sync);

            if ($sync && (($charge['status'] ?? '') === 'CONFIRMED') && function_exists('wc_get_order')) {
                $orderId = absint((string) ($charge['wcOrderId'] ?? '0'));
                $order = $orderId > 0 ? wc_get_order($orderId) : false;
                if ($order instanceof \WC_Order && !$order->is_paid()) {
                    Plugin::instance()->payment_service()->apply_verified_payment_confirmation($order, $charge, 'ADMIN_SYNC');
                    $this->invalidate_analytics_cache();
                }
            }

            return new \WP_REST_Response($this->enrich_charge_item($charge), 200);
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function cancel_charge(\WP_REST_Request $request): \WP_REST_Response
    {
        try {
            $chargeId = sanitize_text_field((string) $request->get_param('charge_id'));
            $charge = $this->awsClient->cancel_charge($chargeId);
            $this->invalidate_analytics_cache();
            return new \WP_REST_Response($this->enrich_charge_item($charge), 200);
        } catch (\Throwable $e) {
            return $this->error_response($e);
        }
    }

    public function get_diagnostics(\WP_REST_Request $request): \WP_REST_Response
    {
        $connected = $this->options->is_connected();
        $wc = $this->get_woocommerce_context();
        $status = null;
        $auditLogs = [];

        if ($connected) {
            $refresh = (string) $request->get_param('refresh') === '1';
            try {
                $status = $this->get_cached_tenant_status($refresh, $refresh);
            } catch (\Throwable $e) {
                $this->logger->warning('Diagnostics tenant status lookup failed', ['error' => $e->getMessage()]);
            }
            try {
                $audit = $this->awsClient->get_audit_logs(50);
                $auditLogs = is_array($audit['items'] ?? null) ? $audit['items'] : [];
            } catch (\Throwable $e) {
                $this->logger->warning('Diagnostics audit logs lookup failed', ['error' => $e->getMessage()]);
            }
        }

        $cryptoOk = function_exists('sodium_crypto_secretbox') || function_exists('openssl_encrypt');
        $weakKey = SecretVault::is_using_weak_key();
        $checks = [
            [
                'id' => 'php',
                'label' => __('Versión PHP', 'nemipay-wordpress'),
                'ok' => version_compare(PHP_VERSION, '8.1.0', '>='),
                'value' => PHP_VERSION,
                'detail' => __('Requiere PHP 8.1+', 'nemipay-wordpress'),
            ],
            [
                'id' => 'woocommerce',
                'label' => __('WooCommerce & HPOS', 'nemipay-wordpress'),
                'ok' => $wc['wcVersion'] !== '',
                'value' => $wc['wcVersion'] !== ''
                    ? ('WC ' . $wc['wcVersion'] . ($wc['hposEnabled'] ? ' (HPOS activo)' : ' (CPT legacy)'))
                    : __('No detectado', 'nemipay-wordpress'),
                'detail' => __('Compatible con HPOS y Checkout Blocks', 'nemipay-wordpress'),
            ],
            [
                'id' => 'currency',
                'label' => __('Moneda de tienda', 'nemipay-wordpress'),
                'ok' => $wc['currency'] === 'MXN',
                'value' => $wc['currency'] !== '' ? $wc['currency'] : 'N/A',
                'detail' => __('CoDi opera exclusivamente en MXN', 'nemipay-wordpress'),
            ],
            [
                'id' => 'https',
                'label' => __('HTTPS / Callback público', 'nemipay-wordpress'),
                'ok' => $wc['isHttps'],
                'value' => $wc['isHttps'] ? __('HTTPS activo', 'nemipay-wordpress') : __('HTTP (solo dev local)', 'nemipay-wordpress'),
                'detail' => __('En producción AWS SQS requiere endpoint WordPress con HTTPS válido', 'nemipay-wordpress'),
            ],
            [
                'id' => 'crypto',
                'label' => __('Cifrado local de credenciales', 'nemipay-wordpress'),
                'ok' => $cryptoOk && !$weakKey,
                'value' => !$cryptoOk
                    ? __('No disponible', 'nemipay-wordpress')
                    : ($weakKey
                        ? __('Salts débiles o por defecto', 'nemipay-wordpress')
                        : (function_exists('sodium_crypto_secretbox') ? 'libsodium' : 'AES-256-GCM')),
                'detail' => $weakKey
                    ? __('Configura AUTH_KEY/SECURE_AUTH_KEY fuertes o NEMIPAY_ENCRYPTION_KEY en wp-config.php', 'nemipay-wordpress')
                    : __('Cifrado autenticado en base de datos WordPress', 'nemipay-wordpress'),
            ],
            [
                'id' => 'aws',
                'label' => __('Conexión multitenant AWS', 'nemipay-wordpress'),
                'ok' => $connected && $status !== null,
                'value' => $connected ? ($this->options->get_tenant_id()) : __('Sin conectar', 'nemipay-wordpress'),
                'detail' => $status !== null ? __('Firma HMAC WP <-> AWS verificada', 'nemipay-wordpress') : __('Registra la tienda desde el Asistente', 'nemipay-wordpress'),
            ],
            [
                'id' => 'pey',
                'label' => __('Conectividad API Pey', 'nemipay-wordpress'),
                'ok' => (bool) ($status['peyConnectivityOk'] ?? false),
                'value' => (string) ($status['peyConnectivityMessage'] ?? __('Pendiente', 'nemipay-wordpress')),
                'detail' => __('Validada sin exponer credenciales al navegador', 'nemipay-wordpress'),
            ],
            [
                'id' => 'webhook',
                'label' => __('Secreto Standard Webhooks (whsec)', 'nemipay-wordpress'),
                'ok' => (bool) ($status['peyWebhookSecretConfigured'] ?? false),
                'value' => !empty($status['peyWebhookSecretConfigured']) ? __('Configurado', 'nemipay-wordpress') : __('Pendiente', 'nemipay-wordpress'),
                'detail' => !empty($status['lastWebhookAt'])
                    ? sprintf(__('Último webhook: %s', 'nemipay-wordpress'), (string) $status['lastWebhookAt'])
                    : __('Aún no se registran eventos recibidos', 'nemipay-wordpress'),
            ],
        ];

        return new \WP_REST_Response(
            [
                'checks' => $checks,
                'localLogs' => $this->logger->get_recent_logs(50),
                'auditLogs' => $auditLogs,
                'status' => $status,
            ],
            200
        );
    }

    public function clear_logs(\WP_REST_Request $request): \WP_REST_Response
    {
        $this->logger->clear_recent_logs();
        return new \WP_REST_Response(['cleared' => true], 200);
    }

    /**
     * @return array<string, mixed>
     */
    private function get_json_params(\WP_REST_Request $request): array
    {
        $params = $request->get_json_params();
        if (is_array($params)) {
            return $params;
        }
        $body = $request->get_body_params();
        return is_array($body) ? $body : [];
    }

    /**
     * Build immediate bootstrap payload from local WordPress options & cached transients (0 HTTP calls).
     *
     * @return array<string, mixed>
     */
    public static function build_local_bootstrap(OptionsRepository $options): array
    {
        $connected = $options->is_connected();
        $settings = self::sanitize_settings_data($options->get_settings());
        $wcContext = self::build_woocommerce_context();
        $status = null;

        if ($connected && function_exists('get_transient')) {
            $cached = get_transient(self::get_status_cache_key_for($options));
            if (is_array($cached)) {
                $status = $cached;
            }
        }

        return [
            'connected' => $connected,
            'settings' => $settings,
            'woocommerce' => $wcContext,
            'status' => $status,
            'statusError' => null,
            'statusCached' => $status !== null,
            'wizard' => self::build_wizard_steps_data($connected, $settings, $status, $wcContext),
        ];
    }

    /**
     * @return array<string, mixed>|null
     */
    public static function get_cached_analytics_snapshot(OptionsRepository $options, int $days = 14): ?array
    {
        if (!$options->is_connected() || !function_exists('get_transient')) {
            return null;
        }
        $cached = get_transient(self::get_analytics_cache_key($options, $days));
        return is_array($cached) ? $cached : null;
    }

    /**
     * @param array<string, mixed> $settings
     * @return array<string, mixed>
     */
    private static function sanitize_settings_data(array $settings): array
    {
        return [
            'apiBaseUrl' => (string) ($settings['api_base_url'] ?? ''),
            'tenantId' => (string) ($settings['tenant_id'] ?? ''),
            'webhookUrl' => (string) ($settings['webhook_url'] ?? ''),
            'bankAccountMode' => (string) ($settings['bank_account_mode'] ?? 'API_KEY_DEFAULT'),
            'checkoutTtlSeconds' => (int) ($settings['checkout_ttl_seconds'] ?? 600),
            'debugLogging' => (bool) ($settings['debug_logging'] ?? false),
            'onboardingStep' => (int) ($settings['onboarding_step'] ?? 1),
            'webhookVerifiedAt' => (string) ($settings['webhook_verified_at'] ?? ''),
            'removeDataOnUninstall' => (bool) ($settings['remove_data_on_uninstall'] ?? false),
        ];
    }

    /**
     * @param array<string, mixed> $settings
     * @return array<string, mixed>
     */
    private function sanitize_settings_for_client(array $settings): array
    {
        return self::sanitize_settings_data($settings);
    }

    /**
     * @return array<string, mixed>
     */
    private static function build_woocommerce_context(): array
    {
        $gw = function_exists('get_option') ? get_option('woocommerce_nemipay_codi_settings', []) : [];
        if (!is_array($gw)) {
            $gw = [];
        }

        $hposEnabled = false;
        if (class_exists(\Automattic\WooCommerce\Utilities\OrderUtil::class)) {
            $hposEnabled = \Automattic\WooCommerce\Utilities\OrderUtil::custom_orders_table_usage_is_enabled();
        }

        $siteUrl = function_exists('home_url') ? home_url('/') : '';

        return [
            'currency' => function_exists('get_woocommerce_currency') ? strtoupper((string) get_woocommerce_currency()) : '',
            'gatewayEnabled' => ($gw['enabled'] ?? 'no') === 'yes',
            'gatewayTitle' => (string) ($gw['title'] ?? __('Pago con CoDi (QR)', 'nemipay-wordpress')),
            'gatewayDescription' => (string) ($gw['description'] ?? ''),
            'hposEnabled' => $hposEnabled,
            'wcVersion' => defined('WC_VERSION') ? (string) WC_VERSION : '',
            'wpVersion' => (string) ($GLOBALS['wp_version'] ?? ''),
            'pluginVersion' => defined('NEMIPAY_WC_VERSION') ? (string) NEMIPAY_WC_VERSION : '1.1.0',
            'siteUrl' => $siteUrl,
            'storeName' => function_exists('get_bloginfo') ? (string) get_bloginfo('name') : '',
            'isHttps' => function_exists('is_ssl') ? is_ssl() : str_starts_with($siteUrl, 'https://'),
            'wcSettingsUrl' => function_exists('admin_url') ? admin_url('admin.php?page=wc-settings&tab=checkout&section=nemipay_codi') : '',
        ];
    }

    /**
     * @return array<string, mixed>
     */
    private function get_woocommerce_context(): array
    {
        return self::build_woocommerce_context();
    }

    /**
     * @param array<string, mixed> $settings
     * @param array<string, mixed>|null $status
     * @param array<string, mixed> $wcContext
     * @return array<int, array<string, mixed>>
     */
    private static function build_wizard_steps_data(bool $connected, array $settings, ?array $status, array $wcContext): array
    {
        $step1Done = $wcContext['wcVersion'] !== '' && $wcContext['currency'] === 'MXN';
        $step2Done = $connected;
        $step3Done = !empty($status['peyApiKeyConfigured']);
        $step4Done = !empty($status['peyWebhookSecretConfigured']);
        $step5Done = !empty($status['peyConnectivityOk']) && !empty($status['readyForPayments']);
        $step6Done = $step5Done && !empty($wcContext['gatewayEnabled']);

        return [
            [
                'id' => 1,
                'title' => __('Bienvenida', 'nemipay-wordpress'),
                'completed' => $step1Done,
                'detail' => $step1Done
                    ? __('WooCommerce y moneda MXN listos', 'nemipay-wordpress')
                    : __('Verifica que WooCommerce esté en MXN', 'nemipay-wordpress'),
            ],
            [
                'id' => 2,
                'title' => __('Conectar tienda', 'nemipay-wordpress'),
                'completed' => $step2Done,
                'detail' => $step2Done
                    ? sprintf(__('Tenant: %s', 'nemipay-wordpress'), (string) ($settings['tenantId'] ?? ''))
                    : __('Registra un Tenant único en AWS', 'nemipay-wordpress'),
            ],
            [
                'id' => 3,
                'title' => __('Credenciales Pey', 'nemipay-wordpress'),
                'completed' => $step3Done,
                'detail' => $step3Done
                    ? __('API Key guardada en Secrets Manager', 'nemipay-wordpress')
                    : __('Ingresa tu API Key de portal.pey.mx', 'nemipay-wordpress'),
            ],
            [
                'id' => 4,
                'title' => __('Webhooks', 'nemipay-wordpress'),
                'completed' => $step4Done,
                'detail' => $step4Done
                    ? __('whsec_ configurado', 'nemipay-wordpress')
                    : __('Registra tu URL única en Pey y pega el whsec_', 'nemipay-wordpress'),
            ],
            [
                'id' => 5,
                'title' => __('Probar conexión', 'nemipay-wordpress'),
                'completed' => $step5Done,
                'detail' => $step5Done
                    ? __('Conexión y cuenta verificadas', 'nemipay-wordpress')
                    : __('Ejecuta la prueba real contra api.pey.mx', 'nemipay-wordpress'),
            ],
            [
                'id' => 6,
                'title' => __('Activar WooCommerce', 'nemipay-wordpress'),
                'completed' => $step6Done,
                'detail' => $step6Done
                    ? __('Pasarela CoDi visible en el checkout', 'nemipay-wordpress')
                    : __('Habilita NemiPay como método de pago', 'nemipay-wordpress'),
            ],
        ];
    }

    /**
     * @param array<string, mixed> $settings
     * @param array<string, mixed>|null $status
     * @param array<string, mixed> $wcContext
     * @return array<int, array<string, mixed>>
     */
    private function build_wizard_steps(bool $connected, array $settings, ?array $status, array $wcContext): array
    {
        return self::build_wizard_steps_data($connected, $settings, $status, $wcContext);
    }

    /**
     * @param array<int, array<string, mixed>> $items
     * @return array<int, array<string, mixed>>
     */
    private function enrich_charge_items(array $items): array
    {
        /** @var array<int, \WC_Order|false> $orderCache */
        $orderCache = [];
        $orderIds = [];
        foreach ($items as $item) {
            $oid = absint((string) ($item['wcOrderId'] ?? '0'));
            if ($oid > 0) {
                $orderIds[$oid] = $oid;
            }
        }

        if ($orderIds !== [] && function_exists('wc_get_orders')) {
            $orders = wc_get_orders([
                'include' => array_values($orderIds),
                'limit' => count($orderIds),
            ]);
            if (is_array($orders)) {
                foreach ($orders as $order) {
                    if ($order instanceof \WC_Order) {
                        $orderCache[$order->get_id()] = $order;
                    }
                }
            }
            foreach ($orderIds as $oid) {
                if (!array_key_exists($oid, $orderCache)) {
                    $orderCache[$oid] = false;
                }
            }
        }

        return array_map(
            function (array $item) use (&$orderCache): array {
                return $this->enrich_charge_item($item, $orderCache);
            },
            $items
        );
    }

    /**
     * @param array<string, mixed> $item
     * @param array<int, \WC_Order|false> $orderCache
     * @return array<string, mixed>
     */
    private function enrich_charge_item(array $item, array &$orderCache = []): array
    {
        $orderId = absint((string) ($item['wcOrderId'] ?? '0'));
        $orderEditUrl = '';
        $customerName = '';

        if ($orderId > 0 && function_exists('wc_get_order')) {
            if (!array_key_exists($orderId, $orderCache)) {
                $orderCache[$orderId] = wc_get_order($orderId);
            }
            $order = $orderCache[$orderId];
            if ($order instanceof \WC_Order) {
                $customerName = trim($order->get_formatted_billing_full_name());
                if ($customerName === '') {
                    $customerName = (string) $order->get_billing_email();
                }
                if (method_exists($order, 'get_edit_order_url')) {
                    $orderEditUrl = (string) $order->get_edit_order_url();
                }
            }
        }

        $item['customerName'] = $customerName !== '' ? $customerName : __('Cliente WooCommerce', 'nemipay-wordpress');
        $item['orderEditUrl'] = $orderEditUrl;
        return $item;
    }

    private static function get_tenant_hash(OptionsRepository $options): string
    {
        $tenantId = $options->get_tenant_id();
        return substr(hash('sha256', $tenantId !== '' ? $tenantId : 'default'), 0, 16);
    }

    private static function get_status_cache_key_for(OptionsRepository $options): string
    {
        return 'nemipay_st_' . self::get_tenant_hash($options);
    }

    private static function get_analytics_cache_key(OptionsRepository $options, int $days): string
    {
        return 'nemipay_an_' . self::get_tenant_hash($options) . '_' . $days;
    }

    private function get_status_cache_key(): string
    {
        return self::get_status_cache_key_for($this->options);
    }

    private function invalidate_analytics_cache(): void
    {
        if (!function_exists('delete_transient')) {
            return;
        }
        foreach ([7, 14, 30] as $d) {
            delete_transient(self::get_analytics_cache_key($this->options, $d));
        }
    }

    /**
     * @return array<string, mixed>
     */
    private function get_cached_tenant_status(bool $forceRefresh = false, bool $checkPey = false): array
    {
        $key = $this->get_status_cache_key();
        if (!$forceRefresh && function_exists('get_transient')) {
            $cached = get_transient($key);
            if (is_array($cached)) {
                return $cached;
            }
        }

        $status = $this->awsClient->get_tenant_status($checkPey);
        $this->cache_tenant_status($status);
        return $status;
    }

    /**
     * @param array<string, mixed> $status
     */
    private function cache_tenant_status(array $status): void
    {
        if (function_exists('set_transient')) {
            set_transient($this->get_status_cache_key(), $status, 45);
        }
    }

    private function invalidate_tenant_status_cache(): void
    {
        if (function_exists('delete_transient')) {
            delete_transient($this->get_status_cache_key());
        }
    }

    private function error_response(\Throwable $e): \WP_REST_Response
    {
        $code = (int) $e->getCode();
        $status = ($code >= 400 && $code < 600) ? $code : 502;
        if ($e instanceof \InvalidArgumentException && $status >= 500) {
            $status = 400;
        }
        $this->logger->warning('Admin REST request failed', [
            'status' => $status,
            'error' => $e->getMessage(),
        ]);
        $publicMessage = ($status >= 500 && !($e instanceof \RuntimeException && $code >= 400 && $code < 500))
            ? __('No se pudo completar la operación con el servicio NemiPay en este momento.', 'nemipay-wordpress')
            : $e->getMessage();
        return new \WP_REST_Response(
            [
                'error' => [
                    'message' => $publicMessage,
                ],
            ],
            $status
        );
    }
}
