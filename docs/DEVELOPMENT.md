# Guía de Desarrollo y Pruebas Locales

## 1. Backend Python (`backend/`)

```powershell
cd c:\CITRUSFY\nemipay-wordpress
.\backend\.venv\Scripts\pytest.exe -c backend\pyproject.toml backend\tests
```

### Servidor local de desarrollo (conectado a handlers reales Lambda)

```powershell
.\backend\.venv\Scripts\python.exe backend\local_server.py
```

### Simulador de Standard Webhooks firmados de Pey

```powershell
.\backend\.venv\Scripts\python.exe scripts\simulate-pey-webhook.py --help
```

---

## 2. Infraestructura AWS CDK (`infrastructure/`)

```powershell
cd c:\CITRUSFY\nemipay-wordpress\infrastructure
npm run build
npm test
npx cdk synth --context env=dev --profile nemipay-dev
```

---

## 3. Entorno WordPress + WooCommerce local (Docker)

Requiere **Docker Desktop** activo:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup-local-wp.ps1
```

Esto inicia:
- **WordPress + WooCommerce (HPOS habilitado + MXN + productos de $0.01, $0.02 y $150 MXN)** en `http://localhost:8080`
- **MariaDB 11**
- **DynamoDB Local** en `http://localhost:8000`

Para exponer `localhost:8080` temporalmente por HTTPS y recibir callbacks reales de AWS SQS durante pruebas E2E con `https://api.pey.mx`, utiliza un túnel HTTPS como Cloudflare Tunnel (`cloudflared tunnel --url http://localhost:8080`).

---

## 4. Pruebas PHPUnit del plugin (`plugin/nemipay-wordpress/`)

Si cuentas con PHP 8.1+ y PHPUnit/Composer (en host o en un contenedor Docker PHP):

```powershell
cd plugin\nemipay-wordpress
phpunit -c phpunit.xml.dist
```

Las pruebas unitarias cubren:
- `HmacSignerTest`: firma canónica WP↔AWS y verificación de timestamp/replay.
- `SecretVaultTest`: cifrado/descifrado autenticado (`libsodium` / AES-256-GCM).
- `OrderPaymentServiceTest`: aritmética exacta en centavos, confirmación con monto/moneda exactos, rechazo por discrepancia e idempotencia.
- `AdminRestControllerTest`: autoload de módulos Admin y restricción estricta por capacidad `manage_woocommerce`.

---

## 5. Empaquetado ZIP instalable

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build-plugin-zip.ps1
```

Salida: `dist/nemipay-wordpress.zip` (listo para subir desde **Plugins → Añadir nuevo → Subir plugin**).
