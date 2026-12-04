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
    /** @var array<string, mixed>|null */
    private ?array $settingsCache = null;
    /** @var array<string, mixed>|null */
    private ?array $secretsCache = null;

    public function __construct(SecretVault $vault)
    {
        $this->vault = $vault;
    }

    public function clear_cache(): void
    {
        $this->settingsCache = null;
        $this->secretsCache = null;
    }

    public static function is_local_dev_url(string $url): bool
    {
        $parts = parse_url(trim($url));
        if (!is_array($parts)) {
            return false;
        }
        $scheme = strtolower((string) ($parts['scheme'] ?? ''));
        $host = strtolower((string) ($parts['host'] ?? ''));
        return $scheme === 'http' && in_array($host, ['localhost', '127.0.0.1', 'host.docker.internal'], true);
    }

    public static function validate_api_base_url(string $url): string
    {
        $trimmed = rtrim(trim($url), '/');
        if ($trimmed === '') {
            throw new \InvalidArgumentException('La URL del backend AWS es obligatoria.');
        }

        $parts = parse_url($trimmed);
        if (!is_array($parts)) {
            throw new \InvalidArgumentException('La URL del backend AWS no es válida.');
        }

        $scheme = strtolower((string) ($parts['scheme'] ?? ''));
        $host = strtolower(rtrim((string) ($parts['host'] ?? ''), '.'));
        if ($host === '') {
            throw new \InvalidArgumentException('La URL del backend AWS debe incluir un dominio válido.');
        }

        if (isset($parts['user']) || isset($parts['pass'])) {
            throw new \InvalidArgumentException('La URL del backend AWS no puede contener credenciales embebidas.');
        }

        if (isset($parts['query']) || isset($parts['fragment'])) {
            throw new \InvalidArgumentException('La URL del backend AWS no puede incluir parámetros ni fragmentos.');
        }

        if ($host === '169.254.169.254' || $host === 'metadata.google.internal' || str_ends_with($host, '.internal')) {
            if ($host !== 'host.docker.internal') {
                throw new \InvalidArgumentException('Host interno no permitido para la URL del backend.');
            }
        }

        if ($scheme === 'https') {
            return $trimmed;
        }

        $isLocalHost = in_array($host, ['localhost', '127.0.0.1', 'host.docker.internal'], true);
        $debugAllowed = !defined('WP_DEBUG') || WP_DEBUG || defined('WP_ENVIRONMENT_TYPE');
        if ($scheme === 'http' && $isLocalHost && $debugAllowed) {
            return $trimmed;
        }

        throw new \InvalidArgumentException('La URL del backend AWS debe usar HTTPS.');
    }

    /**
     * @return array<string, mixed>
     */
    public function get_settings(): array
    {
        if ($this->settingsCache !== null) {
            return $this->settingsCache;
        }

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
            $this->settingsCache = $defaults;
            return $this->settingsCache;
        }
        $this->settingsCache = array_merge($defaults, $saved);
        return $this->settingsCache;
    }

    /**
     * @param array<string, mixed> $updates
     * @return array<string, mixed>
     */
    public function update_settings(array $updates): array
    {
        $this->settingsCache = null;
        $merged = array_merge($this->get_settings(), $updates);
        if (isset($merged['api_base_url'])) {
            $merged['api_base_url'] = rtrim(esc_url_raw((string) $merged['api_base_url']), '/');
        }
        if (isset($merged['checkout_ttl_seconds'])) {
            $merged['checkout_ttl_seconds'] = max(360, min(86400, (int) $merged['checkout_ttl_seconds']));
        }
        update_option(self::OPTION_SETTINGS, $merged, false);
        $this->settingsCache = $merged;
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
        if ($this->secretsCache !== null) {
            return $this->secretsCache;
        }

        $raw = get_option(self::OPTION_SECRETS, '');
        if (!is_string($raw) || $raw === '') {
            $this->secretsCache = [];
            return $this->secretsCache;
        }
        $decrypted = $this->vault->decrypt($raw);
        if ($decrypted === null) {
            $this->secretsCache = [];
            return $this->secretsCache;
        }
        $decoded = json_decode($decrypted, true);
        $this->secretsCache = is_array($decoded) ? $decoded : [];
        return $this->secretsCache;
    }

    /**
     * @param array<string, mixed> $updates
     */
    public function save_secrets(array $updates): void
    {
        $this->secretsCache = null;
        $current = $this->get_secrets_map();
        $merged = array_merge($current, $updates);
        $json = function_exists('wp_json_encode') ? wp_json_encode($merged) : json_encode($merged);
        if (!is_string($json)) {
            throw new \RuntimeException('Failed to serialize encrypted secrets.');
        }
        update_option(self::OPTION_SECRETS, $this->vault->encrypt($json), false);
        $this->secretsCache = $merged;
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
