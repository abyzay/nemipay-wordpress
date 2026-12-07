<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Api;

defined('ABSPATH') || exit;

final class HmacSigner
{
    public const HEADER_TENANT_ID = 'x-nemipay-tenant-id';
    public const HEADER_TIMESTAMP = 'x-nemipay-timestamp';
    public const HEADER_NONCE = 'x-nemipay-nonce';
    public const HEADER_SIGNATURE = 'x-nemipay-signature';
    public const HEADER_CONTENT_SHA256 = 'x-nemipay-content-sha256';
    public const DEFAULT_TOLERANCE_SECONDS = 300;

    public function build_canonical_string(
        string $method,
        string $pathWithQuery,
        int $timestamp,
        string $nonce,
        string $rawBody
    ): string {
        $bodyHash = hash('sha256', $rawBody);
        return strtoupper($method) . "\n" . $pathWithQuery . "\n" . $timestamp . "\n" . $nonce . "\n" . $bodyHash;
    }

    /**
     * @return array<string, string>
     */
    public function sign_headers(
        string $secret,
        string $tenantId,
        string $method,
        string $pathWithQuery,
        string $rawBody = '',
        ?int $timestamp = null,
        ?string $nonce = null
    ): array {
        $ts = $timestamp ?? time();
        $reqNonce = $nonce ?? $this->generate_uuid_v4();
        $bodyHash = hash('sha256', $rawBody);
        $canonical = strtoupper($method) . "\n" . $pathWithQuery . "\n" . $ts . "\n" . $reqNonce . "\n" . $bodyHash;
        $digest = hash_hmac('sha256', $canonical, $secret);

        return [
            'X-NemiPay-Tenant-Id' => $tenantId,
            'X-NemiPay-Timestamp' => (string) $ts,
            'X-NemiPay-Nonce' => $reqNonce,
            'X-NemiPay-Content-Sha256' => $bodyHash,
            'X-NemiPay-Signature' => 'v1=' . $digest,
        ];
    }

    /**
     * @param array<string, string|array<int, string>> $headers
     * @param array<int, string> $candidateSecrets
     * @return array{tenant_id: string, timestamp: int, nonce: string}
     */
    public function verify_incoming_request(
        array $headers,
        string $method,
        string $pathWithQuery,
        string $rawBody,
        array $candidateSecrets,
        ?int $nowEpoch = null,
        int $toleranceSeconds = self::DEFAULT_TOLERANCE_SECONDS
    ): array {
        $lowered = [];
        foreach ($headers as $k => $v) {
            $val = is_array($v) ? (string) ($v[0] ?? '') : (string) $v;
            $lowered[strtolower(str_replace('_', '-', (string) $k))] = trim($val);
        }

        $tenantId = $lowered[self::HEADER_TENANT_ID] ?? '';
        $tsRaw = $lowered[self::HEADER_TIMESTAMP] ?? '';
        $nonce = $lowered[self::HEADER_NONCE] ?? '';
        $sigHeader = $lowered[self::HEADER_SIGNATURE] ?? '';
        $providedBodyHash = strtolower($lowered[self::HEADER_CONTENT_SHA256] ?? '');

        if ($tenantId === '' || $tsRaw === '' || $nonce === '' || $sigHeader === '') {
            throw new \RuntimeException('Missing required HMAC authentication headers.');
        }

        if (!ctype_digit($tsRaw)) {
            throw new \RuntimeException('Invalid X-NemiPay-Timestamp header.');
        }

        $timestamp = (int) $tsRaw;
        $now = $nowEpoch ?? time();
        if (abs($now - $timestamp) > $toleranceSeconds) {
            throw new \RuntimeException('Request timestamp outside allowed tolerance window.');
        }

        if (!preg_match('/^[A-Za-z0-9._-]{16,128}$/', $nonce)) {
            throw new \RuntimeException('Invalid X-NemiPay-Nonce format.');
        }

        if (!str_starts_with($sigHeader, 'v1=') && !str_starts_with($sigHeader, 'v1,')) {
            throw new \RuntimeException('Unsupported signature version.');
        }

        $providedSig = substr($sigHeader, 3);
        $canonical = $this->build_canonical_string($method, $pathWithQuery, $timestamp, $nonce, $rawBody);

        $secrets = array_values(array_filter($candidateSecrets, static fn (string $s): bool => $s !== ''));
        if ($secrets === []) {
            throw new \RuntimeException('Callback signing secret is not configured.');
        }

        foreach ($secrets as $secret) {
            $expected = hash_hmac('sha256', $canonical, $secret);
            if (hash_equals($expected, $providedSig)) {
                if ($providedBodyHash !== '' && !hash_equals($providedBodyHash, hash('sha256', $rawBody))) {
                    throw new \RuntimeException('Request body hash mismatch.');
                }
                return [
                    'tenant_id' => $tenantId,
                    'timestamp' => $timestamp,
                    'nonce' => $nonce,
                ];
            }
        }

        throw new \RuntimeException('Invalid HMAC signature.');
    }

    public function claim_nonce(string $tenantId, string $nonce, int $ttlSeconds = 600): bool
    {
        $key = 'nemipay_nonce_' . substr(hash('sha256', $tenantId . '|' . $nonce), 0, 32);

        if (function_exists('wp_using_ext_object_cache') && wp_using_ext_object_cache() && function_exists('wp_cache_add')) {
            return (bool) wp_cache_add($key, '1', 'nemipay_nonces', $ttlSeconds);
        }

        if (isset($GLOBALS['wpdb']) && $GLOBALS['wpdb'] instanceof \wpdb) {
            $wpdb = $GLOBALS['wpdb'];
            $now = time();
            $optionName = '_transient_' . $key;
            $timeoutName = '_transient_timeout_' . $key;

            // Remove expired lock rows if any before atomic insert
            // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
            $existingTimeout = $wpdb->get_var(
                $wpdb->prepare("SELECT option_value FROM {$wpdb->options} WHERE option_name = %s LIMIT 1", $timeoutName)
            );
            if ($existingTimeout !== null && (int) $existingTimeout < $now) {
                // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
                $wpdb->query(
                    $wpdb->prepare(
                        "DELETE FROM {$wpdb->options} WHERE option_name IN (%s, %s)",
                        $optionName,
                        $timeoutName
                    )
                );
            }

            // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
            $inserted = $wpdb->query(
                $wpdb->prepare(
                    "INSERT IGNORE INTO {$wpdb->options} (option_name, option_value, autoload) VALUES (%s, %s, 'no')",
                    $optionName,
                    '1'
                )
            );
            if ((int) $inserted !== 1) {
                return false;
            }

            // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
            $wpdb->query(
                $wpdb->prepare(
                    "INSERT INTO {$wpdb->options} (option_name, option_value, autoload) VALUES (%s, %s, 'no') ON DUPLICATE KEY UPDATE option_value = VALUES(option_value)",
                    $timeoutName,
                    (string) ($now + max(1, $ttlSeconds))
                )
            );
            return true;
        }

        if (!function_exists('get_transient') || !function_exists('set_transient')) {
            return true;
        }
        if (get_transient($key) !== false) {
            return false;
        }
        return set_transient($key, '1', $ttlSeconds);
    }

    public static function cleanup_expired_nonces(int $batchLimit = 500): int
    {
        if (!isset($GLOBALS['wpdb']) || !$GLOBALS['wpdb'] instanceof \wpdb) {
            return 0;
        }
        $wpdb = $GLOBALS['wpdb'];
        $now = time();
        $prefix = $wpdb->esc_like('_transient_timeout_nemipay_nonce_') . '%';
        // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching
        $expiredTimeouts = $wpdb->get_col(
            $wpdb->prepare(
                "SELECT option_name FROM {$wpdb->options} WHERE option_name LIKE %s AND CAST(option_value AS UNSIGNED) < %d LIMIT %d",
                $prefix,
                $now,
                max(1, min(1000, $batchLimit))
            )
        );
        if (!is_array($expiredTimeouts) || $expiredTimeouts === []) {
            return 0;
        }

        $namesToDelete = [];
        foreach ($expiredTimeouts as $timeoutName) {
            $timeoutStr = (string) $timeoutName;
            $namesToDelete[] = $timeoutStr;
            if (str_starts_with($timeoutStr, '_transient_timeout_')) {
                $namesToDelete[] = '_transient_' . substr($timeoutStr, strlen('_transient_timeout_'));
            }
        }

        $placeholders = implode(', ', array_fill(0, count($namesToDelete), '%s'));
        // phpcs:ignore WordPress.DB.DirectDatabaseQuery.DirectQuery,WordPress.DB.DirectDatabaseQuery.NoCaching,WordPress.DB.PreparedSQL.InterpolatedNotPrepared
        $deleted = $wpdb->query(
            $wpdb->prepare(
                "DELETE FROM {$wpdb->options} WHERE option_name IN ({$placeholders})",
                ...$namesToDelete
            )
        );
        return is_int($deleted) ? $deleted : 0;
    }

    public function generate_uuid_v4(): string
    {
        $data = random_bytes(16);
        $data[6] = chr((ord($data[6]) & 0x0f) | 0x40);
        $data[8] = chr((ord($data[8]) & 0x3f) | 0x80);
        return vsprintf('%s%s-%s-%s-%s-%s%s%s', str_split(bin2hex($data), 4));
    }
}
