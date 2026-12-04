<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Crypto;

defined('ABSPATH') || exit;

final class SecretVault
{
    private const SODIUM_PREFIX = 'v1s:';
    private const OPENSSL_PREFIX = 'v1g:';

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

        $key = $this->deriveKey();

        if (function_exists('sodium_crypto_secretbox')) {
            $nonce = random_bytes(SODIUM_CRYPTO_SECRETBOX_NONCEBYTES);
            $cipher = sodium_crypto_secretbox($plaintext, $nonce, $key);
            return self::SODIUM_PREFIX . base64_encode($nonce . $cipher);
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
        return self::OPENSSL_PREFIX . base64_encode($iv . $tag . $cipher);
    }

    public function decrypt(?string $ciphertext): ?string
    {
        if ($ciphertext === null || $ciphertext === '') {
            return null;
        }

        $key = $this->deriveKey();

        if (str_starts_with($ciphertext, self::SODIUM_PREFIX)) {
            if (!function_exists('sodium_crypto_secretbox_open')) {
                return null;
            }
            $raw = base64_decode(substr($ciphertext, strlen(self::SODIUM_PREFIX)), true);
            if ($raw === false || strlen($raw) <= SODIUM_CRYPTO_SECRETBOX_NONCEBYTES) {
                return null;
            }
            $nonce = substr($raw, 0, SODIUM_CRYPTO_SECRETBOX_NONCEBYTES);
            $box = substr($raw, SODIUM_CRYPTO_SECRETBOX_NONCEBYTES);
            $plain = sodium_crypto_secretbox_open($box, $nonce, $key);
            return $plain === false ? null : $plain;
        }

        if (str_starts_with($ciphertext, self::OPENSSL_PREFIX)) {
            if (!function_exists('openssl_decrypt')) {
                return null;
            }
            $raw = base64_decode(substr($ciphertext, strlen(self::OPENSSL_PREFIX)), true);
            if ($raw === false || strlen($raw) <= 28) {
                return null;
            }
            $iv = substr($raw, 0, 12);
            $tag = substr($raw, 12, 16);
            $cipher = substr($raw, 28);
            $plain = openssl_decrypt($cipher, 'aes-256-gcm', $key, OPENSSL_RAW_DATA, $iv, $tag, '');
            return $plain === false ? null : $plain;
        }

        return null;
    }

    private function deriveKey(): string
    {
        if ($this->keyOverride !== null && $this->keyOverride !== '') {
            return hash('sha256', $this->keyOverride, true);
        }

        $saltAuth = function_exists('wp_salt') ? wp_salt('auth') : (defined('AUTH_KEY') ? (string) AUTH_KEY : 'nemipay-fallback-auth');
        $saltSecure = function_exists('wp_salt') ? wp_salt('secure_auth') : (defined('SECURE_AUTH_KEY') ? (string) SECURE_AUTH_KEY : 'nemipay-fallback-secure');
        return hash('sha256', $saltAuth . '|' . $saltSecure . '|nemipay-vault-v1', true);
    }
}
