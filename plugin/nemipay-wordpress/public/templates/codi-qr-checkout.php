<?php
/**
 * Checkout QR CoDi template using Pey's native qrImage.
 *
 * @var \WC_Order $order
 * @var string    $qrImage
 * @var string    $codiQrId
 * @var string    $expiresAt
 * @var string    $amountFormatted
 * @var string    $logoUrl
 * @var string    $errorMessage
 */

defined('ABSPATH') || exit;
?>
<div class="nemipay-checkout-wrap" id="nemipay-checkout-app">
    <div class="nemipay-checkout-card">
        <div class="nemipay-checkout-header">
            <div class="nemipay-brand">
                <img src="<?php echo esc_url($logoUrl); ?>" alt="NemiPay" class="nemipay-brand-logo" />
                <div>
                    <span class="nemipay-badge-codi"><?php esc_html_e('CoDi® Banxico', 'nemipay-wordpress'); ?></span>
                    <h2 class="nemipay-checkout-title"><?php esc_html_e('Escanea para pagar tu pedido', 'nemipay-wordpress'); ?></h2>
                </div>
            </div>
            <div class="nemipay-amount-box">
                <span class="nemipay-amount-label"><?php echo esc_html(sprintf(__('Pedido #%s', 'nemipay-wordpress'), $order->get_order_number())); ?></span>
                <div class="nemipay-amount-value"><?php echo wp_kses_post($amountFormatted); ?></div>
                <span class="nemipay-currency-tag">MXN</span>
            </div>
        </div>

        <?php if ($errorMessage !== '') : ?>
            <div class="nemipay-alert nemipay-alert-error" role="alert">
                <strong><?php esc_html_e('No se pudo generar el QR CoDi:', 'nemipay-wordpress'); ?></strong>
                <span><?php echo esc_html($errorMessage); ?></span>
            </div>
        <?php endif; ?>

        <div class="nemipay-checkout-grid">
            <div class="nemipay-qr-stage">
                <div class="nemipay-qr-frame" id="nemipay-qr-frame">
                    <?php $validQrImage = $qrImage !== '' && preg_match('/^[A-Za-z0-9+\/=\r\n]+$/', $qrImage) === 1; ?>
                    <?php if ($validQrImage) : ?>
                        <img
                            id="nemipay-qr-img"
                            class="nemipay-qr-img"
                            src="<?php echo esc_attr('data:image/png;base64,' . $qrImage); ?>"
                            alt="<?php esc_attr_e('Código QR CoDi para pago del pedido', 'nemipay-wordpress'); ?>"
                        />
                    <?php else : ?>
                        <img
                            id="nemipay-qr-img"
                            class="nemipay-qr-img nemipay-hidden"
                            src=""
                            alt="<?php esc_attr_e('Código QR CoDi para pago del pedido', 'nemipay-wordpress'); ?>"
                        />
                        <div class="nemipay-qr-placeholder" id="nemipay-qr-placeholder">
                            <p><?php esc_html_e('La imagen QR no estuvo disponible. Haz clic en "Generar nuevo QR".', 'nemipay-wordpress'); ?></p>
                        </div>
                    <?php endif; ?>
                </div>

                <div class="nemipay-timer-pill" id="nemipay-timer-pill">
                    <span class="nemipay-dot-pulse" aria-hidden="true"></span>
                    <span><?php esc_html_e('Vigencia:', 'nemipay-wordpress'); ?></span>
                    <strong id="nemipay-countdown">--:--</strong>
                </div>

                <?php if ($codiQrId !== '') : ?>
                    <p class="nemipay-qr-ref">
                        <?php esc_html_e('Referencia CoDi (IDC):', 'nemipay-wordpress'); ?>
                        <code id="nemipay-qr-idc"><?php echo esc_html($codiQrId); ?></code>
                    </p>
                <?php endif; ?>
            </div>

            <div class="nemipay-instructions">
                <div class="nemipay-status-banner" id="nemipay-status-banner" aria-live="polite">
                    <span class="nemipay-spinner" id="nemipay-spinner" aria-hidden="true"></span>
                    <span id="nemipay-status-text"><?php esc_html_e('Esperando confirmación del banco...', 'nemipay-wordpress'); ?></span>
                </div>

                <ol class="nemipay-steps-list">
                    <li>
                        <strong><?php esc_html_e('Abre la app de tu banco en México', 'nemipay-wordpress'); ?></strong>
                        <span><?php esc_html_e('Ingresa a la sección CoDi® o Pagar con QR.', 'nemipay-wordpress'); ?></span>
                    </li>
                    <li>
                        <strong><?php esc_html_e('Escanea este código QR', 'nemipay-wordpress'); ?></strong>
                        <span><?php esc_html_e('El importe exacto y el concepto aparecerán cargados automáticamente.', 'nemipay-wordpress'); ?></span>
                    </li>
                    <li>
                        <strong><?php esc_html_e('Autoriza el pago en tu banco', 'nemipay-wordpress'); ?></strong>
                        <span><?php esc_html_e('Tu pedido se confirmará automáticamente en unos segundos sin recargar la página.', 'nemipay-wordpress'); ?></span>
                    </li>
                </ol>

                <div class="nemipay-actions">
                    <button type="button" class="nemipay-btn nemipay-btn-primary" id="nemipay-check-now">
                        <?php esc_html_e('Verificar pago ahora', 'nemipay-wordpress'); ?>
                    </button>
                    <button type="button" class="nemipay-btn nemipay-btn-secondary" id="nemipay-regenerate-qr">
                        <?php esc_html_e('Generar nuevo QR', 'nemipay-wordpress'); ?>
                    </button>
                </div>

                <p class="nemipay-security-note">
                    <?php esc_html_e('Confirmación verificada criptográficamente en servidor vía Pey y Banxico CoDi.', 'nemipay-wordpress'); ?>
                </p>
            </div>
        </div>
    </div>
</div>
