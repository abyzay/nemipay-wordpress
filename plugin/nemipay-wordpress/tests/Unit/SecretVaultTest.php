<?php

declare(strict_types=1);

use NemiPay\WooCommerce\Crypto\SecretVault;
use PHPUnit\Framework\TestCase;

final class SecretVaultTest extends TestCase
{
    public function test_encrypts_and_decrypts_round_trip(): void
    {
        $vault = new SecretVault('test-master-key-material');
        $cipher = $vault->encrypt('npcs_super_secret_token_value');

        $this->assertNotSame('npcs_super_secret_token_value', $cipher);
        $this->assertSame('npcs_super_secret_token_value', $vault->decrypt($cipher));
    }

    public function test_returns_null_on_tampered_ciphertext(): void
    {
        $vault = new SecretVault('test-master-key-material');
        $cipher = $vault->encrypt('secret_value');
        $tampered = substr($cipher, 0, -2) . 'AA';

        $this->assertNull($vault->decrypt($tampered));
    }

    public function test_empty_plaintext_and_invalid_prefix_handling(): void
    {
        $vault = new SecretVault('test-master-key-material');
        $this->assertSame('', $vault->encrypt(''));
        $this->assertNull($vault->decrypt(''));
        $this->assertNull($vault->decrypt('unknown_prefix:abc'));
        $this->assertFalse(SecretVault::is_using_weak_key());
    }
}
