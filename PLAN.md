# PLAN MAESTRO DE ARQUITECTURA, AUDITORÍA Y DESARROLLO — `nemipay-wordpress`

**Nombre comercial:** NemiPay para WooCommerce  
**Slug del plugin:** `nemipay-wordpress`  
**Competencia:** WordPress Bounty — Hackatón México 2026 (Patrocinado por Pey)  
**Premio del Bounty:** \$60,000 MXN en efectivo + 12 meses gratuitos del plan MAX  
**Fechas críticas verificadas en `pey.build/prizes`:**
- **Cierre de entregas:** 12 de diciembre de 2026
- **Anuncio de ganadores:** 14 de diciembre de 2026
- **Regla de evaluación:** *"Un solo ganador. El premio puede quedar desierto si ningún proyecto cumple los estándares."*

> [!IMPORTANT]
> **Alcance estricto del producto:** Este plugin procesa **pagos individuales de pedidos WooCommerce** por su importe total en MXN mediante códigos QR CoDi generados con la API oficial de Pey.  
> **Explícitamente fuera de alcance:** división de cuentas (split bills), pagos parciales, catálogo/POS móvil, síntesis de voz (TTS) o duplicación de la aplicación Expo.

---

## Tabla de contenido

1. [Auditoría de la arquitectura original de NemiPay](#1-auditoría-de-la-arquitectura-original-de-nemipay)
2. [Resumen técnico completo de la API de Pey (OpenAPI 3.1.1)](#2-resumen-técnico-completo-de-la-api-de-pey-openapi-311)
3. [Lista exacta de endpoints que utilizaremos](#3-lista-exacta-de-endpoints-que-utilizaremos)
4. [Arquitectura propuesta del plugin y backend AWS](#4-arquitectura-propuesta-del-plugin-y-backend-aws)
5. [Diseño multitenant y seguridad (BYOK + Zero-Trust)](#5-diseño-multitenant-y-seguridad-byok--zero-trust)
6. [Modelo de datos DynamoDB (Single-Table Design)](#6-modelo-de-datos-dynamodb-single-table-design)
7. [Diagramas del flujo de pago y estados](#7-diagramas-del-flujo-de-pago-y-estados)
8. [Estructura definitiva de carpetas](#8-estructura-definitiva-de-carpetas)
9. [Plan de desarrollo por fases](#9-plan-de-desarrollo-por-fases)
10. [Plan detallado de pruebas en local y despliegue del backend en AWS](#10-plan-detallado-de-pruebas-en-local-y-despliegue-del-backend-en-aws)
11. [Matriz de cumplimiento de requisitos del WordPress Bounty](#11-matriz-de-cumplimiento-de-requisitos-del-wordpress-bounty)
12. [Riesgos técnicos, mitigaciones y preguntas por confirmar con Pey](#12-riesgos-técnicos-mitigaciones-y-preguntas-por-confirmar-con-pey)

---

## 1. Auditoría de la arquitectura original de NemiPay

Se inspeccionó el repositorio público `https://github.com/abyzay/nemipay` (incluyendo `README.md`, `AGENTS.md`, `src/theme/*`, `supabase/functions/*` y `supabase/migrations/*`).

### 1.1 Resumen de la arquitectura original

| Capa | Tecnología en `abyzay/nemipay` | Rol en la app original |
| :--- | :--- | :--- |
| **Cliente** | Expo / React Native + Expo Router (TypeScript) | POS móvil, teclado de cobro, cuentas compartidas, reportes y aviso por voz (`es-MX`). |
| **Backend** | Supabase Edge Functions (Deno / TypeScript) | `create-charge`, `check-charge`, `cancel-charge`, `create-bill`, `create-share-charge`, `cancel-bill`, `manage-bank-account`, `pey-webhook`, `reconcile-charges`. |
| **Base de datos** | PostgreSQL (Supabase) + RLS + Realtime + `pg_cron` | Tablas `merchants`, `products`, `charges`, `webhook_events`, `merchant_bank_accounts`, `bills`, etc. |
| **Multitenancy** | "Modelo A" (`20261202000010_multitenancy_bank_accounts.sql`) | **Una sola `PEY_API_KEY` y un solo `PEY_WEBHOOK_SECRET` de plataforma** compartidos; cada comercio registra su CLABE vía `POST /bank-account` bajo esa misma API Key. |

### 1.2 Diferencia crítica de multitenancy (Modelo A vs. Modelo BYOK)

El Modelo A del repositorio original comparte una única `PEY_API_KEY` para todos los usuarios. **Ese modelo NO cumple los requisitos de `nemipay-wordpress`**, donde cada tienda WordPress debe operar como un tenant independiente con:
- Su **propia API Key de Pey** (`Authorization: Bearer <tenant_pey_api_key>`).
- Su **propio secreto de webhook** (`whsec_...`) y endpoint de webhook único.
- Su **propia cuenta bancaria** (ya sea la predeterminada vinculada a su API Key en `portal.pey.mx` o una registrada vía `POST /bank-account`).
- Aislamiento criptográfico y lógico completo de credenciales, pedidos, transacciones y logs.

Por ello adoptamos un modelo **BYOK (Bring Your Own Key) Zero-Trust**, almacenando los secretos de cada tienda de forma aislada en **AWS Secrets Manager**.

### 1.3 Lógica y patrones reutilizables conceptualmente (a reimplementar en Python + DynamoDB + PHP)

1. **Máquina de estados estricta de cobros (`apply_charge_transition`)**:
   - Estados: `CREATING` → `AWAITING_PAYMENT` → `CONFIRMED` | `EXPIRED` | `FAILED` | `CANCELLED` | `UNDER_REVIEW`.
   - Transiciones protegidas: nunca confirmar si `amount_cents` recibido difiere del esperado (`AMOUNT_MISMATCH` → `UNDER_REVIEW`), o si `pey_reference` (`codiQrId`) no coincide (`PEY_REFERENCE_MISMATCH` → `UNDER_REVIEW`).
   - Manejo explícito de pago tardío (`EXPIRED` → `CONFIRMED` marcando `paid_after_expiry = true`).
2. **Validación criptográfica de Standard Webhooks (`pey.ts` / `pey-webhook/index.ts`)**:
   - Verificar HMAC-SHA256 sobre el **cuerpo crudo (`raw_body`) sin parsear**.
   - Validar ventana temporal anti-replay de **300 segundos (5 minutos)** en `webhook-timestamp`.
   - Comparación en tiempo constante y deduplicación atómica por `webhook-id`.
3. **Idempotencia en creación de cobros (`create-charge/index.ts`)**:
   - Requerir `Idempotency-Key` (UUID) + `request_hash` (SHA-256 canónico).
   - Mismo `Idempotency-Key` + mismo `request_hash` → retorna el cobro existente (`200`).
   - Mismo `Idempotency-Key` + distinto `request_hash` → `409 IDEMPOTENCY_CONFLICT`.
4. **Reconciliación híbrida en 3 capas**:
   - **Capa 1 (Push):** Webhook firmado de Pey.
   - **Capa 2 (Pull bajo demanda con throttling):** Endpoint de consulta con `minCheckIntervalSeconds = 10` para evitar abusar de la API de Pey (`429 CALL_LIMIT_REACHED`).
   - **Capa 3 (Cron en segundo plano):** Reconciliación periódica (ahora mediante **AWS EventBridge + Lambda**) para cobros atrapados en `CREATING` o `AWAITING_PAYMENT`.
5. **Verificación previa de estado bancario (`resolveMerchantBankAccountForCharge`)**:
   - Cuando el comercio usa una cuenta registrada vía API (`bankAccountId`), validar `codiStatus === 'ACTIVE'` antes de generar cobros; nunca asumir activación automática por tener API Key.
6. **Identidad visual oficial de NemiPay (`src/theme/colors.ts`, `typography.ts`, `radius.ts`)**:
   - Tipografía: `Plus Jakarta Sans` (pesos `400`, `500`, `600`, `700`, `800`) y `tabular-nums` en montos y contadores.
   - Paleta exacta extraída del tema original y alineada con el diseño fintech SaaS:
     - Primary: `#7200D9` (referencia visual `#6500E8`), Light/Accent: `#941EFF` / `#A94BEE`, Dark: `#5600A8`
     - Lavender / Background suave: `#F3E9FF` / `#F5F0FF`, Surface: `#F8F7FB`, White: `#FFFFFF`, Border: `#E8E5EF`
     - Text Primary: `#17152F` (referencia `#17123A`), Text Secondary: `#817B91`
     - Success: `#16A36A` (`#E6F7EF`), Warning: `#F59E0B` (`#FFF7E6`), Error: `#EF4444` (`#FEECEC`)
   - Radios: `14px` inputs, `16px` botones, `18px–20px` tarjetas, `999px` badges/pills.

### 1.4 Brechas detectadas en el código original al contrastar con OpenAPI 3.1.1 de Pey

| Hallazgo en `abyzay/nemipay` | Contrato oficial en `docs.pey.mx/openapi.json` (v2026-10-20) | Corrección aplicada en `nemipay-wordpress` |
| :--- | :--- | :--- |
| `concept` validado hasta 60 caracteres en `schemas.ts`. | `concept` en `POST /codi/qr` tiene **máximo 40 caracteres**. | Truncar/normalizar `concept` en el backend Python a **≤ 40 caracteres** (ej. `"Pedido #1042 - MiTienda"`). |
| `RealPeyAdapter` contemplaba alias legacy `codiQrId`/`qr`. | `POST /codi/qr` devuelve exactamente `{ id, qrString, qrImage? }` (`201`). | Validar estrictamente el esquema real `{ id, qrString, qrImage? }`, manteniendo manejo defensivo claro. |
| `getTransaction` iteraba posibles wrappers (`data`, `items`, `transactions`). | `GET /transaction/codi/qr/{id}` devuelve exactamente `{ items: [...], nextToken: string \| null }`. | Tipar y paginar explícitamente `{ items, nextToken }` según el OpenAPI oficial. |
| No enviaba `numRef`. | `POST /codi/qr` soporta `numRef` (`^[0-9]{1,7}$`). | Derivar `numRef` numérico de 1–7 dígitos a partir del ID del pedido WooCommerce. |
| Asumía 1 pago por QR. | `docs.pey.mx` documenta que **un QR CoDi puede pagarse más de una vez antes de expirar**, generando eventos con distinto `transactionId`. | El primer pago válido confirma el pedido; un segundo `transactionId` pagado sobre el mismo `codiQrId` se registra como `OVERPAYMENT` y agrega una nota administrativa en WooCommerce sin volver a disparar acciones de pago completado. |

---

## 2. Resumen técnico completo de la API de Pey (OpenAPI 3.1.1)

Información verificada directamente contra `https://docs.pey.mx/openapi.json` (OpenAPI `3.1.1`, versión de API `2026-10-20`) y `https://docs.pey.mx`.

### 2.1 Datos generales y autenticación

- **URL base oficial:** `https://api.pey.mx` (Entorno de producción; Pey documenta que aún no hay sandbox separado y recomienda probar directamente en producción con montos de `\$0.01 MXN`).
- **Cuenta bancaria de prueba oficial documentada por Pey** (activación inmediata para pruebas en producción):
  - **CLABE:** `012180015826225713`
  - **Nombre:** `Ramón Orraca Lascurain`
  - **Nota oficial:** Los pagos enviados a esa cuenta no son devueltos; probar únicamente con montos pequeños como `\$0.01 MXN`.
- **Autenticación:** HTTP Bearer Auth (`Authorization: Bearer <API_KEY>`).

### 2.2 Inventario completo del OpenAPI 3.1.1 de Pey (11 rutas)

| Endpoint Pey | Método | Aplica a `nemipay-wordpress` | Justificación |
| :--- | :---: | :---: | :--- |
| `/codi/qr` | `POST` | **Sí** | Genera el QR CoDi dinámico para el pedido WooCommerce. |
| `/transaction/codi/qr/{id}` | `GET` | **Sí** | Consulta pagos recibidos de un QR CoDi específico (20/pág.). |
| `/transaction/{id}` | `GET` | **Sí** | Obtiene detalle completo de una transacción (`trackingKey`, `clabe`, `bankCode`, `amountBreakdown`). |
| `/transaction/api-key` | `GET` | **Sí** | Lista transacciones de la API Key (80/pág.) y sirve como **prueba no destructiva de conectividad/validez de la API Key**. |
| `/bank-account` | `POST` | **Sí (Opcional en Onboarding)** | Permite registrar una CLABE bajo la API Key del comercio. |
| `/bank-account/{id}` | `GET` | **Sí** | Verifica el estado real Banxico (`PENDING`, `PROCESSING`, `ACTIVE`, `ERROR`). |
| `/transaction/bank-account/{id}` | `GET` | **Sí (Diagnóstico/Reconciliación)** | Consulta transacciones pagadas recibidas en un `bankAccountId` (80/pág.). |
| `/codi/pn` | `POST` | No | Notificación Push CoDi (requiere teléfono del pagador; el alcance es QR CoDi en checkout). |
| `/payment-link/create` | `POST` | No | Links de pago alojados de Pey (fuera de alcance del gateway QR CoDi). |
| `/payment-link/update` | `POST` | No | Links de pago alojados de Pey. |
| `/payment-link/{id}` | `GET` | No | Links de pago alojados de Pey. |

### 2.3 Contratos exactos de los endpoints clave

#### A. `POST /codi/qr` (Crear QR CoDi)
- **Request Body (`application/json`):**
  - `amount` (`number`, **requerido**, `minimum: 0`): monto en MXN. En WooCommerce siempre será `> 0` (exactamente el total del pedido).
  - `concept` (`string`, opcional): concepto mostrado en la app bancaria. **Máximo 40 caracteres**.
  - `expiration` (`integer`, opcional, default `0`): segundos hasta expirar. `0` = sin expiración; si es `> 0`, **mínimo `360` segundos (6 minutos)**.
  - `numRef` (`string`, opcional, patrón `^[0-9]{1,7}$`, default `"0"`): referencia numérica de 1 a 7 dígitos.
  - `generateImage` (`boolean`, opcional, default `false`): si `true`, retorna `qrImage` en base64 PNG; Pey recomienda `false` y renderizar `qrString` en cliente para menor latencia.
  - `bankAccountId` (`string`, opcional): ULID de cuenta bancaria registrada con `POST /bank-account` y estado `codiStatus: ACTIVE`. Si se omite, liquida a la cuenta CoDi vinculada por defecto a la API Key en `portal.pey.mx`.
  - `metadata` (`object`, opcional): hasta **50 pares**, claves `≤ 40` chars, valores escalares (`string | number | boolean | null`) `≤ 500` chars (sin objetos anidados ni arreglos). Pey los almacena como strings y los devuelve en `metadata.externalMetadata`.
- **Response `201 Created`:**
  ```json
  {
    "id": "35f8361d2b",
    "qrString": "{\"TYP\":20,...}",
    "qrImage": null
  }
  ```
- **Errores documentados:**
  - `400`: `INVALID_REQUEST`, `PEY_CONSISTENCY_ERROR` (`Missing bankAccountId in API key`), `INVALID_STATE` (`API key does not have CoDi enabled`), `INVALID_AMOUNT`, `INVALID_PARAMETER`.
  - `429`: `CALL_LIMIT_REACHED`.
  - `500`: `INTERNAL_SERVER_ERROR`.
  - `503`: `SERVICE_UNAVAILABLE`, `FLAGS_UNAVAILABLE`.

#### B. `GET /transaction/codi/qr/{id}` y `GET /transaction/{id}` y `GET /transaction/api-key`
- `GET /transaction/codi/qr/{id}`: path `id` = IDC del QR (`codiQrId`), query opcional `nextToken`. Devuelve `200 { items: [...], nextToken }` (hasta 20 ítems) o `404 NOT_FOUND` si no existe o pertenece a otra API Key.
- `GET /transaction/{id}`: path `id` = ULID de transacción. Devuelve `status: "PENDING" | "PAID"`, `amount`, `amountBreakdown { base, tip, fee }`, `currency`, `paymentMethod: "CARD" | "CODI"`, `payableType: "PAYMENT_LINK" | "API_CODI_QR" | "API_CODI_PN"`, `payableId`, `description`, `applicationFee`, `dateCreated`, `datePaid`, `metadata { clabe, bankCode, accountType, description, trackingKey, externalMetadata }`.
- `GET /transaction/api-key`: query opcional `nextToken`. Devuelve hasta 80 transacciones recibidas por la API Key del header `Authorization`.

#### C. `POST /bank-account` y `GET /bank-account/{id}`
- `POST /bank-account`: requiere `alias` (1–255), `name` (1–255), `clabe` (`^[0-9]{18}$`), `entity` (`"BUSINESS" | "PERSON"`), opcional `taxId` (RFC 12–13 chars). Devuelve `200 { id, codiStatus: "PENDING" }`. Alta con Banxico tarda hasta **5 días hábiles**.
- `GET /bank-account/{id}`: devuelve `id`, `alias`, `name`, `clabe`, `entity`, `taxId?`, `codiStatus` (`PENDING | PROCESSING | ACTIVE | ERROR`), `errorMessage?`, `dateCreated`. Solo `ACTIVE` puede recibir pagos.

### 2.4 Especificación oficial de Webhooks (Standard Webhooks)

- **Configuración:** Se realiza en `portal.pey.mx` → **Desarrollador** → ícono de engrane de la API Key. **Cada API Key admite exactamente 1 URL de webhook**, y provee un secreto `whsec_...` (rotable desde el portal). No existe API pública de Pey para crear webhooks programáticamente.
- **Firma y Headers:** Estándar **Standard Webhooks** (`standardwebhooks` en Python):
  - `webhook-id` (clave de idempotencia)
  - `webhook-timestamp` (epoch segundos)
  - `webhook-signature` (`v1,<base64>` HMAC-SHA256 sobre `"{webhook_id}.{webhook_timestamp}.{raw_body}"`)
- **Eventos relevantes:**
  1. `codi.qr.payment_received`:
     - Campos: `type`, `amount` (MXN), `apiKeyId`, `bankAccountId?`, `codiQrId`, `concept`, `datePaid` (Unix s), `numRef`, `transactionId` (ULID), `metadata` (`clabe`, `bankCode`, `accountType`, `description`, `trackingKey`, `externalMetadata`).
  2. `bank.account.updated`:
     - Campos: `type`, `bankAccountId`, `name`, `ownerType` (`"API_KEY"`), `ownerId`, `taxId?`, `codiStatus` (`"ACTIVE"`), `clabe`, `entity`.
     - **Nota oficial:** Solo se dispara al pasar a `ACTIVE`. Estados `PENDING`, `PROCESSING` y `ERROR` se consultan vía `GET /bank-account/{id}`.

---

## 3. Lista exacta de endpoints que utilizaremos

### 3.1 Endpoints externos de Pey (`https://api.pey.mx`)

| Método | Ruta | Uso en `nemipay-wordpress` |
| :--- | :--- | :--- |
| `POST` | `/codi/qr` | Generar QR CoDi para un pedido WooCommerce (`amount`, `concept` ≤40, `expiration`, `numRef`, `generateImage: false`, `bankAccountId?`, `metadata`). |
| `GET` | `/transaction/codi/qr/{id}` | Reconciliación bajo demanda (`check-charge`) y cron (`reconcile_handler`). |
| `GET` | `/transaction/{id}` | Enriquecimiento de detalle (`trackingKey`, `amountBreakdown`, `clabe` pagador) cuando sea requerido. |
| `GET` | `/transaction/api-key` | Verificación no destructiva de validez de la API Key y conectividad en el Asistente/Herramientas. |
| `POST` | `/bank-account` | Registro opcional de cuenta CLABE desde el Asistente/Configuración. |
| `GET` | `/bank-account/{id}` | Consulta real de `codiStatus` (`PENDING`/`PROCESSING`/`ACTIVE`/`ERROR`). |
| `GET` | `/transaction/bank-account/{id}` | Verificación cruzada en herramientas de diagnóstico si el comercio usa `bankAccountId`. |

### 3.2 Endpoints del Backend AWS (API Gateway REST + Lambda Python)

| Método | Ruta | Auth | Propósito |
| :--- | :--- | :--- | :--- |
| `POST` | `/v1/tenants/register` | Bootstrap token / Rate-limited + firma de instalación | Registra una tienda WordPress nueva; crea `tenant_id`, secreto en Secrets Manager, `webhook_token` opaco y credenciales HMAC (`client_secret`, `callback_secret`). |
| `PUT` | `/v1/tenants/me/pey-config` | HMAC Authorizer | Guarda/actualiza `pey_api_key`, `pey_webhook_secret`, `bank_account_mode`, `site_url`, `checkout_ttl_seconds`. Nunca retorna secretos en la respuesta. |
| `POST` | `/v1/tenants/me/credentials/rotate` | HMAC Authorizer | Rota `wp_client_secret` y/o `wp_callback_secret` (con periodo de gracia dual de 24 h) o rota el `webhook_token` de la URL pública. |
| `GET` | `/v1/tenants/me/status` | HMAC Authorizer | Diagnóstico real: prueba `GET /transaction/api-key` en Pey, verifica `codiStatus` vía `GET /bank-account/{id}` si aplica, reporta presencia de `pey_webhook_secret` y último webhook recibido. |
| `POST` | `/v1/tenants/me/bank-accounts` | HMAC Authorizer | Registra cuenta CLABE en Pey (`POST /bank-account`) y persiste metadatos en DynamoDB. |
| `GET` | `/v1/tenants/me/bank-accounts/current` | HMAC Authorizer | Lee estado de cuenta bancaria; con `?sync=1` consulta en vivo `GET /bank-account/{id}`. |
| `POST` | `/v1/tenants/me/charges` | HMAC Authorizer + `Idempotency-Key` | Valida pedido/importe, verifica cuenta activa si aplica, llama a Pey `POST /codi/qr` y retorna `{ chargeId, codiQrId, qrString, expiresAt, status }`. |
| `GET` | `/v1/tenants/me/charges` | HMAC Authorizer | Listado paginado de transacciones del tenant con filtros (`status`, `from`, `to`, `q` por pedido/referencia/`codiQrId`). |
| `GET` | `/v1/tenants/me/charges/{charge_id}` | HMAC Authorizer | Detalle de transacción; con `?sync=1` (throttled ≥10 s) consulta Pey `GET /transaction/codi/qr/{id}` y reconcilia. |
| `POST` | `/v1/tenants/me/charges/{charge_id}/cancel` | HMAC Authorizer | Cancela un cobro `AWAITING_PAYMENT` (verificando antes en Pey que no haya sido pagado). |
| `GET` | `/v1/tenants/me/analytics/summary` | HMAC Authorizer | Métricas preagregadas: ventas del día, semana, mes, conteos (`CONFIRMED`, `PENDING`, `FAILED`/`EXPIRED`), serie diaria para gráfica y actividad reciente. |
| `GET` | `/v1/tenants/me/diagnostics/audit-logs` | HMAC Authorizer | Registro de auditoría y estado de entregas webhook/callback del propio tenant (sin datos sensibles). |
| `POST` | `/v1/webhooks/pey/{webhook_token}` | Standard Webhooks (`whsec_*` del tenant) | Receptor público de webhooks de Pey. Resuelve `tenant_id` desde `webhook_token`, verifica firma sobre `rawBody`, aplica idempotencia, valida monto/referencia y encola callback a WooCommerce vía SQS. |

### 3.3 Endpoints REST del Plugin WordPress (`/wp-json/nemipay/v1/...`)

| Método | Ruta WP REST | Auth | Propósito |
| :--- | :--- | :--- | :--- |
| `POST` | `/wp-json/nemipay/v1/webhook/callback` | Firma HMAC (`X-NemiPay-Callback-Signature`) + timestamp + nonce | Recibe confirmación desde AWS SQS Dispatcher; valida `order_id`, moneda `MXN` e importe exacto contra `WC_Order`, y ejecuta `$order->payment_complete()`. |
| `GET` | `/wp-json/nemipay/v1/orders/{order_id}/status` | `order_key` válido + WP Nonce | Consultado por el checkout QR (polling cada 4 s). Si el pedido sigue `pending`, el servidor PHP consulta de forma segura a AWS (`GET /v1/tenants/me/charges/{id}?sync=1`) y actualiza el pedido si ya está `CONFIRMED` en backend. |
| `GET/POST` | `/wp-json/nemipay/v1/admin/overview` | `manage_woocommerce` + WP REST Nonce | Datos del panel **Resumen** (consumidos desde PHP/AJAX hacia AWS). |
| `GET` | `/wp-json/nemipay/v1/admin/transactions` | `manage_woocommerce` + WP REST Nonce | Datos paginados y filtros del panel **Transacciones** + detalle modal. |
| `GET/POST` | `/wp-json/nemipay/v1/admin/settings` | `manage_woocommerce` + WP REST Nonce | Gestión de configuración y **Asistente de 6 pasos** (guarda credenciales en AWS Secrets Manager vía servidor PHP). |
| `POST` | `/wp-json/nemipay/v1/admin/tools/{action}` | `manage_woocommerce` + WP REST Nonce | Acciones de **Herramientas** (`test-connection`, `verify-webhook`, `check-config`, `rotate-credentials`, `diagnostics`, `logs`). |

---

## 4. Arquitectura propuesta del plugin y backend AWS

### 4.1 Diagrama de arquitectura general

```mermaid
flowchart TB
    subgraph WP["WordPress + WooCommerce (Tienda del Comercio)"]
        Checkout["Checkout Blocks y Clásico (QR client-side + Polling)"]
        Gateway["WC_Gateway_NemiPay (HPOS CRUD + REST API)"]
        AdminUI["Panel SaaS NemiPay + Asistente 6 pasos"]
        LocalDB[("wp_options cifrado + wc_orders HPOS")]
        Checkout --> Gateway
        AdminUI --> Gateway
        Gateway <--> LocalDB
    end

    subgraph AWS["Infraestructura AWS (100% AWS CDK)"]
        APIGW["AWS API Gateway REST (Throttling + TLS + Access Logs)"]
        AuthLambda["Lambda Authorizer (Python 3.12 - HMAC + Anti-Replay)"]
        ApiLambdas["Lambdas API Python 3.12 (Tenants, Charges, Analytics)"]
        WebhookLambda["Lambda Webhook Receiver (Python 3.12 - Standard Webhooks)"]
        ReconcileLambda["Lambda Reconciler (Python 3.12)"]
        DispatcherLambda["Lambda WP Callback Dispatcher (Python 3.12 + Anti-SSRF)"]
        EB["EventBridge Rule (Cada 5 min)"]
        SQS["SQS Callback Queue + DLQ"]
        DDB[("DynamoDB Single-Table + KMS + PITR")]
        SM["AWS Secrets Manager (1 Secreto KMS por Tenant)"]
        CW["CloudWatch Logs + Alarms"]

        APIGW --> AuthLambda
        APIGW --> ApiLambdas
        APIGW --> WebhookLambda
        ApiLambdas <--> DDB
        ApiLambdas <--> SM
        WebhookLambda <--> DDB
        WebhookLambda <--> SM
        WebhookLambda --> SQS
        SQS --> DispatcherLambda
        DispatcherLambda <--> DDB
        DispatcherLambda <--> SM
        EB --> ReconcileLambda
        ReconcileLambda <--> DDB
        ReconcileLambda <--> SM
        ReconcileLambda --> SQS
        ApiLambdas --> CW
        WebhookLambda --> CW
        DispatcherLambda --> CW
    end

    PEY["Pey CoDi API (https://api.pey.mx)"]

    Gateway -- "HTTPS + Firma HMAC WP->AWS" --> APIGW
    DispatcherLambda -- "HTTPS + Firma HMAC AWS->WP" --> Gateway
    ApiLambdas -- "HTTPS + Bearer API Key del Tenant" --> PEY
    ReconcileLambda -- "HTTPS + Bearer API Key del Tenant" --> PEY
    PEY -- "HTTPS + Standard Webhooks" --> APIGW
```

### 4.2 Diseño del Backend AWS (CDK + Python 3.12 + Lambda + API Gateway + DynamoDB)

1. **AWS CDK (TypeScript en `infrastructure/`, empaquetando Lambdas Python 3.12):**
   - `DatabaseStack`: Tabla DynamoDB `nemipay-core-{env}` (`PAY_PER_REQUEST`, PITR activo, TTL `ttl_epoch`, cifrado KMS, 3 GSIs).
   - `SecurityStack`: Llave KMS dedicada (`alias/nemipay-{env}`), políticas IAM con menor privilegio (patrón de prefijo `arn:aws:secretsmanager:*:*:secret:nemipay/{env}/tenants/*` para las Lambdas).
   - `ApiStack`: API Gateway REST (`v1`), Lambda Authorizer con caché `TTL=0` (porque valida firma por request + nonce anti-replay), funciones Lambda Python 3.12 (con `aws-lambda-powertools`, `pydantic>=2`, `httpx`, `standardwebhooks`, `boto3`), SQS + DLQ (5 reintentos + retención 14 días en DLQ), EventBridge Scheduler cada 5 minutos.
   - `ObservabilityStack`: Grupos de logs CloudWatch con retención de 30 días, métricas personalizadas y alarmas (errores 5xx > 0, mensajes en DLQ > 0, picos de firmas inválidas `401`).

2. **Decisión de API Gateway REST v1 vs HTTP API v2:**
   - Se elige **API Gateway REST API (v1)** por soporte nativo maduro de **Lambda Request Authorizer**, **Request Validators**, **Throttling por método/etapa**, **Usage Plans** y compatibilidad directa con el ejemplo oficial de Pey y AWS WAF si el comercio desea activarlo.

### 4.3 Diseño del Plugin WordPress (`nemipay-wordpress`, PHP 8.1+ OOP)

- **Autoloader PSR-4 propio** (`NemiPay\WooCommerce\...`) dentro de `includes/Autoloader.php`: el ZIP instalable no requiere que el servidor del usuario ejecute `composer install`.
- **Compatibilidad total con WooCommerce moderno:**
  - Declaración explícita de **HPOS** (`custom_order_tables`) y **Cart & Checkout Blocks** (`cart_checkout_blocks`) en `before_woocommerce_init`.
  - Uso exclusivo de métodos CRUD de `WC_Order` (`$order->get_meta()`, `$order->update_meta_data()`, `$order->save()`), **cero** `get_post_meta`/`update_post_meta` directos.
  - Implementación dual: **Checkout Clásico** (`WC_Payment_Gateway`) y **Checkout Blocks** (`Automattic\WooCommerce\Blocks\Payments\Integrations\AbstractPaymentMethodType` + bundle JS compilado con `@wordpress/scripts`).
- **Checkout QR & UX:**
  - En `order-pay` / página de espera QR (o modal/pantalla dedicada tras `process_payment`), se renderiza el QR **localmente en el navegador** a partir de `qrString` usando librería QR JS empaquetada dentro del plugin (sin llamadas a APIs externas de imágenes ni CDNs).
  - Cuenta regresiva en tiempo real, botón "Copiar datos" / instrucciones en español, estado accesible `aria-live`, y **polling seguro** cada 4 s hacia `/wp-json/nemipay/v1/orders/{order_id}/status` que redirige a la página de pedido recibido únicamente cuando el backend confirma `CONFIRMED` en `WC_Order`.
- **Seguridad en WordPress:**
  - Cifrado de secretos de transporte (`wp_client_secret`, `wp_callback_secret`) en `wp_options` usando `sodium_crypto_secretbox` (con fallback `openssl_encrypt` AES-256-GCM) y llave derivada de `wp_salt('auth')` + `wp_salt('secure_auth')`.
  - La `pey_api_key` y `pey_webhook_secret` introducidas en el Asistente/Configuración se envían inmediatamente por HTTPS servidor-a-servidor a AWS Secrets Manager y **NO se almacenan en la base de datos de WordPress**.
  - Validación estricta de `current_user_can('manage_woocommerce')`, `wp_verify_nonce` / `X-WP-Nonce`, sanitización de entradas (`sanitize_text_field`, `esc_url_raw`, `absint`) y escape de salidas (`esc_html`, `esc_attr`, `esc_url`).
  - Internacionalización lista (`load_plugin_textdomain`, dominio `nemipay-wordpress`, archivo `.pot` base en `languages/`).
- **Panel Administrativo SaaS de NemiPay (Identidad visual fiel a NemiPay móvil):**
  - Menú superior `NemiPay` con subpáginas: **Resumen**, **Transacciones**, **Configuración**, **Herramientas**, y **Asistente de configuración**.
  - CSS encapsulado bajo `.nemipay-app` para ofrecer una experiencia SaaS limpia (tarjetas blancas redondeadas `18px`, acento morado `#7200D9` / `#6500E8`, fondo lavanda `#F5F0FF`, tipografía `Plus Jakarta Sans`, íconos Lucide SVG inline, gráfica de ventas SVG interactiva) sin alterar el resto del wp-admin.

---

## 5. Diseño multitenant y seguridad (BYOK + Zero-Trust)

### 5.1 Garantías de aislamiento entre tiendas (Tienda A vs. Tienda B)

| Regla de Seguridad | Implementación Técnica Exacta |
| :--- | :--- |
| **1. Identificador único por instalación** | AWS genera `tenant_id` (UUIDv4/ULID) en `POST /v1/tenants/register` y `webhook_token` aleatorio criptográfico (256 bits). |
| **2. Cero compartición de credenciales Pey** | Cada `tenant_id` posee su propio secreto en AWS Secrets Manager: `nemipay/{env}/tenants/{tenant_id}` cifrado con KMS. |
| **3. Prohibido confiar en `tenant_id` del cliente** | El **Lambda Authorizer** autentica la firma HMAC-SHA256 y pasa `principalId = tenant_id` en `requestContext.authorizer.tenantId`. Los handlers leen **exclusivamente** ese contexto autorizado; cualquier `tenant_id` enviado en query/body es ignorado o rechazado. |
| **4. Aislamiento de datos en DynamoDB** | Toda entidad operativa usa `PK = TENANT#{tenant_id}` (o `TENANT#{tenant_id}#...`). Ninguna consulta de negocio opera sin el prefijo `TENANT#{authorized_tenant_id}`. |
| **5. Cero exposición en navegador / JS** | Ni `pey_api_key`, ni `pey_webhook_secret`, ni `wp_client_secret`, ni `wp_callback_secret` se imprimen en HTML, REST público ni `wp_localize_script`. |
| **6. Verificación de webhooks por tenant** | La URL de webhook incluye un `webhook_token` opaco único por tienda (`/v1/webhooks/pey/{webhook_token}`). El receptor resuelve el `tenant_id` vía `GSI1` (`WEBHOOK_TOKEN#{sha256(token)}`), carga el `pey_webhook_secret` de ese tenant en Secrets Manager y valida Standard Webhooks. Además valida que el `codiQrId` / `bankAccountId` pertenezca al mismo `tenant_id`. |
| **7. Rotación de credenciales sin downtime** | `POST /v1/tenants/me/credentials/rotate` genera nuevos `wp_client_secret` / `wp_callback_secret`, mueve el anterior a `*_previous` con `previous_expires_at = now + 24h`, y permite transición atómica en WordPress. También permite actualizar `pey_api_key` / `pey_webhook_secret` y rotar `webhook_token`. |
| **8. Protección SSRF en callbacks AWS → WP** | Antes de ejecutar `POST` hacia `site_url`, `wp_callback_dispatcher` valida esquema (`https://` obligatorio en prod), resuelve DNS, bloquea IPs privadas/reservadas (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `127.0.0.0/8`, `169.254.0.0/16`, `::1`, `fc00::/7`, `fe80::/10`), deshabilita redirecciones (`follow_redirects=False`) y fija timeout de 8 s. |
| **9. Integridad de importe y pedido** | El importe enviado a `POST /v1/tenants/me/charges` lo calcula el servidor PHP directamente desde `$order->get_total()` y `$order->get_currency() === 'MXN'`, nunca desde `$_POST` del navegador. Al confirmar, AWS verifica `webhook.amount == charge.amount_cents` y WordPress vuelve a verificar `callback.amount_cents == order_total_cents` antes de `$order->payment_complete()`. |
| **10. Auditoría completa sin secretos** | Toda operación crítica (registro, cambio de API Key, rotación, registro CLABE, creación/cancelación/confirmación de cobro, mismatch de monto, fallos de firma) escribe un registro inmutable en `AUDIT_LOG` y CloudWatch con enmascaramiento de tokens/CLABE (`••••1234`). |

### 5.2 Protocolo de firma HMAC (WP ↔ AWS)

Para cada petición autenticada (tanto WP → AWS como AWS → WP):
- **Headers:**
  - `X-NemiPay-Tenant-Id`: `<tenant_id>`
  - `X-NemiPay-Timestamp`: `<epoch_seconds>`
  - `X-NemiPay-Nonce`: `<uuid_v4>`
  - `X-NemiPay-Signature`: `v1=<hex(hmac_sha256(secret, canonical_string))>`
- **Cadena canónica:**
  `"{METHOD}\n{PATH_WITH_QUERY}\n{TIMESTAMP}\n{NONCE}\n{SHA256_HEX(RAW_BODY)}"`
- **Validaciones:**
  1. `|now - timestamp| <= 300` segundos.
  2. `PutItem` condicional de `REQUEST_NONCE` en DynamoDB con `attribute_not_exists(PK)` y TTL de 10 minutos (rechaza replay inmediatamente).
  3. Comparación en tiempo constante (`hmac.compare_digest` / `hash_equals`) contra `secret_current` (o `secret_previous` si no ha expirado).

---

## 6. Modelo de datos DynamoDB (Single-Table Design)

- **Nombre de tabla:** `nemipay-core-{env}`
- **Modo de capacidad:** `PAY_PER_REQUEST` (On-Demand)
- **Seguridad y resiliencia:** Cifrado en reposo KMS, Point-in-Time Recovery (PITR) habilitado, TTL en atributo `ttl_epoch`.

### 6.1 Índices Secundarios Globales (GSIs)

| Índice | Partition Key | Sort Key | Proyección | Uso principal |
| :--- | :--- | :--- | :--- | :--- |
| **Tabla Base** | `PK` (S) | `SK` (S) | — | Consultas directas por `tenant_id`, idempotencia, webhooks, nonces, métricas y auditoría. |
| **GSI1** | `GSI1PK` (S) | `GSI1SK` (S) | `ALL` | Lookup inverso: `WEBHOOK_TOKEN#{sha256}`, `PEY_QR#{codi_qr_id}`, `BANK_ACCOUNT#{pey_bank_account_id}`. |
| **GSI2** | `GSI2PK` (S) | `GSI2SK` (S) | `ALL` | Cola de reconciliación: `STATUS#{status}` ordenado por `EXPIRES#{expires_at}#{charge_id}` (sin `Scan`). |
| **GSI3** | `GSI3PK` (S) | `GSI3SK` (S) | `ALL` | Consultas del panel WP: por pedido (`TENANT#{t}#ORDER#{order_id}`) o por estado (`TENANT#{t}#STATUS#{status}`) ordenado por fecha. |

### 6.2 Catálogo de entidades en `nemipay-core-{env}`

| Entidad | `PK` | `SK` | Atributos clave |
| :--- | :--- | :--- | :--- |
| **TenantProfile** | `TENANT#{tenant_id}` | `PROFILE` | `site_url`, `store_name`, `secret_arn`, `webhook_token_hash`, `bank_account_mode` (`api_key_default` \| `registered_bank_account`), `active_pey_bank_account_id`, `checkout_ttl_seconds`, `pey_api_key_configured`, `pey_webhook_secret_configured`, `last_webhook_at`, `created_at`, `updated_at`, `GSI1PK=WEBHOOK_TOKEN#{webhook_token_hash}`, `GSI1SK=TENANT#{tenant_id}` |
| **BankAccount** | `TENANT#{tenant_id}` | `BANK_ACCOUNT#{pey_ba_id}` | `pey_bank_account_id`, `alias`, `legal_name`, `clabe_last4`, `entity`, `codi_status` (`PENDING`\|`PROCESSING`\|`ACTIVE`\|`ERROR`), `error_message`, `registered_at`, `activated_at`, `updated_at`, `GSI1PK=BANK_ACCOUNT#{pey_ba_id}`, `GSI1SK=TENANT#{tenant_id}` |
| **Charge** | `TENANT#{tenant_id}` | `CHARGE#{charge_id}` | `charge_id`, `tenant_id`, `wc_order_id`, `wc_order_number`, `wc_order_key_hash`, `amount_cents`, `currency` (`"MXN"`), `concept`, `num_ref`, `status`, `idempotency_key`, `request_hash`, `pey_codi_qr_id`, `pey_transaction_id`, `pey_tracking_key`, `qr_string`, `expires_at`, `paid_at`, `paid_after_expiry`, `failure_reason`, `overpayment_count`, `last_checked_at`, `wp_callback_status`, `created_at`, `updated_at`, `GSI1PK=PEY_QR#{pey_codi_qr_id}`, `GSI1SK=TENANT#{tenant_id}#CHARGE#{charge_id}`, `GSI2PK=STATUS#{status}`, `GSI2SK=EXPIRES#{expires_at}#{charge_id}`, `GSI3PK=TENANT#{tenant_id}#STATUS#{status}`, `GSI3SK=CREATED#{created_at}#{charge_id}` |
| **OrderIndex** | `TENANT#{tenant_id}` | `ORDER#{wc_order_id}#CHARGE#{charge_id}` | `charge_id`, `status`, `amount_cents`, `created_at` (permite listar todos los intentos de cobro de un pedido WooCommerce). |
| **IdempotencyLock** | `TENANT#{tenant_id}#IDEMP#{key}` | `LOCK` | `charge_id`, `request_hash`, `ttl_epoch` (+48 h). Creado atómicamente con `attribute_not_exists(PK)`. |
| **WebhookEvent** | `TENANT#{tenant_id}#WH#{webhook_id}` | `EVENT` | `webhook_id`, `event_type`, `pey_transaction_id`, `charge_id`, `processing_status`, `received_at`, `processed_at`, `error`, `ttl_epoch` (+90 d). |
| **RequestNonce** | `TENANT#{tenant_id}#NONCE#{nonce}` | `NONCE` | `ttl_epoch` (+600 s). Evita replay de peticiones firmadas WP↔AWS. |
| **RateLimit** | `TENANT#{tenant_id}#RL#{action}#{bucket}` | `COUNTER` | `count`, `ttl_epoch` (+120 s). |
| **DailyMetric** | `TENANT#{tenant_id}#METRICS` | `DAY#{YYYY-MM-DD}` | `confirmed_count`, `confirmed_cents`, `pending_count`, `failed_count`, `expired_count` (actualizado atómicamente vía `UpdateItem ADD`). |
| **AuditLog** | `TENANT#{tenant_id}#AUDIT` | `{iso_ts}#{ulid}` | `actor`, `action`, `target_id`, `result`, `details_sanitized`, `ttl_epoch` (+365 d). |

### 6.3 Integridad de transiciones con `ConditionExpression`

Toda transición de `Charge` usa `UpdateItem` condicional sobre `status IN :allowed_from`:
- `CREATING` → `AWAITING_PAYMENT` (solo si `status = CREATING`)
- `CREATING` → `FAILED` (solo si `status = CREATING`)
- `AWAITING_PAYMENT | EXPIRED | CANCELLED` → `CONFIRMED` (solo si `status IN (...)`, garantizando que dos ejecuciones paralelas —ej. webhook + reconciliación— jamás confirmen dos veces ni incrementen `DailyMetric` duplicado).
- `AWAITING_PAYMENT` → `EXPIRED` (solo si `status = AWAITING_PAYMENT`)
- `AWAITING_PAYMENT` → `CANCELLED` (solo si `status = AWAITING_PAYMENT`)
- `AWAITING_PAYMENT | EXPIRED | CANCELLED` → `UNDER_REVIEW` (cuando `amount_cents` o `codiQrId` no coinciden).

---

## 7. Diagramas del flujo de pago y estados

### 7.1 Diagrama de secuencia del checkout y confirmación

```mermaid
sequenceDiagram
    autonumber
    actor C as Cliente
    participant WC as WooCommerce + Plugin NemiPay
    participant APIGW as AWS API Gateway + Authorizer
    participant L as AWS Lambda Python + DDB + Secrets
    participant PEY as Pey API (api.pey.mx)
    participant SQS as AWS SQS + Callback Dispatcher

    C->>WC: Confirma checkout seleccionando NemiPay
    WC->>WC: Crea WC_Order (pending) y lee total real del servidor
    WC->>APIGW: POST /v1/tenants/me/charges (HMAC + Idempotency-Key)
    APIGW->>L: Autoriza tenant_id verificado y valida payload
    L->>L: Verifica monto > 0, cuenta ACTIVE (si aplica) e idempotencia
    L->>PEY: POST /codi/qr (Bearer pey_api_key del tenant)
    PEY-->>L: 201 Created {id: codiQrId, qrString}
    L->>L: Guarda Charge (AWAITING_PAYMENT) en DynamoDB
    L-->>WC: 201 {chargeId, codiQrId, qrString, expiresAt}
    WC-->>C: Renderiza QR CoDi localmente en navegador + inicia polling

    C->>PEY: Escanea QR en app bancaria y aprueba pago CoDi
    PEY->>APIGW: POST /v1/webhooks/pey/{webhook_token} (Standard Webhooks)
    APIGW->>L: Invoca pey_webhook_handler
    L->>L: Valida firma HMAC con whsec del tenant + replay + idempotencia webhook-id
    L->>L: Verifica amount_cents == charge.amount_cents y codiQrId
    L->>L: Transición atómica -> CONFIRMED en DynamoDB + DailyMetric
    L->>SQS: Encola evento de confirmación para la tienda
    L-->>PEY: 200 OK

    SQS->>WC: POST /wp-json/nemipay/v1/webhook/callback (HMAC AWS->WP)
    WC->>WC: Verifica firma HMAC + order_id + importe == WC_Order.total
    WC->>WC: $order->payment_complete(transactionId) + hooks WooCommerce
    WC-->>SQS: 200 OK

    C->>WC: Polling GET /wp-json/nemipay/v1/orders/{id}/status
    WC-->>C: {status: "paid", redirectUrl: order_received_url}
```

### 7.2 Diagrama de estados de un cobro (`Charge`)

```mermaid
stateDiagram-v2
    [*] --> CREATING: POST /v1/tenants/me/charges
    CREATING --> AWAITING_PAYMENT: Pey 201 {id, qrString}
    CREATING --> FAILED: Error 4xx no reintentable o timeout reconciliado
    AWAITING_PAYMENT --> CONFIRMED: Webhook o reconciliación con monto exacto
    AWAITING_PAYMENT --> EXPIRED: Supera expires_at + 30s gracia
    AWAITING_PAYMENT --> CANCELLED: Cancelación explícita antes de pago
    AWAITING_PAYMENT --> UNDER_REVIEW: Monto o codiQrId no coincide
    EXPIRED --> CONFIRMED: Pago tardío verificado (paid_after_expiry = true)
    CANCELLED --> CONFIRMED: Pago en tránsito verificado
    EXPIRED --> UNDER_REVIEW: Pago tardío con monto inconsistente
    CONFIRMED --> CONFIRMED: Segundo pago en mismo QR (registra OVERPAYMENT + alerta)
```

---

## 8. Estructura definitiva de carpetas

```text
nemipay-wordpress/
├── README.md
├── PLAN.md
├── .gitignore
├── docker/
│   ├── docker-compose.yml              # WordPress + MariaDB + WP-CLI + DynamoDB Local + Mailpit
│   └── wp-cli/
│       └── init-woocommerce.sh         # Instala WooCommerce, habilita HPOS, moneda MXN y productos $0.01/$0.02
├── infrastructure/                     # AWS CDK (TypeScript) que despliega toda la infra + Python Lambdas
│   ├── package.json
│   ├── tsconfig.json
│   ├── cdk.json
│   ├── bin/
│   │   └── nemipay.ts                  # Entrypoint CDK App (dev / prod)
│   ├── lib/
│   │   ├── database-stack.ts           # DynamoDB Single-Table + 3 GSIs + PITR + TTL
│   │   ├── security-stack.ts           # KMS Key + IAM Policies
│   │   ├── api-stack.ts                # API Gateway REST + Authorizer + Lambdas Python + SQS/DLQ + EventBridge
│   │   └── observability-stack.ts      # CloudWatch Dashboards y Alarmas
│   └── test/
│       └── stacks.test.ts              # Pruebas CDK Assertions (IAM, KMS, DynamoDB, API GW)
├── backend/                            # Backend 100% Python 3.12 (AWS Lambda)
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   ├── local_server.py                 # Adaptador FastAPI/HTTP local para probar los handlers Lambda sin desplegar
│   ├── src/
│   │   ├── handlers/                   # Entrypoints Lambda (authorizer, tenants, charges, analytics, webhook, dispatcher, reconcile)
│   │   ├── services/                   # Reglas de negocio (tenant_service, charge_service, webhook_service, reconcile_service, analytics_service)
│   │   ├── repositories/               # Acceso DynamoDB Single-Table + Secrets Manager
│   │   ├── integrations/               # Cliente HTTP Pey API (OpenAPI 3.1.1) + Cliente Callback WP anti-SSRF
│   │   ├── security/                   # HMAC signer/verifier, Standard Webhooks, sanitizador de logs, validador anti-SSRF
│   │   └── models/                     # Esquemas Pydantic v2 (Pey contracts, API requests/responses, entidades DynamoDB)
│   └── tests/
│       ├── unit/                       # Pruebas unitarias (Pey client, HMAC, Standard Webhooks, validaciones, state machine)
│       └── integration/                # Pruebas con moto / DynamoDB Local (multitenant isolation, idempotencia, concurrencia)
├── plugin/
│   └── nemipay-wordpress/              # Código fuente limpio del plugin instalable como ZIP
│       ├── nemipay-wordpress.php       # Header WP, constantes, hooks activación/desactivación, compatibilidad HPOS & Blocks
│       ├── uninstall.php               # Limpieza controlada al desinstalar
│       ├── includes/
│       │   ├── Autoloader.php          # PSR-4 propio sin requerir Composer en runtime
│       │   ├── Plugin.php              # Contenedor e inicializador de módulos
│       │   ├── Crypto/                 # Cifrado en reposo (Sodium / OpenSSL AES-256-GCM con wp_salt)
│       │   ├── Api/                    # Cliente HTTP firmado WP -> AWS + firma/verificación HMAC
│       │   ├── Services/               # OnboardingService, OrderSyncService, DiagnosticsService
│       │   └── Rest/                   # Endpoints REST /wp-json/nemipay/v1/* (callback, order status, admin)
│       ├── gateways/
│       │   ├── class-wc-gateway-nemipay.php          # Pasarela WooCommerce Clásica + HPOS CRUD
│       │   └── class-wc-gateway-nemipay-blocks.php   # Integración WooCommerce Checkout Blocks
│       ├── admin/
│       │   ├── AdminMenu.php           # Menú "NemiPay" y encolado aislado de assets
│       │   └── views/                  # Shell del panel SaaS (Resumen, Transacciones, Configuración, Herramientas, Asistente)
│       ├── public/
│       │   └── templates/              # Plantilla de pago QR CoDi (temporizador, estados, fallback)
│       ├── assets/
│       │   ├── css/                    # Design System NemiPay (tokens, admin SaaS, checkout QR)
│       │   ├── js/                     # JS Checkout QR (con qrcode-generator embebido), Blocks integration y Admin SaaS
│       │   └── images/                 # Logo NemiPay SVG e iconografía CoDi/Lucide
│       ├── languages/
│       │   └── nemipay-wordpress.pot
│       └── tests/                      # Pruebas PHPUnit (gateway, HPOS, HMAC, validación montos, permisos/nonces)
├── docs/
│   ├── INSTALLATION.md
│   ├── ARCHITECTURE.md
│   ├── SECURITY.md
│   ├── API.md
│   ├── DEVELOPMENT.md
│   └── CHANGELOG.md
└── scripts/
    ├── build-plugin-zip.ps1            # Empaqueta dist/nemipay-wordpress.zip listo para subir a WordPress
    ├── setup-local-wp.ps1              # Levanta Docker WP+WC+DynamoDB Local y ejecuta init-woocommerce.sh
    └── simulate-pey-webhook.py         # Simulador local de Standard Webhooks firmados de Pey
```

**Justificación de ajustes respecto a la estructura sugerida:**
1. Se añade `docker/` para contar con un entorno WordPress + WooCommerce + HPOS + DynamoDB Local reproducible en un comando.
2. En `plugin/nemipay-wordpress/includes/`, se organizan subdirectorios (`Crypto/`, `Api/`, `Services/`, `Rest/`) y en `gateways/` se incluyen tanto la pasarela clásica como la de **Checkout Blocks**, manteniendo el autoloader PSR-4 sin dependencias externas en el ZIP.
3. En `backend/`, se añade `local_server.py` (fuera del paquete Lambda desplegado) para enrutar peticiones locales exactamente a los mismos `handlers/` de Lambda durante pruebas locales con WordPress en Docker.

---

## 9. Plan de desarrollo por fases

| Fase | Objetivo | Entregables principales | Criterio de salida / pruebas |
| :--- | :--- | :--- | :--- |
| **Fase 1** | Investigación | Auditoría `abyzay/nemipay`, OpenAPI 3.1.1 Pey, reglas `pey.build/prizes` | Completada |
| **Fase 2** | Diseño | `PLAN.md` con contratos, modelo DynamoDB, seguridad multitenant y plan local/AWS | Completada (este documento) |
| **Fase 3A** | Backend Python Core | `models/`, `security/`, `integrations/`, `repositories/`, `services/`, `handlers/` | `pytest` unitarias + integración `moto`/DynamoDB Local al 100% |
| **Fase 3B** | Infraestructura CDK | Stacks CDK (`Database`, `Security`, `Api`, `Observability`) + tests CDK | `cdk test` y `cdk synth` exitosos; despliegue en cuenta AWS dev |
| **Fase 3C** | Plugin WP + Gateway WooCommerce | Core OOP, HPOS, Checkout Clásico + Blocks, QR local, REST callback + polling | PHPUnit + flujo checkout completo contra `local_server.py` / AWS dev |
| **Fase 3D** | Panel SaaS + Asistente 6 pasos | UI NemiPay (Resumen, Transacciones, Config, Herramientas, Asistente 6 pasos) | Verificación visual responsive, pruebas de permisos/nonces/rotación |
| **Fase 4** | Validación y Seguridad | Pruebas E2E reales con `https://api.pey.mx` (`$0.01–$0.02 MXN`), audit OWASP | Evidencia de pago real CoDi confirmado vía webhook hasta pedido pagado |
| **Fase 5** | Entrega Final | `dist/nemipay-wordpress.zip`, `docs/*`, `README.md`, checklist final | Instalación limpia desde ZIP en WP fresco + despliegue CDK reproducible |

---

## 10. Plan detallado de pruebas en local y despliegue del backend en AWS

### 10.1 Diagnóstico del entorno local actual (Windows)

Estado verificado en la máquina actual:
- **Instalados:** `Node.js`, `npm`, `npx`, `Git`.
- **Pendientes de instalar antes de Fase 3:**
  1. **Python 3.12** (actualmente `python` apunta al alias de Microsoft Store):
     ```powershell
     winget install Python.Python.3.12
     ```
  2. **Docker Desktop** (necesario para WordPress + WooCommerce local, DynamoDB Local y bundling de dependencias Python en AWS CDK):
     ```powershell
     winget install Docker.DockerDesktop
     ```
  3. **AWS CLI v2 y AWS CDK CLI**:
     ```powershell
     winget install Amazon.AWSCLI
     npm install -g aws-cdk
     ```
  4. **PHP 8.2+ y Composer** *(opcional en host si se corre PHPUnit vía contenedor Docker PHP, recomendado si se quieren tests instantáneos)*:
     ```powershell
     winget install PHP.PHP.8.3
     ```

### 10.2 Pruebas en local del Backend Python (sin costo AWS)

1. **Pruebas Unitarias (`pytest`):**
   - Contratos Pydantic contra ejemplos reales del OpenAPI `2026-10-20` de Pey (`POST /codi/qr`, `GET /transaction/codi/qr/{id}`, `POST /bank-account`, `GET /bank-account/{id}`, payloads `codi.qr.payment_received` y `bank.account.updated`).
   - Verificación Standard Webhooks con vectores firmados reales: firma válida (`200`), firma alterada (`401`), timestamp fuera de ±300 s (`401`), cuerpo alterado post-firma (`401`).
   - Firma HMAC WP↔AWS: rotación con clave `current` y `previous`, rechazo de clave expirada, rechazo de nonce repetido.
   - Anti-SSRF: bloqueo de `http://localhost`, `http://127.0.0.1`, `http://169.254.169.254`, `10.0.0.0/8`, `192.168.0.0/16` y redirecciones.
2. **Pruebas de Integración Local (con DynamoDB Local en Docker y `moto`):**
   - Aislamiento multitenant estricto: Tienda A crea cobros y cuentas; Tienda B intenta consultar `charge_id` o transacciones de Tienda A → `404` / `403`.
   - Idempotencia de `POST /v1/tenants/me/charges`: reintento con mismo `Idempotency-Key` retorna `200` sin duplicar llamada a Pey; distinto body con misma llave retorna `409`.
   - Idempotencia de webhooks y concurrencia: enviar dos veces el mismo `webhook-id` → segundo evento deduplicado, `DailyMetric` incrementado solo 1 vez.
   - Simulador de webhooks (`scripts/simulate-pey-webhook.py`): firma eventos reales con `standardwebhooks` contra `local_server.py` (validando `CONFIRMED`, `AMOUNT_MISMATCH` → `UNDER_REVIEW`, `paid_after_expiry`, y doble pago → `OVERPAYMENT`).

### 10.3 Pruebas en local de WordPress + WooCommerce (`docker/docker-compose.yml`)

1. **Stack Docker local:**
   - Contenedor `wordpress` (`wordpress:php8.2-apache`) con volumen montado `./plugin/nemipay-wordpress:/var/www/html/wp-content/plugins/nemipay-wordpress`.
   - Contenedor `mariadb` (`mariadb:11`).
   - Contenedor `wpcli` (`wordpress:cli`) ejecutando `init-woocommerce.sh`:
     - Instala WordPress (`http://localhost:8080`), instala/activa WooCommerce, configura moneda `MXN` y zona México.
     - Activa **HPOS** (`woocommerce_custom_orders_table_enabled = yes`) y páginas con **Checkout Blocks** y **Checkout Clásico**.
     - Crea productos de prueba de `\$0.01 MXN`, `\$0.02 MXN` y `\$150.00 MXN`.
   - Contenedor `dynamodb-local` (`amazon/dynamodb-local:latest`) en puerto `8000`.
2. **Pruebas PHPUnit del plugin:**
   - Activación, desactivación y `uninstall.php`.
   - Cifrado y descifrado de credenciales con `sodium_crypto_secretbox` / OpenSSL.
   - Verificación de firma HMAC de callbacks y rechazo de firmas inválidas o timestamps expirados.
   - Validación de importe y moneda (`WC_Order` HPOS CRUD) impidiendo confirmación si monto del callback != `$order->get_total()`.
   - Verificación de capacidades (`manage_woocommerce`) y WP nonces en rutas admin.
3. **Pruebas E2E locales (WP Docker ↔ `local_server.py` + `simulate-pey-webhook.py`):**
   - Completar Asistente de 6 pasos, crear pedido en Checkout Clásico y en Checkout Blocks, observar QR generado en navegador, disparar webhook simulado firmado y comprobar transición automática a pedido pagado + actualización de Panel Resumen y Tabla Transacciones.

### 10.4 Despliegue y pruebas en AWS real + Pagos reales CoDi (`$0.01–$0.02 MXN`)

1. **Preparación de credenciales AWS:**
   ```powershell
   aws configure --profile nemipay-dev
   aws sts get-caller-identity --profile nemipay-dev
   ```
2. **Validación y despliegue CDK:**
   ```powershell
   cd infrastructure
   npm ci
   npm test                  # CDK assertions (sin desplegar)
   npx cdk synth             # Verificar CloudFormation generado
   npx cdk bootstrap --profile nemipay-dev
   npx cdk deploy --all --context env=dev --profile nemipay-dev
   ```
3. **Configuración post-despliegue con API real de Pey (`https://api.pey.mx`):**
   - Tomar `ApiBaseUrl` de los outputs de CDK y conectarla en el Asistente del plugin WordPress.
   - Usar una API Key real creada en `portal.pey.mx` (vinculada a cuenta activa o a la CLABE oficial de pruebas de Pey `012180015826225713` para activación inmediata).
   - Copiar la `webhook_url` única generada por el Asistente (`https://<api-id>.execute-api.<region>.amazonaws.com/dev/v1/webhooks/pey/<webhook_token>`), pegarla en `portal.pey.mx` → Desarrollador → Engranaje → Crear Webhook, y guardar el `whsec_...` en el Paso 4.
4. **Prueba end-to-end real (sin mocks):**
   - Para probar el push directo AWS SQS → WordPress local, exponer temporalmente `http://localhost:8080` con HTTPS usando Cloudflare Tunnel (`cloudflared tunnel --url http://localhost:8080`) o un sitio staging con HTTPS.
   - Crear un pedido WooCommerce de `\$0.01` o `\$0.02 MXN`, escanear el QR CoDi desde una app bancaria mexicana real y confirmar:
     1. Llegada del webhook `codi.qr.payment_received` de Pey a API Gateway → CloudWatch Logs.
     2. Actualización `CONFIRMED` en DynamoDB y métrica diaria.
     3. Entrega por SQS Callback Dispatcher hacia WordPress REST (`/wp-json/nemipay/v1/webhook/callback`).
     4. Transición automática del pedido WooCommerce a `processing`/`completed` y redirección del checkout a "Pedido recibido".
   - Probar además el escenario **sin túnel** (callback fallando temporalmente hacia localhost → envío a DLQ / fallback pull del checkout + reconciliación de EventBridge).
5. **Control de costos:**
   - API Gateway, Lambda, DynamoDB On-Demand, SQS y EventBridge operan bajo pago por uso (prácticamente \$0 USD en pruebas/bajo volumen dentro del Free Tier).
   - **Secrets Manager** cobra aprox. `\$0.40 USD/mes` por secreto activo; al finalizar pruebas temporales se puede ejecutar `npx cdk destroy --all --context env=dev` para eliminar recursos de prueba.

---

## 11. Matriz de cumplimiento de requisitos del WordPress Bounty

| Requisito Obligatorio | Fuente | Cómo se cumple en `nemipay-wordpress` | Evidencia de verificación |
| :--- | :--- | :--- | :--- |
| **Infraestructura desplegada con AWS CDK** | `pey.build/prizes` | Stacks CDK en `infrastructure/` para DynamoDB, KMS, API GW, Lambdas, SQS, EventBridge, CloudWatch. | `cdk synth`, `cdk test`, `cdk deploy` |
| **APIs con AWS Lambda + API Gateway en Python** | `pey.build/prizes` | API Gateway REST + Authorizer + todas las Lambdas de negocio/webhooks/reconciliación en **Python 3.12**. | Suite `pytest` + despliegue real AWS |
| **Base de datos en DynamoDB** | `pey.build/prizes` | Tabla única `nemipay-core-{env}` con 3 GSIs, PITR, KMS y TTL. | Tests con `moto`/DynamoDB Local + consola AWS |
| **Sin sustituciones prohibidas** | Prompt §3 | Cero Supabase, Firebase, Express o Fastify en producción. | Revisión de dependencias e infra CDK |
| **Plugin WordPress OOP + WooCommerce** | Prompt §6 | PHP 8.1+ OOP, PSR-4, Settings/REST/HTTP API, nonces, sanitización/escape, i18n, instalable por ZIP. | PHPUnit + instalación ZIP en WP limpio |
| **HPOS + Checkout Blocks** | Prompt §6 | `FeaturesUtil::declare_compatibility` para ambos + `AbstractPaymentMethodType` + CRUD `WC_Order`. | Prueba en tienda con HPOS y Checkout Blocks activos |
| **Multitenancy estricto (BYOK)** | Prompt §5 | 1 secreto Secrets Manager por tienda, Authorizer HMAC inyectando `tenant_id`, partición `TENANT#{id}`, rotación dual. | Test de aislamiento cruzado Tienda A vs Tienda B |
| **Asistente inicial de 6 pasos** | Prompt §7 | Flujo guiado con estado persistente y validación real contra Pey (`GET /transaction/api-key` y `GET /bank-account/{id}`). | Prueba funcional del onboarding |
| **Flujo de checkout y confirmación segura** | Prompt §8 | `POST /codi/qr` servidor-a-servidor, QR en navegador, prohibido confirmar por return URL o navegador. | Prueba E2E con pago real `$0.01 MXN` |
| **Webhooks Standard Webhooks + Idempotencia** | Prompt §9 | Verificación `standardwebhooks` sobre `rawBody`, anti-replay ±300 s, deduplicación `WEBHOOK_EVENT`, protección monto/referencia. | `pytest` + simulador + entrega real de Pey |
| **Panel Admin SaaS (4 secciones) + Identidad Visual** | Prompt §10–11 | Menú `NemiPay` con Resumen (KPIs + gráfica), Transacciones (filtros + detalle), Configuración, Herramientas; paleta `#7200D9`/`#6500E8`/`#F5F0FF`/`#17152F`/`#16A36A`. | Revisión visual desktop y responsive |
| **Pruebas unitarias e integración real** | Prompt §13 | `pytest` (`moto`/DDB Local), PHPUnit, CDK tests y pago real `$0.01 MXN` contra `https://api.pey.mx`. | Reportes de tests + logs reales |
| **Documentación completa** | Prompt §14 | `README.md`, `INSTALLATION.md`, `ARCHITECTURE.md`, `SECURITY.md`, `API.md`, `DEVELOPMENT.md`, `CHANGELOG.md`. | Archivos generados y revisados |

---

## 12. Riesgos técnicos, mitigaciones y preguntas por confirmar con Pey

### 12.1 Riesgos técnicos y soluciones propuestas

| Riesgo | Impacto | Mitigación concreta en el diseño |
| :--- | :---: | :--- |
| **Doble pago sobre el mismo QR CoDi vigente** (documentado en `docs.pey.mx`) | Alto | El primer evento válido confirma el pedido. Eventos subsecuentes con distinto `transactionId` incrementan `overpayment_count`, se registran en `AUDIT_LOG` y agregan una nota administrativa de alerta en WooCommerce sin volver a ejecutar `payment_complete()`. |
| **Tienda WordPress temporalmente inaccesible para el callback** | Alto | AWS encola entregas en **SQS + DLQ** (5 reintentos con backoff). Además, el polling del checkout y el botón de verificación en WooCommerce disparan reconciliación pull autenticada (`?sync=1`), y **EventBridge** reconcilia cada 5 min. |
| **Ausencia de endpoint `/me` en Pey para consultar el estado de la cuenta default del portal** | Medio | Se usa `GET /transaction/api-key` como prueba no destructiva de validez de la API Key, y se manejan explícitamente errores `400 INVALID_STATE` (`API key does not have CoDi enabled`) y `PEY_CONSISTENCY_ERROR`. Si se registra cuenta vía `POST /bank-account`, se consulta el estado real con `GET /bank-account/{id}`. |
| **Activación de CLABE con Banxico tarda hasta 5 días hábiles** | Medio | El asistente muestra estado real (`PENDING`/`PROCESSING`/`ACTIVE`/`ERROR`), soporta escucha de `bank.account.updated` y documenta la CLABE oficial de prueba de Pey (`012180015826225713`) para validar en producción desde el día 1. |
| **Rate limit `429 CALL_LIMIT_REACHED` en Pey** | Medio | Throttling de `?sync=1` en el backend (mínimo 10 s por cobro), backoff exponencial en reconciliación y cero polling directo desde WordPress hacia `api.pey.mx`. |
| **Límite de 40 caracteres en `concept` y formato `numRef` (1–7 dígitos)** | Bajo | Normalizador determinista en Python (`concept[:40]`, eliminación de caracteres problemáticos, `numRef` numérico acotado a 7 dígitos). |
| **SSRF en callback AWS → WordPress** | Crítico | Validación estricta de URL HTTPS, resolución DNS previa bloqueando rangos privados/loopback/link-local/metadata AWS (`169.254.169.254`), `follow_redirects=False` y timeout de 8 s. |
| **Cold start en Lambdas leyendo Secrets Manager** | Bajo | Caché en memoria dentro del contenedor Lambda con TTL de 60 s por `tenant_id`, invalidado inmediatamente ante fallo HMAC o rotación. |

### 12.2 Preguntas o información pendiente de confirmar con Pey (`ramon@pey.mx`)

1. **Límite de monto máximo en CoDi (`POST /codi/qr`):** ¿Cuál es el monto mínimo y máximo exacto soportado por operación (`\$0.01 MXN` mínimo, y si aplica el tope regulatorio Banxico de `\$8,000` o `\$12,500 MXN`)? Esto define el límite máximo configurable para ocultar o advertir NemiPay en pedidos WooCommerce superiores al tope CoDi.
2. **Cuotas de Rate Limit (`429 CALL_LIMIT_REACHED`):** ¿Cuántas peticiones por minuto/segundo permite cada plan (Free / PRO / MAX) para ajustar la concurrencia del cron reconciliador?
3. **QRs activos simultáneos por cuenta/API Key:** ¿Existe algún límite de QRs CoDi activos al mismo tiempo cuando múltiples compradores entran simultáneamente al checkout de una tienda WooCommerce?
4. **Verificación de cuenta CoDi vinculada por Portal:** Cuando una tienda vinculó su cuenta CoDi directamente en `portal.pey.mx` (sin usar `POST /bank-account`), ¿existe o planean exponer algún endpoint de solo lectura para consultar su `codiStatus` sin crear un QR?
5. **Política de reintentos de webhooks de Pey:** ¿Cuántos reintentos y con qué ventana temporal realiza Pey si nuestro endpoint retorna `5xx` o hace timeout?
6. **Criterio de evaluación del Bounty (CDK TypeScript vs Python):** El sitio `pey.build/prizes` especifica *"Infraestructura: AWS CDK — Todo el proyecto se despliega con CDK; APIs: Lambda + API Gateway — Con las funciones escritas en Python"*. Confirmar que CDK en TypeScript desplegando Lambdas 100% Python es aceptado (o si prefieren que los stacks CDK también estén escritos en Python) y si el jurado ejecutará `cdk deploy` en su propia cuenta o evaluará un entorno desplegado + ZIP del plugin.
