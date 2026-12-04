# Guía de Instalación — NemiPay para WooCommerce

## Requisitos previos

- **WordPress** 6.3+ con **WooCommerce** 8.0+
- **PHP** 8.1 o superior (con extensión `libsodium` u `openssl` habilitada)
- Moneda de tienda WooCommerce configurada en **MXN**
- En producción: sitio WordPress publicado bajo **HTTPS** válido para recibir callbacks firmados desde AWS SQS
- Cuenta y **API Key** activa de **Pey** (`https://portal.pey.mx`)

---

## Opción A: Instalación del plugin mediante archivo ZIP

1. Genera (o descarga) el paquete ZIP instalable:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts/build-plugin-zip.ps1
   ```
   Esto genera `dist/nemipay-wordpress.zip` con estructura raíz `nemipay-wordpress/`.
2. En tu administrador de WordPress ve a **Plugins → Añadir nuevo → Subir plugin**.
3. Selecciona `dist/nemipay-wordpress.zip`, haz clic en **Instalar ahora** y luego en **Activar plugin**.

---

## Opción B: Despliegue del backend propio en AWS con CDK

Si deseas desplegar tu propia instancia serverless en tu cuenta AWS:

```powershell
# 1. Validar infraestructura y pruebas CDK
cd infrastructure
npm ci
npm run build
npm test

# 2. Bootstrapping e implementación (ej. us-east-2)
npx cdk bootstrap --profile nemipay-dev
npx cdk deploy --all --context env=dev --profile nemipay-dev --require-approval never
```

Al finalizar, anota el valor `ApiBaseUrl` de salida de `NemiPayApiStack-dev`.

---

## Configuración inicial (Asistente de 6 pasos)

Abre **NemiPay → Asistente** en el menú izquierdo de WordPress:

1. **Paso 1 — Bienvenida**: verifica requisitos (WooCommerce activo, moneda MXN, HPOS y cifrado PHP).
2. **Paso 2 — Conectar tienda**: captura tu `ApiBaseUrl` de AWS API Gateway y registra tu tienda para obtener un `tenantId`, `clientSecret`, `callbackSecret` y `webhookUrl` exclusivos.
3. **Paso 3 — Credenciales Pey**: pega tu API Key de `portal.pey.mx`. Se transmite servidor-a-servidor y se cifra en **AWS Secrets Manager**. Elige si usarás la cuenta bancaria default de tu API Key o una CLABE registrada vía API.
4. **Paso 4 — Integración de Webhooks**: copia tu `webhookUrl` única, créala en `portal.pey.mx → Desarrollador → Webhooks` y pega aquí el secreto `whsec_...`.
5. **Paso 5 — Probar conexión real**: ejecuta la validación en tiempo real contra Pey (`GET /transaction/api-key` y estado de cuenta si aplica) sin asumir activación automática.
6. **Paso 6 — Activar en WooCommerce**: habilita **NemiPay CoDi (QR)** en el checkout clásico y Checkout Blocks.

> **CLABE oficial de pruebas de Pey:** para pruebas en producción sin esperar validación Banxico de hasta 5 días hábiles, puedes registrar `012180015826225713` a nombre de `Ramón Orraca Lascurain`.
