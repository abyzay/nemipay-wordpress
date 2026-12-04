<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce\Support;

defined('ABSPATH') || exit;

final class Logger
{
    public const SOURCE = 'nemipay-wordpress';
    private const RECENT_LOGS_OPTION = 'nemipay_recent_logs';
    private const MAX_RECENT_LOGS = 50;

    private const SENSITIVE_TOKENS = [
        'secret',
        'api_key',
        'apikey',
        'token',
        'authorization',
        'password',
        'whsec',
        'signature',
        'private_key',
        'pey_key',
    ];

    /**
     * @param array<string, mixed> $context
     */
    public function info(string $message, array $context = []): void
    {
        $this->log('info', $message, $context);
    }

    /**
     * @param array<string, mixed> $context
     */
    public function warning(string $message, array $context = []): void
    {
        $this->log('warning', $message, $context);
    }

    /**
     * @param array<string, mixed> $context
     */
    public function error(string $message, array $context = []): void
    {
        $this->log('error', $message, $context);
    }

    /**
     * @param array<string, mixed> $context
     */
    public function log(string $level, string $message, array $context = []): void
    {
        $safeContext = self::redact($context);
        if (!is_array($safeContext)) {
            $safeContext = [];
        }

        $safeMessage = self::redactString($message);
        $line = $safeMessage;
        if ($safeContext !== []) {
            $encoded = function_exists('wp_json_encode')
                ? wp_json_encode($safeContext)
                : json_encode($safeContext);
            if (is_string($encoded)) {
                $line .= ' ' . $encoded;
            }
        }

        if (function_exists('wc_get_logger')) {
            $wcLogger = wc_get_logger();
            $wcLogger->log($level, $line, ['source' => self::SOURCE]);
        }

        if ($this->shouldPersistRecentLog($level)) {
            $this->appendRecentLog($level, $safeMessage, $safeContext);
        }
    }

    private function shouldPersistRecentLog(string $level): bool
    {
        $normalized = strtolower($level);
        if ($normalized === 'warning' || $normalized === 'error') {
            return true;
        }
        if (function_exists('get_option')) {
            $settings = get_option('nemipay_settings', []);
            if (is_array($settings) && !empty($settings['debug_logging'])) {
                return true;
            }
        }
        return false;
    }

    /**
     * @return array<int, array<string, mixed>>
     */
    public function get_recent_logs(int $limit = 50): array
    {
        if (!function_exists('get_option')) {
            return [];
        }
        $logs = get_option(self::RECENT_LOGS_OPTION, []);
        if (!is_array($logs)) {
            return [];
        }
        $slice = array_slice(array_reverse($logs), 0, max(1, min(100, $limit)));
        return array_values($slice);
    }

    public function clear_recent_logs(): void
    {
        if (function_exists('delete_option')) {
            delete_option(self::RECENT_LOGS_OPTION);
        }
    }

    /**
     * @param mixed $value
     * @return mixed
     */
    public static function redact(mixed $value): mixed
    {
        if (is_array($value)) {
            $out = [];
            foreach ($value as $key => $item) {
                $keyLower = strtolower((string) $key);
                if ($keyLower === 'clabe' && is_string($item)) {
                    $out[$key] = self::mask_clabe($item);
                    continue;
                }
                $isSensitive = false;
                foreach (self::SENSITIVE_TOKENS as $tok) {
                    if (str_contains($keyLower, $tok)) {
                        $isSensitive = true;
                        break;
                    }
                }
                $out[$key] = $isSensitive ? '[REDACTED]' : self::redact($item);
            }
            return $out;
        }

        if (is_string($value)) {
            return self::redactString($value);
        }

        return $value;
    }

    public static function mask_clabe(?string $clabe): ?string
    {
        if ($clabe === null || $clabe === '') {
            return null;
        }
        $digits = preg_replace('/\D+/', '', $clabe) ?? '';
        if (strlen($digits) < 4) {
            return '••••';
        }
        return '••••' . substr($digits, -4);
    }

    private static function redactString(string $value): string
    {
        if (str_starts_with($value, 'whsec_') || str_starts_with($value, 'npcs_') || str_starts_with($value, 'npcb_')) {
            return '[REDACTED]';
        }
        return (string) preg_replace('/(Bearer\s+)[A-Za-z0-9._-]+/i', '$1[REDACTED]', $value);
    }

    /**
     * @param array<string, mixed> $context
     */
    private function appendRecentLog(string $level, string $message, array $context): void
    {
        if (!function_exists('get_option') || !function_exists('update_option')) {
            return;
        }
        $logs = get_option(self::RECENT_LOGS_OPTION, []);
        if (!is_array($logs)) {
            $logs = [];
        }
        $logs[] = [
            'timestamp' => gmdate('c'),
            'level' => strtoupper($level),
            'message' => $message,
            'context' => $context,
        ];
        if (count($logs) > self::MAX_RECENT_LOGS) {
            $logs = array_slice($logs, -self::MAX_RECENT_LOGS);
        }
        update_option(self::RECENT_LOGS_OPTION, $logs, false);
    }
}
