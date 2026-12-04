# Modelo de Seguridad Multitenant

## Principios críticos

1. **Aislamiento BYOK estricto por tienda (`tenant_id`)**:
   - Cada instalación WordPress obtiene un `tenant_id` (`tnt_...`), su propio secreto en **AWS Secrets Manager** (`client_secret`, `callback_secret`, `pey_api_key`, `pey_webhook_secret`) cifrado con KMS, y una `webhookUrl` única basada en un token de alta entropía cuyo hash SHA-256 vive en DynamoDB (`GSI1`).
   - El Lambda Authorizer verifica la firma HMAC-SHA256 e inyecta el `tenant_id` autorizado en `requestContext.authorizer.tenantId`. Los handlers ignoran cualquier identificador de tenant que pudiera venir del cliente.

2. **Cero secretos expuestos al navegador o almacenados en plano**:
   - `pey_api_key` y `pey_webhook_secret` **nunca** se guardan en la base de datos de WordPress ni en `wp_localize_script`, HTML o JavaScript del navegador.
   - Los secretos locales de transporte HMAC (`client_secret` y `callback_secret`) se almacenan en WordPress cifrados con `libsodium` (`sodium_crypto_secretbox`) o fallback AES-256-GCM derivados de `wp_salt`.

3. **Autenticación mutua HMAC WP ↔ AWS con anti-replay y binding criptográfico del cuerpo**:
   - Firmado canónico sobre `METHOD\nPATH_WITH_SORTED_QUERY\nTIMESTAMP\nNONCE\nSHA256(BODY)` acompañado del header `X-NemiPay-Content-Sha256`.
   - Verificación en dos capas compatible con AWS API Gateway `RequestAuthorizer` (el Authorizer valida firma, nonce y formato SHA-256 sin ver el payload e inyecta `tenantId` + `contentSha256`; los handlers Lambda verifican `sha256(rawBody) == contentSha256` antes de procesar).
   - Ventana de timestamp estricta (±300 s) y deduplicación atómica de `RequestNonce` en DynamoDB (`attribute_not_exists(PK)`).
   - Rotación de credenciales con soporte dual (`current` y `previous` dentro de ventana de gracia configurable de 1 a 168 h).

4. **Validación Standard Webhooks de Pey**:
   - Verificación HMAC-SHA256 sobre el cuerpo HTTP crudo (`rawBody`) usando el `whsec_` específico del tenant encontrado por token de URL.
   - Verificación de `webhook-id`, `webhook-timestamp` (±300 s) y `webhook-signature` (soporte `v1,...`).
   - Idempotencia en DynamoDB (`WebhookEvent`) e integridad financiera: se valida coincidencia exacta en centavos (`amount_cents`) y `codiQrId` antes de confirmar.

5. **Confirmación de pedidos blindada en WooCommerce**:
   - Nunca se confía en parámetros URL de retorno o peticiones del navegador del comprador para marcar un pedido como pagado.
   - En WooCommerce (`OrderPaymentService`), tanto callbacks push (AWS → WP) como sincronizaciones verifican moneda `MXN`, importe exacto en centavos y `$order->get_id()` antes de llamar `$order->payment_complete()`.

6. **Protección SSRF en callbacks salientes (`wp_callback_client.py`)**:
   - Rechazo de IPs loopback, privadas RFC 1918, link-local y metadatos AWS (`169.254.169.254`), deshabilitando redirecciones (`follow_redirects=False`).

7. **Logs sanitizados**:
   - `Logger.php` en WordPress y `sanitizer.py` en Python enmascaran automáticamente claves, tokens `Bearer`, `whsec_...`, `npcs_...`, `npcb_...` y CLABEs bancarias (`••••5713`).
