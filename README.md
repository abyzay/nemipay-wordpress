# NemiPay para WooCommerce

![NemiPay para WooCommerce — Cobros CoDi QR al instante](./assets/images/readme-hero.jpg)

**NemiPay para WooCommerce** (`nemipay-wordpress`) es un plugin para **WordPress y WooCommerce** que permite a cualquier tienda en línea en México aceptar pagos con **CoDi (Cobro Digital de Banxico)** mediante códigos QR al instante, sin pagar comisiones de pasarelas de tarjetas y recibiendo el dinero directo en su cuenta bancaria.

> Este proyecto participa en el **[Hackatón México](https://hackatonmexico.com/)** integrando la API de **[Pey](https://pey.build)** (`https://api.pey.mx`) para cobros digitales con **CoDi**.

---

## Tienda de demostración

**URL:** https://52-15-236-255.sslip.io/

La tienda permite explorar el catálogo de productos de prueba, añadir artículos al carrito y acceder al proceso de compra de WooCommerce.

**Cuenta de comprador de prueba:**
- **Correo:** [demo_cliente@nemipay.mx](mailto:demo_cliente@nemipay.mx)
- **Contraseña:** `12345678`

> Estas credenciales corresponden al comprador de pruebas y no a una cuenta bancaria.

**Acceso a la tienda (administración):**
- **Usuario:** `admin`
- **Contraseña:** `QkT0HrqyRH6QEEYZh8kt`

---

## ¿Qué problema resuelve?

Si vendes en línea con WooCommerce en México, normalmente te enfrentas a esto:

- Las pasarelas tradicionales con tarjeta te cobran comisiones por cada venta y retienen tus depósitos varios días.
- Si aceptas transferencias manuales, tienes que pedir comprobantes por WhatsApp, revisar tu app bancaria a cada rato y confirmar pedidos a mano.
- Validar capturas de pantalla te expone a errores o comprobantes falsos.

**Con NemiPay para WooCommerce eso se acaba:**

1. Tu cliente elige **NemiPay CoDi (QR)** al finalizar su compra en WooCommerce.
2. En pantalla aparece un **código QR CoDi** generado para el monto exacto de su pedido en MXN.
3. Tu cliente escanea el QR con la app de su banco en México y aprueba el pago en segundos.
4. **WooCommerce confirma el pago automáticamente**, marca el pedido como pagado y actualiza tu panel de ventas en tiempo real.

---

## Planes a futuro

- **Monetización con suscripción mensual accesible para dueños de tiendas:** habilitar una suscripción mensual muy económica dirigida a los propietarios de las tiendas para cubrir los gastos operativos de la API, servidores e infraestructura serverless en AWS (API Gateway, Lambda, DynamoDB, SQS y Secrets Manager) y el mantenimiento continuo, sin cobrar comisiones porcentuales por cada venta CoDi. Además, la arquitectura actual ya utiliza una tabla única multitenant en DynamoDB (`nemipay-core-{env}` particionada por `TENANT#{tenant_id}`), por lo que el control de planes, vigencias y estado de suscripción de cada tienda puede integrarse directamente sobre la base de datos existente sin necesidad de crear nuevas tablas.
- **Reportes avanzados:** ofrecer estadísticas detalladas de ventas, cobros CoDi, métricas por periodo y exportación de reportes, entre otras mejoras.

---

## ¿Qué puedes hacer con NemiPay para WooCommerce?

### 1. Cobros CoDi con código QR en el checkout de WooCommerce
- Compatible con **Checkout Clásico**, **WooCommerce Checkout Blocks** y **HPOS** (*High-Performance Order Storage*).
- Genera un cobro único por pedido en **MXN** calculado directamente en el servidor.
- Muestra la imagen PNG del QR CoDi devuelta por Pey (`generateImage: true`) junto con un temporizador regresivo y opción de regenerar un nuevo QR si el anterior expira.

### 2. Confirmación automática en tiempo real
- Verifica las notificaciones de pago de Pey mediante **Standard Webhooks** con firma criptográfica.
- Cuenta con respaldo automático de reconciliación vía **Amazon EventBridge** cada 5 minutos y consulta segura del estado del pedido, para que ningún pago confirmado se quede sin reflejar en WooCommerce.

### 3. Panel administrativo NemiPay en WordPress
Desde el menú lateral izquierdo del panel de NemiPay controlas toda tu operación:
- **Resumen:** ventas del día, semana y mes, total de transacciones, gráfica diaria de ingresos CoDi y actividad reciente.
- **Transacciones:** listado completo con búsqueda, filtros por estado y rango de fechas, modal de detalle, sincronización manual con Pey y cancelación de cobros pendientes.
- **Configuración:** registro y consulta en vivo de tu cuenta bancaria CLABE en Pey, ajustes de título/descripción de la pasarela en WooCommerce y rotación segura de credenciales WP ↔ AWS.
- **Herramientas:** diagnóstico en tiempo real del plugin y prueba de conectividad real con Pey.
- **Asistente (6 pasos):** configuración guiada paso a paso.

### 4. Asistente guiado de 6 pasos
Configura tu tienda directamente desde WordPress sin editar archivos ni exponer claves: valida requisitos de WooCommerce, conecta tu tienda con el backend serverless en AWS, guarda tu API Key de Pey de forma cifrada, enlaza tu webhook, prueba la conexión real y activa la pasarela en tu checkout.

### 5. Cuenta bancaria CLABE y estado real en Pey
Puedes cobrar usando la cuenta bancaria predeterminada de tu API Key en `portal.pey.mx` o registrar una **CLABE interbancaria de 18 dígitos** directamente desde **Configuración** y consultar su estado real de activación CoDi reportado por Pey.

---

## ¿Cómo funciona un cobro? (El flujo paso a paso)

Así viaja la información desde que el comprador confirma su pedido hasta que WooCommerce lo marca como pagado:

```mermaid
flowchart LR
    A["1. Cliente elige NemiPay CoDi<br/>en el checkout de WooCommerce"] --> B["2. WordPress calcula total en MXN<br/>y solicita QR al backend AWS (HMAC)"]
    B --> C["3. Backend AWS pide QR CoDi a Pey<br/>y lo muestra al comprador"]
    C --> D["4. Cliente escanea el QR<br/>desde su app bancaria"]
    D --> E["5. Pey envía webhook firmado<br/>y AWS valida monto y firma"]
    E --> F["6. AWS notifica a WooCommerce (SQS)<br/>y el pedido se marca pagado"]
```

1. **En el checkout:** el comprador selecciona **NemiPay CoDi (QR)** y envía el pedido en WooCommerce.
2. **En el servidor:** WordPress nunca confía en montos enviados por el navegador; toma el total real del pedido en `MXN`, firma la petición con **HMAC-SHA256** y la envía al backend en AWS, que solicita a **Pey** un código QR CoDi por tiempo limitado (por defecto 10 minutos).
3. **El cliente paga:** escanea el QR con la app de su banco en México y autoriza la transferencia CoDi.
4. **Confirmación en dos vías:**
   - **Vía rápida (Webhook + SQS):** Pey envía un webhook firmado a AWS (`pey-webhook`), el backend verifica firma, moneda y monto exacto en centavos, y encola una notificación en **Amazon SQS** para enviarla a WordPress con firma HMAC.
   - **Plan de respaldo (Reconciliación y polling):** la página del QR consulta de forma autenticada el estado del pedido y una tarea programada cada 5 minutos en **EventBridge** reconcilia cobros pendientes directamente contra Pey.
5. **Pedido completado:** al validar el pago, WooCommerce ejecuta `$order->payment_complete()` y actualiza automáticamente las métricas del panel.

---

## Seguridad: ¿Cómo protegemos tu tienda?

Aunque NemiPay está diseñado para usarse de forma sencilla, toda la comunicación y el manejo de dinero siguen controles estrictos:

- **Totales calculados y verificados en servidor:** antes de marcar un pedido como pagado, tanto el backend AWS como WooCommerce validan moneda `MXN` y coincidencia exacta en centavos (`amountCents`). Nunca se confirma un pedido por redirecciones ni parámetros de URL en el navegador.
- **Aislamiento multitenant BYOK (*Bring Your Own Key*):** cada tienda WordPress recibe un `tenantId` único, sus llaves cifradas con **KMS CMK** en **AWS Secrets Manager** y una URL de webhook exclusiva.
- **Cero secretos en el navegador y cifrado en reposo:** tu `pey_api_key` y `pey_webhook_secret` nunca se guardan en WordPress ni se exponen al navegador. Los secretos locales de transporte HMAC (`client_secret` y `callback_secret`) se cifran en WordPress con `libsodium` o `AES-256-GCM`.
- **Autenticación mutua HMAC WP ↔ AWS:** cada petición lleva firma canónica con ventana de tiempo estricta (`±300 s`), nonces atómicos anti-replay en DynamoDB, hash criptográfico del cuerpo (`X-NemiPay-Content-Sha256`) y soporte para rotación dual de llaves con ventana de gracia (1 a 168 horas).
- **Verificación Standard Webhooks e idempotencia:** los avisos de Pey validan `webhook-id`, `webhook-timestamp` y `webhook-signature` sobre el cuerpo HTTP crudo, con transiciones atómicas en DynamoDB para evitar cobros o métricas duplicadas.
- **Protección SSRF y logs sanitizados:** los callbacks salientes desde AWS bloquean direcciones locales/privadas o redirecciones, y tanto WordPress como Python enmascaran tokens, secretos y CLABEs parciales en los registros.

---

## Arquitectura del proyecto

Si lo comparamos con una tienda física:
- **El plugin de WordPress / WooCommerce (`plugin/nemipay-wordpress/`)** es el mostrador y la caja registradora: muestra el QR en el checkout, administra el panel en WordPress y actualiza los pedidos.
- **El backend serverless en AWS (`backend/` + `infrastructure/`)** es la cocina y la bóveda: calcula y registra cobros, conversa de forma segura con Pey y verifica cada pago.
- **Amazon DynamoDB, AWS Secrets Manager y Amazon SQS** son la libreta de cobros, la caja fuerte cifrada para tus credenciales y la mensajería resiliente hacia tu tienda.

```text
plugin/nemipay-wordpress/               # Plugin instalable para WordPress y WooCommerce
├── nemipay-wordpress.php               # Bootstrap del plugin y compatibilidad HPOS / Blocks
├── admin/                              # Menú lateral WP y vista contenedora del panel SaaS
├── assets/                             # CSS, JS del panel admin, Checkout QR y Checkout Blocks
├── gateways/                           # Pasarela WooCommerce Clásica y soporte Checkout Blocks
├── includes/                           # Autoloader PSR-4, API HMAC, bóveda criptográfica y REST WP
├── public/templates/                   # Plantilla del checkout QR CoDi para el comprador
└── tests/                              # Pruebas unitarias PHPUnit

backend/                                # Lógica serverless en Python 3.12 (AWS Lambda)
├── src/handlers/                       # Authorizer HMAC, tenants, charges, analytics, webhook, reconcile, SQS
├── src/integrations/                   # Cliente de la API de Pey y dispatcher hacia WordPress
├── src/models/                         # Esquemas Pydantic de API, dominio y Pey
├── src/repositories/                   # Acceso DynamoDB Single-Table y AWS Secrets Manager
├── src/security/                       # Firma HMAC, Standard Webhooks, SSRF y sanitización
├── src/services/                       # Reglas de negocio, idempotencia y reconciliación
├── local_server.py                     # Servidor local para desarrollo conectado a handlers Lambda
└── tests/                              # Pruebas unitarias y de integración (pytest + moto + respx)

infrastructure/                         # Infraestructura como Código con AWS CDK (TypeScript)
├── bin/nemipay.ts                      # Punto de entrada de la app CDK y stacks por entorno
├── lib/                                # SecurityStack, DatabaseStack, ApiStack, ObservabilityStack, config
└── test/                               # Pruebas de stacks CDK (Jest)

docker/                                 # Entorno local WordPress + WooCommerce + MariaDB + DynamoDB Local
└── wp-cli/                             # Script de inicialización automática de WooCommerce en MXN

scripts/                                # Utilidades de empaquetado y entorno local
├── build-plugin-zip.ps1                # Genera dist/nemipay-wordpress.zip listo para subir a WordPress
├── setup-local-wp.ps1                  # Levanta WordPress + WooCommerce local con Docker
└── simulate-pey-webhook.py             # Simulador de Standard Webhooks firmados de Pey
```

---

## Cómo instalar y desplegar NemiPay para WooCommerce paso a paso

### Requisitos previos

- **Para instalar el plugin en tu tienda WordPress:**
  - **WordPress** `>= 6.2` con **WooCommerce** `>= 8.0` (probado hasta `9.6`).
  - **PHP** `>= 8.1` con extensión `libsodium` u `openssl`.
  - Moneda de WooCommerce configurada en **MXN**.
  - Sitio publicado con **HTTPS** válido en producción para recibir confirmaciones desde AWS.
  - Cuenta y API Key activa de **[Pey](https://pey.build)** (`portal.pey.mx`).
- **Si deseas desplegar tu propio backend serverless en AWS:**
  - **Node.js** `>= 20` y **npm**.
  - **Python** `3.12+`.
  - Cuenta de **AWS** con **AWS CLI** y credenciales configuradas.
- *(Opcional)* **Docker Desktop** si quieres probar WordPress + WooCommerce + DynamoDB en tu computadora.

---

### Paso 1: Descargar el proyecto e instalar dependencias

Clona el repositorio e instala las dependencias de infraestructura (CDK) y del backend (Python):

```bash
git clone https://github.com/abyzay/nemipay-wordpress.git
cd nemipay-wordpress
```

Instala dependencias de AWS CDK:

```bash
cd infrastructure
npm ci
```

Crea el entorno virtual e instala las dependencias de Python para pruebas y scripts:

En Mac / Linux:
```bash
cd ../backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

En Windows (PowerShell):
```powershell
cd ..\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
```

---

### Paso 2: Configurar parámetros de despliegue (AWS CDK)

El despliegue en AWS se parametriza mediante contexto de CDK (`--context` / `-c`) o variables de entorno definidas en `infrastructure/lib/config.ts` e `infrastructure/bin/nemipay.ts`:

| Parámetro / Contexto CDK | Obligatorio | Valor por defecto | ¿Para qué sirve? |
| --- | :---: | --- | --- |
| `env` (`NEMIPAY_ENV`) | No | `dev` | Entorno a desplegar (`dev`, `staging` o `prod`). |
| `region` (`CDK_DEFAULT_REGION`) | No | `us-east-2` | Región de AWS donde se crearán los recursos. |
| `peyBaseUrl` | No | `https://api.pey.mx` | URL base de la API de Pey. |
| `minChargeCents` | No | `1` | Monto mínimo por cobro en centavos (`$0.01 MXN`). |
| `maxChargeCents` | No | `1250000` | Monto máximo por cobro en centavos (`$12,500.00 MXN`). |
| `defaultCheckoutTtlSeconds` | No | `600` | Vigencia por defecto del QR CoDi en segundos (10 min). |
| `registrationToken` (`NEMIPAY_REGISTRATION_TOKEN`) | No | *(sin definir)* | Token opcional para restringir el registro de nuevas tiendas. |

---

### Paso 3: Desplegar la infraestructura serverless en AWS

Desde la carpeta `infrastructure/`, ejecuta el bootstrap inicial (una sola vez por cuenta/región) y despliega los 4 stacks:

```bash
cd infrastructure
npx cdk bootstrap
npx cdk deploy --all --context env=dev --require-approval never
```

Para desplegar el entorno de producción (`RemovalPolicy.RETAIN` y mayor retención/límites):

```bash
npm run deploy:prod
```

Esto crea automáticamente en tu cuenta AWS:
- `NemiPaySecurityStack-{env}`: llave KMS CMK y permisos de menor privilegio.
- `NemiPayDatabaseStack-{env}`: tabla única DynamoDB (`nemipay-core-{env}`) con 3 GSIs, PITR y TTL.
- `NemiPayApiStack-{env}`: API Gateway REST, Authorizer HMAC, Lambdas Python 3.12, cola SQS + DLQ y reconciliador en EventBridge cada 5 minutos.
- `NemiPayObservabilityStack-{env}`: dashboard y alarmas en CloudWatch.

Al terminar el despliegue, copia el valor **`ApiBaseUrl`** que imprime `NemiPayApiStack-{env}` en los outputs de salida.

---

### Paso 4: Empaquetar e instalar el plugin en WordPress

Genera el archivo `.zip` instalable del plugin desde la raíz del proyecto:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build-plugin-zip.ps1
```

Esto crea `dist/nemipay-wordpress.zip` listo para producción (excluyendo carpetas de pruebas y archivos temporales).

Después, en el administrador de tu sitio WordPress:
1. Ve a **Plugins → Añadir nuevo → Subir plugin**.
2. Selecciona `dist/nemipay-wordpress.zip`, haz clic en **Instalar ahora** y luego en **Activar plugin**.

---

### Paso 5: Configurar tu tienda con el Asistente de 6 pasos

En el menú izquierdo de WordPress entra a **NemiPay → Asistente** y sigue los 6 pasos:

1. **Paso 1 — Bienvenida:** verifica que WooCommerce esté activo, la moneda sea `MXN` y el entorno sea compatible con HPOS y HTTPS.
2. **Paso 2 — Conectar tienda:** ingresa la `ApiBaseUrl` de tu backend AWS y el nombre comercial de tu tienda para generar tu `tenantId`, llaves HMAC únicas y `webhookUrl`.
3. **Paso 3 — Credenciales Pey:** pega tu API Key generada en `portal.pey.mx` (se cifra en AWS Secrets Manager) y elige si usarás la cuenta bancaria predeterminada de tu API Key o una CLABE dedicada.
4. **Paso 4 — Webhooks:** copia tu `webhookUrl` única, regístrala en `portal.pey.mx → Desarrollador → Webhooks` y pega el secreto `whsec_...`.
5. **Paso 5 — Verificar conexión real:** valida en vivo la conectividad con la API de Pey antes de abrir la tienda al público.
6. **Paso 6 — Activar en WooCommerce:** habilita **NemiPay CoDi (QR)** en el checkout para empezar a cobrar.

> **CLABE de pruebas de Pey:** si quieres probar en producción sin esperar la validación Banxico de hasta 5 días hábiles, puedes registrar la CLABE `012180015826225713` a nombre de `Ramón Orraca Lascurain`.

---

## Comandos útiles de pruebas y desarrollo

### Backend Python (`backend/`)

```powershell
.\backend\.venv\Scripts\pytest.exe -c backend\pyproject.toml backend\tests
.\backend\.venv\Scripts\python.exe backend\local_server.py
.\backend\.venv\Scripts\python.exe scripts\simulate-pey-webhook.py --help
```

### Infraestructura AWS CDK (`infrastructure/`)

```bash
cd infrastructure
npm run build   # Verifica tipos de TypeScript (tsc --noEmit)
npm test        # Corre las pruebas de stacks CDK con Jest
npm run synth   # Sintetiza las plantillas CloudFormation
```

### Plugin WordPress (`plugin/nemipay-wordpress/`)

```powershell
node --check plugin\nemipay-wordpress\assets\js\admin-app.js
node --check plugin\nemipay-wordpress\assets\js\checkout-qr.js
node --check plugin\nemipay-wordpress\assets\js\blocks-checkout.js
powershell -ExecutionPolicy Bypass -File scripts/build-plugin-zip.ps1
```

Si cuentas con PHP 8.1+ y PHPUnit instalados:

```bash
cd plugin/nemipay-wordpress
phpunit -c phpunit.xml.dist
```

### Entorno local WordPress + WooCommerce (Docker Desktop)

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup-local-wp.ps1
```

Esto levanta **WordPress + WooCommerce** (HPOS activo, moneda `MXN` y productos de prueba) en `http://localhost:8080`, **MariaDB 11** y **DynamoDB Local** en `http://localhost:8000`. Para recibir callbacks reales desde AWS SQS hacia tu entorno local, expón `http://localhost:8080` mediante un túnel HTTPS (por ejemplo `cloudflared tunnel --url http://localhost:8080`).
