<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Config;

use NemiPay\WooCommerce\Crypto\SecretVault;

defined('ABSPATH') || exit;

final class OptionsRepository
{
    public const OPTION_SETTINGS = 'nemipay_settings';
    public const OPTION_SECRETS = 'nemipay_secrets_enc';

    private SecretVault $vault;

    public function __construct(SecretVault $vault)
    {
        $this->vault = $vault;
    }

    /**
     * @return array<string, mixed>
     */
    public function get_settings(): array
    {
        $defaults = [
            'api_base_url' => defined('NEMIPAY_WC_DEFAULT_API_URL')
                ? NEMIPAY_WC_DEFAULT_API_URL
                : 'https://f0hxiy9wm1.execute-api.us-east-2.amazonaws.com/dev',
            'tenant_id' => '',
            'webhook_url' => '',
            'bank_account_mode' => 'API_KEY_DEFAULT',
            'checkout_ttl_seconds' => 600,
            'debug_logging' => false,
            'onboarding_step' => 1,
            'webhook_verified_at' => '',
            'remove_data_on_uninstall' => false,
        ];

        $saved = get_option(self::OPTION_SETTINGS, []);
        if (!is_array($saved)) {
            return $defaults;
        }
        return array_merge($defaults, $saved);
    }

    /**
     * @param array<string, mixed> $updates
     * @return array<string, mixed>
     */
    public function update_settings(array $updates): array
    {
        $merged = array_merge($this->get_settings(), $updates);
        if (isset($merged['api_base_url'])) {
            $merged['api_base_url'] = rtrim(esc_url_raw((string) $merged['api_base_url']), '/');
        }
        if (isset($merged['checkout_ttl_seconds'])) {
            $merged['checkout_ttl_seconds'] = max(360, min(86400, (int) $merged['checkout_ttl_seconds']));
        }
        update_option(self::OPTION_SETTINGS, $merged, false);
        return $merged;
    }

    public function get_api_base_url(): string
    {
        $settings = $this->get_settings();
        $url = trim((string) ($settings['api_base_url'] ?? ''));
        return $url !== '' ? rtrim($url, '/') : (string) NEMIPAY_WC_DEFAULT_API_URL;
    }

    public function get_tenant_id(): string
    {
        $settings = $this->get_settings();
        return trim((string) ($settings['tenant_id'] ?? ''));
    }

    public function is_connected(): bool
    {
        return $this->get_tenant_id() !== '' && $this->get_client_secret() !== '';
    }

    /**
     * @return array<string, mixed>
     */
    private function get_secrets_map(): array
    {
        $raw = get_option(self::OPTION_SECRETS, '');
        if (!is_string($raw) || $raw === '') {
            return [];
        }
        $decrypted = $this->vault->decrypt($raw);
        if ($decrypted === null) {
            return [];
        }
        $decoded = json_decode($decrypted, true);
        return is_array($decoded) ? $decoded : [];
    }

    /**
     * @param array<string, mixed> $updates
     */
    public function save_secrets(array $updates): void
    {
        $current = $this->get_secrets_map();
        $merged = array_merge($current, $updates);
        $json = function_exists('wp_json_encode') ? wp_json_encode($merged) : json_encode($merged);
        if (!is_string($json)) {
            throw new \RuntimeException('Failed to serialize encrypted secrets.');
        }
        update_option(self::OPTION_SECRETS, $this->vault->encrypt($json), false);
    }

    public function get_client_secret(): string
    {
        $map = $this->get_secrets_map();
        return trim((string) ($map['client_secret'] ?? ''));
    }

    public function get_callback_secret(): string
    {
        $map = $this->get_secrets_map();
        return trim((string) ($map['callback_secret'] ?? ''));
    }

    public function rotate_local_callback_secret(string $newSecret, int $graceExpiresAt): void
    {
        $map = $this->get_secrets_map();
        $prev = trim((string) ($map['callback_secret'] ?? ''));
        $this->save_secrets([
            'callback_secret_previous' => $prev !== '' ? $prev : null,
            'callback_secret_previous_expires_at' => $prev !== '' ? $graceExpiresAt : null,
            'callback_secret' => $newSecret,
        ]);
    }

    /**
     * @return array<int, string>
     */
    public function get_valid_callback_secrets(?int $now = null): array
    {
        $nowTs = $now ?? time();
        $map = $this->get_secrets_map();
        $secrets = [];

        $curr = trim((string) ($map['callback_secret'] ?? ''));
        if ($curr !== '') {
            $secrets[] = $curr;
        }

        $prev = trim((string) ($map['callback_secret_previous'] ?? ''));
        $prevExp = isset($map['callback_secret_previous_expires_at'])
            ? (int) $map['callback_secret_previous_expires_at']
            : 0;
        if ($prev !== '' && $prevExp > 0 && $nowTs <= $prevExp) {
            $secrets[] = $prev;
        }

        return $secrets;
    }
}
