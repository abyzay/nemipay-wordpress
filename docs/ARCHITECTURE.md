# Arquitectura Técnica

## Visión general

```text
Comprador / Admin Browser
        │  (Sin llaves Pey ni secretos AWS)
        ▼
WordPress + WooCommerce Plugin (PHP 8.1+ OOP, HPOS, Checkout Blocks)
        │  HTTPS + HMAC-SHA256 (client_secret + X-NemiPay-Nonce + Timestamp)
        ▼
AWS API Gateway REST + Python Lambda Authorizer (inyecta tenant_id verificado)
        │
        ├──► AWS Lambdas Python 3.12 (tenants, charges, analytics, webhook, reconcile, dispatcher)
        │       ├──► AWS Secrets Manager (1 secreto cifrado KMS por tenant)
        │       ├──► Amazon DynamoDB Single-Table (nemipay-core-{env} + 3 GSIs)
        │       └──► Pey API (https://api.pey.mx)
        │
        └──► Amazon SQS + DLQ ──► Callback Dispatcher ──► /wp-json/nemipay/v1/webhook/callback
```

## Stacks AWS CDK (`infrastructure/lib/`)

1. **`NemiPaySecurityStack-{env}` (`security-stack.ts`)**
   - Crea la llave KMS CMK con rotación automática anual para cifrado en DynamoDB, Secrets Manager y colas SQS.
2. **`NemiPayDatabaseStack-{env}` (`database-stack.ts`)**
   - Tabla única `nemipay-core-{env}` (`PAY_PER_REQUEST`, PITR habilitado, TTL en `ttl_epoch`).
   - **GSI1** (`GSI1PK`, `GSI1SK`): lookup inverso por hash de `webhook_token`, `pey_codi_qr_id` y `pey_bank_account_id`.
   - **GSI2** (`GSI2PK`, `GSI2SK`): cola temporal de cobros pendientes/por expirar para reconciliación sin `Scan`.
   - **GSI3** (`GSI3PK`, `GSI3SK`): listado filtrado por tienda y estado ordenado por fecha para el panel WooCommerce.
3. **`NemiPayApiStack-{env}` (`api-stack.ts`)**
   - Layer compartida `NemiPayPythonDepsLayer` con dependencias Linux `manylinux2014_x86_64` / `cp312`.
   - REST API `/v1/*` con `LambdaRestApi` + `RequestAuthorizer` en rutas privadas (`/v1/tenants/me/*`).
   - Cola SQS `nemipay-wp-callbacks-{env}` con redrive policy de 5 reintentos hacia DLQ.
   - Regla EventBridge cada 5 minutos ejecutando reconciliación asíncrona contra Pey (`reconcile_handler`).
4. **`NemiPayObservabilityStack-{env}` (`observability-stack.ts`)**
   - Dashboard CloudWatch (`NemiPay-{env}`) y alarmas de errores en webhooks, 5xx en API Gateway y mensajes en DLQ.

## Máquina de estados de un cobro (`Charge`)

- `CREATING` → `AWAITING_PAYMENT` (cuando `POST /codi/qr` devuelve `id` + `qrImage`)
- `CREATING` → `FAILED` (error 4xx definitivo de Pey o fallo no recuperable)
- `AWAITING_PAYMENT | EXPIRED | CANCELLED` → `CONFIRMED` (webhook firmado válido o reconciliación con importe exacto)
- `AWAITING_PAYMENT` → `EXPIRED` (cuando supera `expires_at` + gracia)
- `AWAITING_PAYMENT` → `CANCELLED` (cancelación administrativa antes de pago)
- `AWAITING_PAYMENT | EXPIRED | CANCELLED` → `UNDER_REVIEW` (cuando importe o `codiQrId` no coinciden)

Todas las transiciones utilizan `UpdateItem` condicional en DynamoDB (`ConditionExpression`), garantizando que webhook y reconciliación concurrentes jamás dupliquen métricas (`DailyMetric`) ni callbacks.
