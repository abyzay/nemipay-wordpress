<?php

declare(strict_types=1);

namespace NemiPay\WooCommerce;

defined('ABSPATH') || exit;

final class Deactivator
{
    public static function deactivate(): void
    {
        delete_transient('nemipay_activation_redirect');
    }
}
