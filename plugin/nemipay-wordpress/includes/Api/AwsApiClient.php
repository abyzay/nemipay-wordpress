<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Api;

use NemiPay\WooCommerce\Config\OptionsRepository;
use NemiPay\WooCommerce\Support\Logger;

defined('ABSPATH') || exit;

final class AwsApiClient
{
    private OptionsRepository $options;
    private HmacSigner $signer;
    private Logger $logger;

    public function __construct(OptionsRepository $options, HmacSigner $signer, Logger $logger)
    {
        $this->options = $options;
        $this->signer = $signer;
        $this->logger = $logger;
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function register_tenant(array $payload): array
    {
        return $this->request('POST', '/v1/tenants/register', [], $payload, false);
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function update_pey_config(array $payload): array
    {
        return $this->request('PUT', '/v1/tenants/me/pey-config', [], $payload, true);
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function rotate_credentials(array $payload): array
    {
        return $this->request('POST', '/v1/tenants/me/credentials/rotate', [], $payload, true);
    }

    /**
     * @return array<string, mixed>
     */
    public function get_tenant_status(bool $checkPey = true): array
    {
        $query = $checkPey ? [] : ['check_pey' => '0'];
        return $this->request('GET', '/v1/tenants/me/status', $query, null, true);
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function register_bank_account(array $payload): array
    {
        return $this->request('POST', '/v1/tenants/me/bank-accounts', [], $payload, true);
    }

    /**
     * @return array<string, mixed>
     */
    public function get_current_bank_account(bool $sync = false): array
    {
        $query = $sync ? ['sync' => '1'] : [];
        return $this->request('GET', '/v1/tenants/me/bank-accounts/current', $query, null, true);
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function create_charge(array $payload, ?string $idempotencyKey = null): array
    {
        $key = $idempotencyKey ?? $this->signer->generate_uuid_v4();
        return $this->request(
            'POST',
            '/v1/tenants/me/charges',
            [],
            $payload,
            true,
            ['Idempotency-Key' => $key]
        );
    }

    /**
     * @param array<string, string|int> $filters
     * @return array<string, mixed>
     */
    public function list_charges(array $filters = []): array
    {
        $query = [];
        foreach ($filters as $k => $v) {
            if ($v !== '' && $v !== null) {
                $query[(string) $k] = (string) $v;
            }
        }
        return $this->request('GET', '/v1/tenants/me/charges', $query, null, true);
    }

    /**
     * @return array<string, mixed>
     */
    public function get_charge(string $chargeId, bool $sync = false): array
    {
        $this->assert_safe_identifier($chargeId, 'chargeId');
        $query = $sync ? ['sync' => '1'] : [];
        return $this->request('GET', '/v1/tenants/me/charges/' . rawurlencode($chargeId), $query, null, true);
    }

    /**
     * @return array<string, mixed>
     */
    public function cancel_charge(string $chargeId): array
    {
        $this->assert_safe_identifier($chargeId, 'chargeId');
        return $this->request('POST', '/v1/tenants/me/charges/' . rawurlencode($chargeId) . '/cancel', [], [], true);
    }

    /**
     * @return array<string, mixed>
     */
    public function get_analytics_summary(int $days = 14): array
    {
        return $this->request('GET', '/v1/tenants/me/analytics/summary', ['days' => (string) $days], null, true);
    }

    /**
     * @return array<string, mixed>
     */
    public function get_audit_logs(int $limit = 50): array
    {
        return $this->request('GET', '/v1/tenants/me/diagnostics/audit-logs', ['limit' => (string) $limit], null, true);
    }

    private function assert_safe_identifier(string $value, string $label): void
    {
        if (!preg_match('/^[A-Za-z0-9_-]{1,64}$/', $value)) {
            throw new \InvalidArgumentException(sprintf('Identificador %s inválido.', $label), 400);
        }
    }

    /**
     * @param array<string, string> $query
     * @param array<string, mixed>|null $jsonBody
     * @param array<string, string> $extraHeaders
     * @return array<string, mixed>
     */
    private function request(
        string $method,
        string $path,
        array $query,
        ?array $jsonBody,
        bool $authenticated,
        array $extraHeaders = []
    ): array {
        $baseUrl = OptionsRepository::validate_api_base_url($this->options->get_api_base_url());

        // Sort query parameters and encode with RFC1738 so canonical string matches Python urlencode(sorted_items)
        $pathWithQuery = $path;
        if ($query !== []) {
            ksort($query, SORT_STRING);
            $qs = http_build_query($query, '', '&', PHP_QUERY_RFC1738);
            if ($qs !== '') {
                $pathWithQuery .= '?' . $qs;
            }
        }

        $rawBody = '';
        if ($jsonBody !== null) {
            $encoded = function_exists('wp_json_encode')
                ? wp_json_encode($jsonBody)
                : json_encode($jsonBody);
            if (!is_string($encoded)) {
                throw new \RuntimeException('Failed to encode JSON payload.');
            }
            $rawBody = $encoded;
        }

        $headers = [
            'Accept' => 'application/json',
            'Content-Type' => 'application/json',
            'User-Agent' => 'NemiPay-WooCommerce/' . (defined('NEMIPAY_WC_VERSION') ? (string) NEMIPAY_WC_VERSION : '1.0.3'),
        ];

        if ($authenticated) {
            $tenantId = $this->options->get_tenant_id();
            $clientSecret = $this->options->get_client_secret();
            if ($tenantId === '' || $clientSecret === '') {
                throw new \RuntimeException('NemiPay no está conectado al backend AWS.');
            }
            $headers = array_merge(
                $headers,
                $this->signer->sign_headers($clientSecret, $tenantId, $method, $pathWithQuery, $rawBody)
            );
        }

        $headers = array_merge($headers, $extraHeaders);
        $url = $baseUrl . $pathWithQuery;

        $response = wp_remote_request(
            $url,
            [
                'method' => strtoupper($method),
                'timeout' => 15,
                'redirection' => 0,
                'sslverify' => !OptionsRepository::is_local_dev_url($baseUrl),
                'headers' => $headers,
                'body' => $rawBody !== '' ? $rawBody : null,
            ]
        );

        if (is_wp_error($response)) {
            $errMsg = $response->get_error_message();
            $this->logger->error('AWS API transport error', ['path' => $path, 'error' => $errMsg]);
            throw new \RuntimeException('Error de comunicación con el servicio NemiPay: ' . $errMsg);
        }

        $statusCode = (int) wp_remote_retrieve_response_code($response);
        $respBody = (string) wp_remote_retrieve_body($response);
        $decoded = json_decode($respBody, true);
        if (!is_array($decoded)) {
            $decoded = [];
        }

        if ($statusCode < 200 || $statusCode >= 300) {
            $errCode = (string) ($decoded['error']['code'] ?? ('HTTP_' . $statusCode));
            $errMessage = (string) ($decoded['error']['message'] ?? ('Error del servidor (' . $statusCode . ')'));
            $this->logger->warning(
                'AWS API returned non-2xx status',
                ['path' => $path, 'status' => $statusCode, 'code' => $errCode]
            );
            throw new \RuntimeException($errMessage . ' [' . $errCode . ']', $statusCode);
        }

        return $decoded;
    }
}
