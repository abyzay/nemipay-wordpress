#!/bin/sh
set -eu

echo "[NemiPay WP-CLI] Waiting for WordPress files..."
while [ ! -f /var/www/html/wp-includes/version.php ]; do
  sleep 2
done

if ! wp core is-installed --path=/var/www/html; then
  echo "[NemiPay WP-CLI] Installing WordPress at http://localhost:8080 ..."
  wp core install \
    --path=/var/www/html \
    --url="http://localhost:8080" \
    --title="Tienda Demo NemiPay CoDi" \
    --admin_user="admin" \
    --admin_password="nemipay_admin_dev_password" \
    --admin_email="admin@nemipay.local" \
    --skip-email
fi

echo "[NemiPay WP-CLI] Installing/activating WooCommerce and NemiPay..."
wp plugin install woocommerce --activate --path=/var/www/html || true
wp plugin activate nemipay-wordpress --path=/var/www/html || true

wp option update woocommerce_currency "MXN" --path=/var/www/html
wp option update woocommerce_default_country "MX:CMX" --path=/var/www/html
wp option update woocommerce_custom_orders_table_enabled "yes" --path=/var/www/html

if [ "$(wp post list --post_type=product --format=count --path=/var/www/html)" = "0" ]; then
  echo "[NemiPay WP-CLI] Creating MXN test products ($0.01, $0.02, $150.00)..."
  wp wc product create --name="Prueba CoDi 1 Centavo" --type="simple" --regular_price="0.01" --status="publish" --user=admin --path=/var/www/html || true
  wp wc product create --name="Prueba CoDi 2 Centavos" --type="simple" --regular_price="0.02" --status="publish" --user=admin --path=/var/www/html || true
  wp wc product create --name="Producto Demo NemiPay 150 MXN" --type="simple" --regular_price="150.00" --status="publish" --user=admin --path=/var/www/html || true
fi

echo "[NemiPay WP-CLI] Ready! Visit http://localhost:8080/wp-admin (user: admin / pass: nemipay_admin_dev_password)"
