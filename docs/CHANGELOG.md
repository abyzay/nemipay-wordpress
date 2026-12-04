# Changelog — NemiPay para WooCommerce (`nemipay-wordpress`)

## [1.0.0] — 2026-12-03

### Implementado
- **Arquitectura AWS CDK completa** (`Security`, `Database`, `Api`, `Observability`) con DynamoDB Single-Table + 3 GSIs, API Gateway + Python Authorizer, SQS/DLQ y reconciliador EventBridge cada 5 min.
- **Backend Python 3.12** con aislamiento multitenant BYOK (AWS Secrets Manager por tienda), cliente Pey OpenAPI `2026-10-20` (`POST /codi/qr` con `generateImage: true`), receptor **Standard Webhooks** idempotente, rotación dual de llaves y analítica diaria atómica.
- **Plugin WordPress / WooCommerce** OOP (PHP 8.1+, PSR-4 propio, cifrado en reposo `libsodium`/AES-256-GCM, compatibilidad declarada HPOS y WooCommerce Checkout Blocks + Checkout Clásico).
- **Checkout CoDi QR nativo** renderizando directamente el `qrImage` oficial de Pey con temporizador, polling seguro y regeneración tras expiración.
- **Panel Administrativo SaaS NemiPay** (`Resumen` con KPIs y gráfica SVG, `Transacciones` con filtros/detalle/sync/cancelación, `Configuración` BYOK/CLABE/rotación, `Herramientas` de diagnóstico y logs sanitizados, y `Asistente` guiado de 6 pasos).
- **Entorno Docker local y scripts** de empaquetado ZIP (`dist/nemipay-wordpress.zip`) y simulación de webhooks firmados.
