$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$ComposeFile = Join-Path $Root "docker\docker-compose.yml"

Write-Host "Iniciando entorno local WordPress + WooCommerce + HPOS + DynamoDB Local..." -ForegroundColor Cyan
docker compose -f $ComposeFile up -d

Write-Host ""
Write-Host "Servicios disponibles:" -ForegroundColor Green
Write-Host "  WordPress / WooCommerce : http://localhost:8080"
Write-Host "  WP Admin                : http://localhost:8080/wp-admin (admin / nemipay_admin_dev_password)"
Write-Host "  DynamoDB Local          : http://localhost:8000"
Write-Host ""
Write-Host "Para ver el avance de WP-CLI:" -ForegroundColor Yellow
Write-Host "  docker compose -f `"$ComposeFile`" logs -f wpcli"
