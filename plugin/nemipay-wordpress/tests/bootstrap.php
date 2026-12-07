<?php

declare(strict_types=1);

define('ABSPATH', __DIR__ . '/../');
define('NEMIPAY_WC_DIR', dirname(__DIR__) . '/');
define('NEMIPAY_WC_DEFAULT_API_URL', 'https://api.nemipay.test');

require_once NEMIPAY_WC_DIR . 'includes/Autoloader.php';
\NemiPay\WooCommerce\Autoloader::register();

if (!function_exists('__')) {
    function __(string $text, string $domain = 'default'): string
    {
        return $text;
    }
}

if (!function_exists('wp_json_encode')) {
    function wp_json_encode(mixed $data): string|false
    {
        return json_encode($data);
    }
}

if (!function_exists('esc_url_raw')) {
    function esc_url_raw(string $url): string
    {
        return $url;
    }
}

if (!function_exists('wp_salt')) {
    function wp_salt(string $scheme = 'auth'): string
    {
        return 'phpunit-test-salt-' . $scheme;
    }
}

/** @var array<string, mixed> $GLOBALS_NEMIPAY_OPTIONS */
$GLOBALS['nemipay_test_options'] = [];

if (!function_exists('get_option')) {
    function get_option(string $option, mixed $default = false): mixed
    {
        return $GLOBALS['nemipay_test_options'][$option] ?? $default;
    }
}

if (!function_exists('update_option')) {
    function update_option(string $option, mixed $value, bool $autoload = false): bool
    {
        $GLOBALS['nemipay_test_options'][$option] = $value;
        return true;
    }
}

if (!function_exists('delete_option')) {
    function delete_option(string $option): bool
    {
        unset($GLOBALS['nemipay_test_options'][$option]);
        return true;
    }
}

if (!function_exists('get_bloginfo')) {
    function get_bloginfo(string $show = ''): string
    {
        return 'Tienda Test NemiPay';
    }
}

if (!class_exists('WC_Order')) {
    class WC_Order
    {
        private int $id;
        private string $orderNumber;
        private string $orderKey;
        private string $currency;
        private string $total;
        private bool $paid = false;
        private string $status = 'pending';
        private string $txId = '';
        /** @var array<string, mixed> */
        private array $meta = [];
        /** @var array<int, string> */
        public array $notes = [];

        public function __construct(
            int $id = 101,
            string $total = '150.00',
            string $currency = 'MXN',
            string $orderKey = 'wc_order_test_key'
        ) {
            $this->id = $id;
            $this->orderNumber = (string) $id;
            $this->total = $total;
            $this->currency = $currency;
            $this->orderKey = $orderKey;
        }

        public function get_id(): int
        {
            return $this->id;
        }

        public function get_order_number(): string
        {
            return $this->orderNumber;
        }

        public function get_order_key(): string
        {
            return $this->orderKey;
        }

        public function get_currency(): string
        {
            return $this->currency;
        }

        public function get_total(): string
        {
            return $this->total;
        }

        public function is_paid(): bool
        {
            return $this->paid;
        }

        public function get_status(): string
        {
            return $this->status;
        }

        public function get_meta(string $key, bool $single = true): mixed
        {
            return $this->meta[$key] ?? '';
        }

        public function update_meta_data(string $key, mixed $value): void
        {
            $this->meta[$key] = $value;
        }

        public function add_order_note(string $note): void
        {
            $this->notes[] = $note;
        }

        public function update_status(string $status, string $note = ''): void
        {
            $this->status = $status;
            if ($note !== '') {
                $this->notes[] = $note;
            }
        }

        public function payment_complete(string $transactionId = ''): void
        {
            $this->paid = true;
            $this->status = 'processing';
            $this->txId = $transactionId;
        }

        public function get_transaction_id(): string
        {
            return $this->txId;
        }

        public function save(): int
        {
            return $this->id;
        }

        public function get_checkout_order_received_url(): string
        {
            return 'https://tienda.test/checkout/order-received/' . $this->id . '/?key=' . $this->orderKey;
        }
    }
}

$GLOBALS['nemipay_test_cap'] = true;

if (!function_exists('current_user_can')) {
    function current_user_can(string $capability): bool
    {
        if (isset($GLOBALS['nemipay_test_caps']) && is_array($GLOBALS['nemipay_test_caps'])) {
            return (bool) ($GLOBALS['nemipay_test_caps'][$capability] ?? false);
        }
        return (bool) ($GLOBALS['nemipay_test_cap'] ?? false);
    }
}

if (!class_exists('WP_Error')) {
    class WP_Error
    {
        public string $code;
        public string $message;
        /** @var array<string, mixed> */
        public array $data;

        /**
         * @param array<string, mixed> $data
         */
        public function __construct(string $code = '', string $message = '', array $data = [])
        {
            $this->code = $code;
            $this->message = $message;
            $this->data = $data;
        }
    }
}

if (!class_exists('WP_REST_Server')) {
    class WP_REST_Server
    {
        public const READABLE = 'GET';
        public const CREATABLE = 'POST';
        public const EDITABLE = 'POST, PUT, PATCH';
    }
}

if (!class_exists('WP_REST_Request')) {
    class WP_REST_Request
    {
    }
}

if (!class_exists('WP_REST_Response')) {
    class WP_REST_Response
    {
        public mixed $data;
        public int $status;

        public function __construct(mixed $data = null, int $status = 200)
        {
            $this->data = $data;
            $this->status = $status;
        }
    }
}
