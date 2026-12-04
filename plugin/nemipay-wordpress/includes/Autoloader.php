<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce;

defined('ABSPATH') || exit;

final class Autoloader
{
    private const PREFIX = 'NemiPay\\WooCommerce\\';

    public static function register(): void
    {
        spl_autoload_register([self::class, 'autoload']);
    }

    public static function autoload(string $class): void
    {
        if (strpos($class, self::PREFIX) !== 0) {
            return;
        }

        $relative = substr($class, strlen(self::PREFIX));
        if (strpos($relative, 'Admin\\') === 0) {
            $adminRelative = substr($relative, strlen('Admin\\'));
            $adminPath = NEMIPAY_WC_DIR . 'admin/' . str_replace('\\', '/', $adminRelative) . '.php';
            if (is_readable($adminPath)) {
                require_once $adminPath;
                return;
            }
        }

        $path = NEMIPAY_WC_DIR . 'includes/' . str_replace('\\', '/', $relative) . '.php';
        if (is_readable($path)) {
            require_once $path;
        }
    }
}
