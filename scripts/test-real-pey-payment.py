#!/usr/bin/env python3
"""Create a real $0.01 MXN CoDi QR charge via NemiPay AWS + Pey API and save QR PNG to dist/codi-test-qr.png."""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend" / "src"))

from security.hmac_auth import sign_request  # noqa: E402

DEFAULT_API_BASE_URL = "https://f0hxiy9wm1.execute-api.us-east-2.amazonaws.com/dev"


def http_json(
    method: str,
    url: str,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    raw = json.dumps(body, separators=(",", ":")).encode("utf-8") if body is not None else b""
    req_headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(
        url,
        data=raw if method.upper() in ("POST", "PUT", "PATCH") else None,
        method=method.upper(),
        headers=req_headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8") or "{}")


def save_qr_png(qr_image: str, output_path: Path) -> None:
    payload = qr_image.split(",", 1)[1] if qr_image.startswith("data:image") and "," in qr_image else qr_image
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(base64.b64decode(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description="Prueba real de cobro CoDi ($0.01-$0.02 MXN) vía NemiPay AWS + Pey")
    parser.add_argument("--api-base-url", default=os.environ.get("NEMIPAY_API_BASE_URL", DEFAULT_API_BASE_URL))
    parser.add_argument("--amount-cents", type=int, default=1, help="Importe en centavos MXN (default: 1 = $0.01 MXN)")
    parser.add_argument("--site-url", default="https://pey.mx", help="URL HTTPS pública de la tienda")
    parser.add_argument("--poll-seconds", type=int, default=180, help="Segundos de espera para escaneo CoDi")
    parser.add_argument("--keep-tenant", action="store_true", help="No borrar tenant temporal en AWS al terminar")
    args = parser.parse_args()

    pey_api_key = os.environ.get("PEY_API_KEY", "").strip()
    pey_whsec = os.environ.get("PEY_WEBHOOK_SECRET", "").strip()
    if not pey_api_key:
        print("ERROR: Define PEY_API_KEY en tu entorno antes de ejecutar este script.", file=sys.stderr)
        return 2

    base = args.api_base_url.rstrip("/")
    reg_headers = {}
    if os.environ.get("NEMIPAY_REGISTRATION_TOKEN"):
        reg_headers["X-NemiPay-Registration-Token"] = os.environ["NEMIPAY_REGISTRATION_TOKEN"]

    status, reg = http_json(
        "POST",
        f"{base}/v1/tenants/register",
        {"siteUrl": args.site_url, "storeName": "Prueba Real CoDi NemiPay"},
        headers=reg_headers,
    )
    if status != 201:
        print(f"ERROR registrando tenant: {status} {reg}", file=sys.stderr)
        return 1

    tenant_id = reg["tenantId"]
    client_secret = reg["clientSecret"]
    webhook_url = reg["webhookUrl"]
    print(f"Tenant registrado: {tenant_id}")
    print(f"Webhook URL única (regístrala en portal.pey.mx si deseas push): {webhook_url}")

    try:
        cfg_body = {"peyApiKey": pey_api_key, "bankAccountMode": "API_KEY_DEFAULT"}
        if pey_whsec:
            cfg_body["peyWebhookSecret"] = pey_whsec
        cfg_raw = json.dumps(cfg_body, separators=(",", ":"))
        cfg_headers = sign_request(client_secret, tenant_id, "PUT", "/v1/tenants/me/pey-config", cfg_raw)
        code, cfg_res = http_json("PUT", f"{base}/v1/tenants/me/pey-config", cfg_body, cfg_headers)
        if code != 200:
            print(f"ERROR configurando Pey: {code} {cfg_res}", file=sys.stderr)
            return 1
        print(f"Conectividad Pey: ok={cfg_res.get('peyConnectivityOk')} msg={cfg_res.get('peyConnectivityMessage')}")

        charge_body = {
            "wcOrderId": "9901",
            "wcOrderNumber": "9901",
            "wcOrderKey": f"wc_real_{uuid.uuid4().hex[:10]}",
            "amountCents": args.amount_cents,
            "currency": "MXN",
            "concept": "Prueba real NemiPay WC",
        }
        charge_raw = json.dumps(charge_body, separators=(",", ":"))
        c_headers = sign_request(client_secret, tenant_id, "POST", "/v1/tenants/me/charges", charge_raw)
        c_headers["Idempotency-Key"] = str(uuid.uuid4())
        code, charge = http_json("POST", f"{base}/v1/tenants/me/charges", charge_body, c_headers)
        if code not in (200, 201):
            print(f"ERROR creando QR CoDi en Pey: {code} {charge}", file=sys.stderr)
            return 1

        charge_id = charge["chargeId"]
        qr_path = ROOT / "dist" / "codi-test-qr.png"
        if charge.get("qrImage"):
            save_qr_png(charge["qrImage"], qr_path)
            print(f"QR CoDi nativo guardado en: {qr_path}")
        print(f"Charge ID: {charge_id} | Pey QR ID: {charge.get('peyCodiQrId')} | Expira: {charge.get('expiresAt')}")
        print(f"Escanea ahora el QR por ${args.amount_cents / 100:.2f} MXN en tu app bancaria...")

        deadline = time.time() + args.poll_seconds
        while time.time() < deadline:
            time.sleep(10)
            q_headers = sign_request(client_secret, tenant_id, "GET", f"/v1/tenants/me/charges/{charge_id}?sync=1")
            s_code, s_res = http_json("GET", f"{base}/v1/tenants/me/charges/{charge_id}?sync=1", headers=q_headers)
            st = s_res.get("status")
            print(f"  [{time.strftime('%H:%M:%S')}] HTTP {s_code} status={st}")
            if st == "CONFIRMED":
                print(f"¡PAGO CONFIRMADO! tx={s_res.get('peyTransactionId')} rastreo={s_res.get('peyTrackingKey')}")
                return 0
            if st in ("EXPIRED", "CANCELLED", "FAILED", "UNDER_REVIEW"):
                print(f"Cobro terminó en estado: {st}")
                return 1

        print("Tiempo de espera agotado sin confirmación.")
        return 1
    finally:
        if not args.keep_tenant:
            import boto3

            session = boto3.Session(
                profile_name=os.environ.get("AWS_PROFILE", "nemipay-dev"),
                region_name=os.environ.get("AWS_REGION", "us-east-2"),
            )
            sm = session.client("secretsmanager")
            try:
                sm.delete_secret(SecretId=f"nemipay/dev/tenants/{tenant_id}", ForceDeleteWithoutRecovery=True)
            except Exception as exc:
                print(f"Warning limpiando secreto: {exc}", file=sys.stderr)
            ddb = session.client("dynamodb")
            resp = ddb.query(
                TableName="nemipay-core-dev",
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": f"TENANT#{tenant_id}"}},
            )
            for item in resp.get("Items", []):
                ddb.delete_item(TableName="nemipay-core-dev", Key={"PK": item["PK"], "SK": item["SK"]})
            print(f"Limpieza AWS completada para tenant {tenant_id}.")


if __name__ == "__main__":
    raise SystemExit(main())
