# Contratos API — Backend AWS, Pey CoDi y WordPress REST

## 1. Integración oficial con Pey API (`https://api.pey.mx`)

Basado estrictamente en el esquema OpenAPI `2026-10-20` de Pey (`backend/src/integrations/pey_client.py`):

- **Generar QR CoDi (`POST /codi/qr`)**:
  - Headers: `Authorization: Bearer <pey_api_key>`, `Content-Type: application/json`
  - Payload: `{ amount, concept (<= 40 chars), expiration (360..86400), numRef (1..7 digits), generateImage: true, bankAccountId?, metadata? }`
  - Respuesta `201`: `{ id, qrString, qrImage }` (`data:image/png;base64,...` o base64 PNG)
- **Consultar transacciones de un QR (`GET /transaction/codi/qr/{id}`)**:
  - Usado por el reconciliador EventBridge y verificación bajo demanda (`?sync=1`).
- **Consultar salud de API Key (`GET /transaction/api-key`)**:
  - Verificación no destructiva de credenciales Pey en el Asistente y Diagnóstico.
- **Registrar / Consultar cuenta bancaria CLABE**:
  - `POST /bank-account` (`clabe`, `legalName`, `entityType`, `taxId?`, `alias?`, `bankName?`)
  - `GET /bank-account/{id}` (`codiStatus`: `PENDING`, `PROCESSING`, `ACTIVE`, `ERROR`)

---

## 2. Backend Serverless AWS (`NemiPayApiStack-{env}`)

### Rutas públicas / de registro y webhooks

| Método | Ruta | Autenticación | Descripción |
| :--- | :--- | :--- | :--- |
| `POST` | `/v1/tenants/register` | Registro (+ token opcional) | Registra tienda WP y emite `tenantId`, `clientSecret`, `callbackSecret`, `webhookUrl`. |
| `POST` | `/v1/webhooks/pey/{webhook_token}` | Standard Webhooks (`whsec_`) | Recibe eventos `codi.qr.payment_received` y `bank.account.updated`. |

### Rutas privadas por tenant (Lambda Authorizer HMAC WP → AWS)

Headers obligatorios: `X-NemiPay-Tenant-Id`, `X-NemiPay-Timestamp`, `X-NemiPay-Nonce`, `X-NemiPay-Content-Sha256`, `X-NemiPay-Signature`.

| Método | Ruta | Descripción |
| :--- | :--- | :--- |
| `PUT` | `/v1/tenants/me/pey-config` | Actualiza `peyApiKey`, `peyWebhookSecret`, `bankAccountMode`, `checkoutTtlSeconds`. |
| `POST` | `/v1/tenants/me/credentials/rotate` | Rota `clientSecret`, `callbackSecret` o `webhookToken` con ventana de gracia. |
| `GET` | `/v1/tenants/me/status` | Verifica estado de configuración, conectividad real Pey y cuenta bancaria. |
| `POST` | `/v1/tenants/me/bank-accounts` | Registra CLABE de cobro en Pey y la asocia al tenant. |
| `GET` | `/v1/tenants/me/bank-accounts/current` | Devuelve la cuenta registrada (`?sync=1` sincroniza con Pey). |
| `POST` | `/v1/tenants/me/charges` | Crea cobro CoDi único con `Idempotency-Key` y devuelve `qrImage` + `qrString`. |
| `GET` | `/v1/tenants/me/charges` | Lista transacciones del tenant (`status`, `from`, `to`, `q`, `limit`, `cursor`). |
| `GET` | `/v1/tenants/me/charges/{charge_id}` | Detalle de cobro (`?sync=1` consulta Pey con throttling anti-rate-limit). |
| `POST` | `/v1/tenants/me/charges/{charge_id}/cancel` | Cancela un cobro `AWAITING_PAYMENT` tras verificar en Pey que no se pagó. |
| `GET` | `/v1/tenants/me/analytics/summary` | KPIs de día/semana/mes, serie diaria y actividad reciente (`?days=7|14|30`). |
| `GET` | `/v1/tenants/me/diagnostics/audit-logs` | Historial sanitizado de auditoría en DynamoDB (`?limit=50`). |

---

## 3. Endpoints REST en WordPress (`/wp-json/nemipay/v1/*`)

- `POST /webhook/callback`: Receptor HMAC AWS SQS → WordPress (`WebhookCallbackController`).
- `GET /orders/{order_id}/status`: Polling autenticado con `wp_rest` nonce + `order_key` (`OrderStatusController`).
- `POST /orders/{order_id}/regenerate-qr`: Genera nuevo QR si el cobro previo expiró (`OrderStatusController`).
- `GET/POST/PUT /admin/*`: Rutas administrativas del panel SaaS protegidas con `current_user_can('manage_woocommerce')` (`AdminRestController`).
