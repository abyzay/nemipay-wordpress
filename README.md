# NemiPay para WooCommerce (`nemipay-wordpress`)

Pasarela oficial de pagos **CoDi (Cobro Digital de Banxico)** para **WordPress y WooCommerce** mediante códigos QR generados con la API oficial de **Pey** (`https://api.pey.mx`), diseñada para el **WordPress Bounty — Hackatón México 2026**.

---

## Arquitectura Serverless & Multitenant (AWS Bounty Stack)

- **WordPress + WooCommerce Plugin (`plugin/nemipay-wordpress/`)**: PHP 8.1+ orientado a objetos, Autoloader PSR-4 propio (sin dependencias Composer en runtime), compatibilidad declarada con **HPOS** y **WooCommerce Checkout Blocks**, Checkout Clásico y panel SaaS administrativo (`NemiPay`).
- **Infraestructura como Código (`infrastructure/`)**: **AWS CDK (TypeScript)** desplegando 4 stacks independientes:
  - `NemiPaySecurityStack-{env}`: KMS CMK dedicada y políticas de menor privilegio.
  - `NemiPayDatabaseStack-{env}`: **Amazon DynamoDB** Single-Table (`nemipay-core-{env}`) con 3 GSIs, PITR y TTL.
  - `NemiPayApiStack-{env}`: **Amazon API Gateway REST**, **Authorizer HMAC en Python**, Lambdas en **Python 3.12**, **SQS + DLQ** para entrega resiliente de callbacks a WooCommerce y regla **EventBridge** cada 5 minutos para reconciliación automática.
  - `NemiPayObservabilityStack-{env}`: Dashboard y alarmas CloudWatch.
- **Backend (`backend/`)**: **Python 3.12** con Pydantic v2, cliente Pey (`POST /codi/qr` con `generateImage: true`), verificación **Standard Webhooks** (`webhook-id`, `webhook-timestamp`, `webhook-signature`), idempotencia transaccional y aislamiento multitenant BYOK (*Bring Your Own Key*) respaldado por **AWS Secrets Manager**.

---

## Características clave

- **Cobro único por pedido en MXN**: cada pedido WooCommerce genera un único cobro CoDi por su importe total calculado en servidor (sin división de cuentas ni pagos parciales).
- **QR CoDi nativo de Pey**: renderiza directamente la imagen PNG oficial (`qrImage`) devuelta por `POST /codi/qr` (`generateImage: true`).
- **Confirmación exclusivamente verificada en backend**: nunca marca pedidos como pagados por redirecciones ni respuestas de navegador; valida webhooks firmados de Pey, verifica importe exacto y moneda, y actualiza WooCommerce vía callback HMAC firmado AWS → WP o reconciliación pull autenticada.
- **Asistente inicial de 6 pasos y Panel SaaS NemiPay**: Resumen (KPIs + gráfica diaria SVG), Transacciones (filtros, búsqueda, detalle y sincronización manual), Configuración (BYOK, CLABE bancaria y rotación dual de llaves) y Herramientas (diagnóstico en vivo y logs sanitizados).

---

## Documentación

- [Instalación paso a paso](docs/INSTALLATION.md)
- [Arquitectura técnica](docs/ARCHITECTURE.md)
- [Modelo de seguridad multitenant](docs/SECURITY.md)
- [Contratos API internos y externos](docs/API.md)
- [Guía de desarrollo y pruebas locales](docs/DEVELOPMENT.md)
- [Historial de cambios](docs/CHANGELOG.md)
