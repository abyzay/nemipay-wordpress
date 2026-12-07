<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Crypto;

defined('ABSPATH') || exit;

final class SecretVault
{
    private const SODIUM_PREFIX = 'v1s:';
    private const OPENSSL_PREFIX = 'v1g:';
    private const SODIUM_V2_PREFIX = 'v2s:';
    private const OPENSSL_V2_PREFIX = 'v2g:';

    private ?string $keyOverride;

    public function __construct(?string $keyMaterial = null)
    {
        $this->keyOverride = $keyMaterial;
    }

    public function encrypt(string $plaintext): string
    {
        if ($plaintext === '') {
            return '';
        }

        $useBlogScope = $this->shouldUseBlogScopedKey();
        $key = $useBlogScope ? $this->deriveKey(true) : $this->deriveKey(false);

        if (function_exists('sodium_crypto_secretbox')) {
            $nonce = random_bytes(SODIUM_CRYPTO_SECRETBOX_NONCEBYTES);
            $cipher = sodium_crypto_secretbox($plaintext, $nonce, $key);
            $prefix = $useBlogScope ? self::SODIUM_V2_PREFIX : self::SODIUM_PREFIX;
            return $prefix . base64_encode($nonce . $cipher);
        }

        if (!function_exists('openssl_encrypt')) {
            throw new \RuntimeException('Neither libsodium nor OpenSSL is available for secret encryption.');
        }

        $iv = random_bytes(12);
        $tag = '';
        $cipher = openssl_encrypt($plaintext, 'aes-256-gcm', $key, OPENSSL_RAW_DATA, $iv, $tag, '', 16);
        if ($cipher === false || strlen($tag) !== 16) {
            throw new \RuntimeException('Failed to encrypt secret with AES-256-GCM.');
        }
        $prefix = $useBlogScope ? self::OPENSSL_V2_PREFIX : self::OPENSSL_PREFIX;
        return $prefix . base64_encode($iv . $tag . $cipher);
    }

    public function decrypt(?string $ciphertext): ?string
    {
        if ($ciphertext === null || $ciphertext === '') {
            return null;
        }

        $isSodiumV2 = str_starts_with($ciphertext, self::SODIUM_V2_PREFIX);
        $isSodiumV1 = str_starts_with($ciphertext, self::SODIUM_PREFIX);
        if ($isSodiumV2 || $isSodiumV1) {
            if (!function_exists('sodium_crypto_secretbox_open')) {
                return null;
            }
            $prefixLen = strlen($isSodiumV2 ? self::SODIUM_V2_PREFIX : self::SODIUM_PREFIX);
            $raw = base64_decode(substr($ciphertext, $prefixLen), true);
            if ($raw === false || strlen($raw) <= SODIUM_CRYPTO_SECRETBOX_NONCEBYTES) {
                return null;
            }
            $nonce = substr($raw, 0, SODIUM_CRYPTO_SECRETBOX_NONCEBYTES);
            $box = substr($raw, SODIUM_CRYPTO_SECRETBOX_NONCEBYTES);
            $key = $this->deriveKey($isSodiumV2);
            $plain = sodium_crypto_secretbox_open($box, $nonce, $key);
            return $plain === false ? null : $plain;
        }

        $isOpensslV2 = str_starts_with($ciphertext, self::OPENSSL_V2_PREFIX);
        $isOpensslV1 = str_starts_with($ciphertext, self::OPENSSL_PREFIX);
        if ($isOpensslV2 || $isOpensslV1) {
            if (!function_exists('openssl_decrypt')) {
                return null;
            }
            $prefixLen = strlen($isOpensslV2 ? self::OPENSSL_V2_PREFIX : self::OPENSSL_PREFIX);
            $raw = base64_decode(substr($ciphertext, $prefixLen), true);
            if ($raw === false || strlen($raw) <= 28) {
                return null;
            }
            $iv = substr($raw, 0, 12);
            $tag = substr($raw, 12, 16);
            $cipher = substr($raw, 28);
            $key = $this->deriveKey($isOpensslV2);
            $plain = openssl_decrypt($cipher, 'aes-256-gcm', $key, OPENSSL_RAW_DATA, $iv, $tag, '');
            return $plain === false ? null : $plain;
        }

        return null;
    }

    private function shouldUseBlogScopedKey(): bool
    {
        return $this->keyOverride === null
            && function_exists('is_multisite')
            && is_multisite()
            && function_exists('get_current_blog_id');
    }

    public static function is_using_weak_key(): bool
    {
        if (defined('NEMIPAY_ENCRYPTION_KEY') && is_string(NEMIPAY_ENCRYPTION_KEY) && strlen(NEMIPAY_ENCRYPTION_KEY) >= 16) {
            return false;
        }
        $auth = function_exists('wp_salt') ? wp_salt('auth') : (defined('AUTH_KEY') ? (string) AUTH_KEY : '');
        $secure = function_exists('wp_salt') ? wp_salt('secure_auth') : (defined('SECURE_AUTH_KEY') ? (string) SECURE_AUTH_KEY : '');
        $weakPlaceholders = ['', 'put your unique phrase here', 'nemipay-fallback-auth', 'nemipay-fallback-secure'];
        return in_array($auth, $weakPlaceholders, true)
            || in_array($secure, $weakPlaceholders, true)
            || strlen($auth) < 16
            || strlen($secure) < 16;
    }

    private function deriveKey(bool $blogScoped = false): string
    {
        if ($this->keyOverride !== null && $this->keyOverride !== '') {
            return hash('sha256', $this->keyOverride, true);
        }

        if (defined('NEMIPAY_ENCRYPTION_KEY') && is_string(NEMIPAY_ENCRYPTION_KEY) && NEMIPAY_ENCRYPTION_KEY !== '') {
            if ($blogScoped && function_exists('get_current_blog_id')) {
                $blogId = (int) get_current_blog_id();
                return hash('sha256', NEMIPAY_ENCRYPTION_KEY . '|blog:' . $blogId . '|nemipay-vault-v2', true);
            }
            return hash('sha256', NEMIPAY_ENCRYPTION_KEY . '|nemipay-vault-v1', true);
        }

        $saltAuth = function_exists('wp_salt') ? wp_salt('auth') : (defined('AUTH_KEY') ? (string) AUTH_KEY : 'nemipay-fallback-auth');
        $saltSecure = function_exists('wp_salt') ? wp_salt('secure_auth') : (defined('SECURE_AUTH_KEY') ? (string) SECURE_AUTH_KEY : 'nemipay-fallback-secure');

        if ($blogScoped && function_exists('get_current_blog_id')) {
            $blogId = (int) get_current_blog_id();
            return hash('sha256', $saltAuth . '|' . $saltSecure . '|blog:' . $blogId . '|nemipay-vault-v2', true);
        }

        return hash('sha256', $saltAuth . '|' . $saltSecure . '|nemipay-vault-v1', true);
    }
}
