# Reporte de Validación y Auditoría de Seguridad — NemiPay para WooCommerce (`Fase 4`)

Fecha de ejecución: `2026-12-03`  
Entorno AWS verificado: `NemiPaySecurityStack-dev`, `NemiPayDatabaseStack-dev`, `NemiPayApiStack-dev`, `NemiPayObservabilityStack-dev` en `us-east-2` (`https://f0hxiy9wm1.execute-api.us-east-2.amazonaws.com/dev`)

---

## 1. Hallazgo crítico detectado y remediado en Fase 4

### Hallazgo: API Gateway `RequestAuthorizer` no recibe `event["body"]`
- **Causa raíz**: En Amazon API Gateway REST, un `RequestAuthorizer` invoca `AuthorizerFn` únicamente con headers, path, query strings y contexto (`event["body"]` nunca se entrega al authorizer). El cálculo previo usaba `event.get("body") or ""`, lo que hubiera rechazado en producción toda petición `POST`/`PUT` autenticada con cuerpo JSON (`PUT /v1/tenants/me/pey-config`, `POST /v1/tenants/me/charges`, etc.).
- **Remediación aplicada (esquema criptográfico en dos capas)**:
  1. Emisor (`HmacSigner.php` y `backend/src/security/hmac_auth.py::sign_request`) calcula `sha256(raw_body)` y lo envía en `X-NemiPay-Content-Sha256`, firmando `METHOD\nPATH_WITH_QUERY\nTIMESTAMP\nNONCE\nBODY_SHA256`.
  2. `AuthorizerFn` (`authorizer.py`) valida formato SHA-256 hex, verifica firma HMAC con secreto de Secrets Manager, reclama nonce anti-replay en DynamoDB e inyecta `context.tenantId` + `context.contentSha256`.
  3. Los handlers downstream (`http_utils.py::get_authorized_tenant_id`) comparan en tiempo constante `sha256(raw_body) == authorizer["contentSha256"]`, rechazando cualquier alteración posterior del payload con HTTP `401 BODY_HASH_MISMATCH`.

---

## 2. Resultados de pruebas ejecutadas

| Suite / Verificación | Alcance | Resultado observado |
| :--- | :--- | :--- |
| **Backend Python (`pytest`)** | 17 pruebas unitarias y de integración (`moto` DynamoDB/Secrets/SQS + `respx` Pey API) | **`17 passed in 25.78s`** |
| **Infraestructura AWS CDK (`tsc --noEmit` + `jest`)** | Validación de KMS, DynamoDB Single-Table + 3 GSIs, 7 Lambdas Python 3.12, SQS+DLQ, EventBridge, Authorizer TTL=0, IAM mínimo privilegio, CloudWatch | **`7 passed, 7 total`** |
| **Sintaxis JS del plugin (`node --check`)** | `checkout-qr.js`, `blocks-checkout.js`, `admin-app.js` | **`JS_SYNTAX_OK`** (exit `0`) |
| **Empaquetador ZIP (`scripts/build-plugin-zip.ps1`)** | Generación de `dist/nemipay-wordpress.zip` | **`ZIP_CREATED entries=28`** (sin `tests/` ni `phpunit.xml.dist`) |
| **Pruebas E2E en vivo sobre AWS (`scripts/verify-live-aws-e2e.py`)** | 9 pruebas reales contra `https://f0hxiy9wm1.execute-api.us-east-2.amazonaws.com/dev` (registro dual Store A/B, `GET status`, `PUT pey-config` con cuerpo JSON, ataque `BODY_HASH_MISMATCH` → `401`, ataque replay nonce → `403`, aislamiento multitenant, rotación dual de secreto HMAC, webhook forjado → `401`, analytics + audit logs) + limpieza total en DynamoDB/Secrets Manager | **`ALL_LIVE_AWS_E2E_CHECKS_PASSED`** + `CLEANUP_COMPLETE` |

---

## 3. Lista de verificación OWASP / WordPress / Fintech

- **A01 Broken Access Control (Multitenancy)**: `tenant_id` inyectado exclusivamente por el Lambda Authorizer (`requestContext.authorizer.tenantId`). Cualquier `tenantId` en el cuerpo cliente es ignorado; particionado `TENANT#{id}` en DynamoDB.
- **A02 Cryptographic Failures**: `pey_api_key` y `pey_webhook_secret` almacenados únicamente en AWS Secrets Manager cifrado con KMS CMK; secretos locales WP (`client_secret`, `callback_secret`) cifrados con `libsodium` / AES-256-GCM.
- **A03 Injection / XSS**: Sanitización (`sanitize_text_field`, `absint`, `esc_url_raw`) y escape HTML estricto (`esc_html`, `esc_attr`, `escHtml` en JS) sin `innerHTML` sin escapar.
- **A07 Identification & Authentication**: Ventana HMAC ±300 s, nonce atómico anti-replay (`attribute_not_exists(PK)`), nonces WordPress (`wp_rest`) y `current_user_can('manage_woocommerce')` en todas las rutas admin.
- **A08 Software & Data Integrity**: Prohibido confirmar pedidos desde URL de retorno o navegador; confirmación exclusiva tras verificar firma Standard Webhooks (`rawBody`), `webhook-id`, `webhook-timestamp`, moneda `MXN` e importe exacto en centavos (`WC_Order`).
- **A10 SSRF**: `ssrf.py` bloquea HTTP no cifrado, IPs privadas/loopback/link-local/metadata (`169.254.169.254`), DNS rebinding y redirecciones HTTP.

---

## 4. Elementos pendientes dependientes de entorno / credenciales externas

1. **Pruebas PHPUnit (`plugin/nemipay-wordpress/tests/Unit/`)**: las 4 suites (`HmacSignerTest.php`, `SecretVaultTest.php`, `OrderPaymentServiceTest.php`, `AdminRestControllerTest.php`) están implementadas para PHP 8.1+, pendientes de ejecución local porque este host Windows aún no tiene PHP/Composer ni Docker Desktop instalados.
2. **Prueba real con app bancaria CoDi (`$0.01–$0.02 MXN`) contra `https://api.pey.mx`**: una vez que tengas tu API Key de `portal.pey.mx`, puedes ejecutar:
   ```powershell
   $env:PEY_API_KEY = "tu_api_key_pey"
   .\backend\.venv\Scripts\python.exe scripts\test-real-pey-payment.py --amount-cents 1
   ```
   Esto generará un cobro real de `$0.01 MXN`, guardará el QR oficial de Pey en `dist/codi-test-qr.png` para escanearlo desde tu banco y limpiará automáticamente los registros temporales de AWS al concluir.
