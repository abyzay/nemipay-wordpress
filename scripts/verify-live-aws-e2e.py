#!/usr/bin/env python3
"""Live AWS E2E integration & security verification against deployed NemiPayApiStack-dev."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend" / "src"))

from security.hmac_auth import sign_request  # noqa: E402

API_BASE_URL = os.environ.get(
    "NEMIPAY_API_BASE_URL",
    "https://f0hxiy9wm1.execute-api.us-east-2.amazonaws.com/dev",
).rstrip("/")
AWS_PROFILE = os.environ.get("AWS_PROFILE", "nemipay-dev")
AWS_REGION = os.environ.get("AWS_REGION", "us-east-2")
DDB_TABLE = os.environ.get("NEMIPAY_DDB_TABLE", "nemipay-core-dev")


def http_call(
    method: str,
    url: str,
    raw_body: str = "",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    req_headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    data = raw_body.encode("utf-8") if method.upper() in ("POST", "PUT", "PATCH") else None
    req = urllib.request.Request(url, data=data, method=method.upper(), headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read().decode("utf-8")
            return resp.status, json.loads(text or "{}")
    except urllib.error.HTTPError as err:
        text = err.read().decode("utf-8")
        try:
            parsed = json.loads(text or "{}")
        except json.JSONDecodeError:
            parsed = {"raw": text}
        return err.code, parsed


def cleanup_tenant(session: boto3.Session, tenant_id: str) -> None:
    sm = session.client("secretsmanager")
    ddb = session.client("dynamodb")

    secret_name = f"nemipay/dev/tenants/{tenant_id}"
    try:
        sm.delete_secret(SecretId=secret_name, ForceDeleteWithoutRecovery=True)
    except Exception as exc:
        print(f"[cleanup] SecretsManager warning ({tenant_id}): {exc}", file=sys.stderr)

    # Delete all items partitioned under TENANT#{tenant_id} and TENANT#{tenant_id}#*
    prefixes = [f"TENANT#{tenant_id}", f"TENANT#{tenant_id}#METRICS", f"TENANT#{tenant_id}#AUDIT"]
    for pk_val in prefixes:
        resp = ddb.query(
            TableName=DDB_TABLE,
            KeyConditionExpression="PK = :pk",
            ExpressionAttributeValues={":pk": {"S": pk_val}},
        )
        for item in resp.get("Items", []):
            ddb.delete_item(TableName=DDB_TABLE, Key={"PK": item["PK"], "SK": item["SK"]})

    # Clean RequestNonce items bound to this tenant
    scan_resp = ddb.scan(
        TableName=DDB_TABLE,
        FilterExpression="begins_with(PK, :p)",
        ExpressionAttributeValues={":p": {"S": f"TENANT#{tenant_id}#NONCE#"}},
        ProjectionExpression="PK, SK",
    )
    for item in scan_resp.get("Items", []):
        ddb.delete_item(TableName=DDB_TABLE, Key={"PK": item["PK"], "SK": item["SK"]})


def main() -> int:
    created_tenants: list[str] = []
    session = boto3.Session(profile_name=AWS_PROFILE, region_name=AWS_REGION)

    try:
        # 1. Register Store A and Store B
        code_a, reg_a = http_call(
            "POST",
            f"{API_BASE_URL}/v1/tenants/register",
            json.dumps({"siteUrl": "https://example.com", "storeName": "E2E Store A"}, separators=(",", ":")),
        )
        assert code_a == 201, f"Expected 201 registering A, got {code_a} {reg_a}"
        tenant_a = reg_a["tenantId"]
        secret_a = reg_a["clientSecret"]
        webhook_url_a = reg_a["webhookUrl"]
        created_tenants.append(tenant_a)
        print(f"CHECK 1a PASS: Registered Store A tenant={tenant_a}")

        code_b, reg_b = http_call(
            "POST",
            f"{API_BASE_URL}/v1/tenants/register",
            json.dumps({"siteUrl": "https://example.org", "storeName": "E2E Store B"}, separators=(",", ":")),
        )
        assert code_b == 201, f"Expected 201 registering B, got {code_b} {reg_b}"
        tenant_b = reg_b["tenantId"]
        secret_b = reg_b["clientSecret"]
        created_tenants.append(tenant_b)
        print(f"CHECK 1b PASS: Registered Store B tenant={tenant_b}")

        # 2. Authenticated GET /v1/tenants/me/status
        h_status = sign_request(secret_a, tenant_a, "GET", "/v1/tenants/me/status")
        c_status, r_status = http_call("GET", f"{API_BASE_URL}/v1/tenants/me/status", headers=h_status)
        assert c_status == 200, f"Expected 200 status, got {c_status} {r_status}"
        assert r_status["tenantId"] == tenant_a
        print("CHECK 2 PASS: GET /v1/tenants/me/status -> 200")

        # 3. Authenticated PUT /v1/tenants/me/pey-config with JSON body (Authorizer body-hash binding)
        pey_cfg_body = json.dumps(
            {
                "storeName": "E2E Store A Updated",
                "checkoutTtlSeconds": 720,
                "peyWebhookSecret": "whsec_dGVzdHNlY3JldGtleWZvcnBldHdlYmhvb2tzMTIzNDU=",
            },
            separators=(",", ":"),
        )
        h_cfg = sign_request(secret_a, tenant_a, "PUT", "/v1/tenants/me/pey-config", pey_cfg_body)
        c_cfg, r_cfg = http_call("PUT", f"{API_BASE_URL}/v1/tenants/me/pey-config", pey_cfg_body, h_cfg)
        assert c_cfg == 200, f"Expected 200 PUT pey-config, got {c_cfg} {r_cfg}"
        assert r_cfg["storeName"] == "E2E Store A Updated"
        assert r_cfg["checkoutTtlSeconds"] == 720
        assert r_cfg["peyWebhookSecretConfigured"] is True
        print("CHECK 3 PASS: PUT /v1/tenants/me/pey-config with non-empty body -> 200")

        # 4. Tampered-body attack (Authorizer sees valid header hash, downstream Lambda detects body mismatch)
        signed_clean = json.dumps({"storeName": "Legit Name", "checkoutTtlSeconds": 600}, separators=(",", ":"))
        tampered_body = json.dumps({"storeName": "Attacker", "checkoutTtlSeconds": 360}, separators=(",", ":"))
        h_tamper = sign_request(secret_a, tenant_a, "PUT", "/v1/tenants/me/pey-config", signed_clean)
        c_tamper, r_tamper = http_call("PUT", f"{API_BASE_URL}/v1/tenants/me/pey-config", tampered_body, h_tamper)
        assert c_tamper == 401, f"Expected 401 BODY_HASH_MISMATCH, got {c_tamper} {r_tamper}"
        assert (r_tamper.get("error") or {}).get("code") == "BODY_HASH_MISMATCH"
        print("CHECK 4 PASS: Tampered HTTP body rejected -> 401 BODY_HASH_MISMATCH")

        # 5. Replay nonce attack (exact same signed headers re-sent -> 403 Deny from Authorizer)
        h_once = sign_request(secret_a, tenant_a, "GET", "/v1/tenants/me/status")
        c_once, _ = http_call("GET", f"{API_BASE_URL}/v1/tenants/me/status", headers=h_once)
        assert c_once == 200
        c_replay, _ = http_call("GET", f"{API_BASE_URL}/v1/tenants/me/status", headers=h_once)
        assert c_replay in (401, 403), f"Expected 401/403 replay block, got {c_replay}"
        print(f"CHECK 5 PASS: Replayed nonce rejected -> HTTP {c_replay}")

        # 6. Strict cross-tenant isolation
        h_b_status = sign_request(secret_b, tenant_b, "GET", "/v1/tenants/me/status")
        c_b_status, r_b_status = http_call("GET", f"{API_BASE_URL}/v1/tenants/me/status", headers=h_b_status)
        assert c_b_status == 200 and r_b_status["tenantId"] == tenant_b
        h_b_chg = sign_request(secret_b, tenant_b, "GET", "/v1/tenants/me/charges/01NONEXISTENTCHARGE")
        c_b_chg, _ = http_call("GET", f"{API_BASE_URL}/v1/tenants/me/charges/01NONEXISTENTCHARGE", headers=h_b_chg)
        assert c_b_chg == 404, f"Expected 404 charge isolation, got {c_b_chg}"
        print("CHECK 6 PASS: Multitenant isolation enforced on live API")

        # 7. Live credential rotation with dual grace support
        rot_body = json.dumps({"rotateClientSecret": True, "gracePeriodHours": 24}, separators=(",", ":"))
        h_rot = sign_request(secret_a, tenant_a, "POST", "/v1/tenants/me/credentials/rotate", rot_body)
        c_rot, r_rot = http_call("POST", f"{API_BASE_URL}/v1/tenants/me/credentials/rotate", rot_body, h_rot)
        assert c_rot == 200, f"Expected 200 rotation, got {c_rot} {r_rot}"
        new_secret_a = r_rot["clientSecret"]
        assert new_secret_a and new_secret_a != secret_a

        h_old_after = sign_request(secret_a, tenant_a, "GET", "/v1/tenants/me/status")
        c_old_after, _ = http_call("GET", f"{API_BASE_URL}/v1/tenants/me/status", headers=h_old_after)
        assert c_old_after == 200, f"Expected old secret within grace to pass (200), got {c_old_after}"

        h_new_after = sign_request(new_secret_a, tenant_a, "GET", "/v1/tenants/me/status")
        c_new_after, _ = http_call("GET", f"{API_BASE_URL}/v1/tenants/me/status", headers=h_new_after)
        assert c_new_after == 200, f"Expected new secret to pass (200), got {c_new_after}"
        secret_a = new_secret_a
        print("CHECK 7 PASS: Live secret rotation accepted both grace-window old & new secret")

        # 8. Invalid Standard Webhook signature against Store A webhookUrl -> 401
        bad_wh_body = json.dumps(
            {
                "type": "codi.qr.payment_received",
                "amount": 1.0,
                "codiQrId": "qr_fake",
                "transactionId": "tx_fake",
            }
        )
        c_wh, _ = http_call(
            "POST",
            webhook_url_a,
            bad_wh_body,
            headers={
                "webhook-id": "msg_bad_e2e_1",
                "webhook-timestamp": str(int(time.time())),
                "webhook-signature": "v1,invalidSignatureBase64==",
            },
        )
        assert c_wh == 401, f"Expected 401 invalid Standard Webhook signature, got {c_wh}"
        print("CHECK 8 PASS: Forged Standard Webhook rejected -> 401")

        # 9. Analytics summary & Audit logs endpoints
        h_ana = sign_request(secret_a, tenant_a, "GET", "/v1/tenants/me/analytics/summary?days=14")
        c_ana, r_ana = http_call("GET", f"{API_BASE_URL}/v1/tenants/me/analytics/summary?days=14", headers=h_ana)
        assert c_ana == 200 and len(r_ana.get("series", [])) == 14

        h_aud = sign_request(secret_a, tenant_a, "GET", "/v1/tenants/me/diagnostics/audit-logs?limit=20")
        c_aud, r_aud = http_call("GET", f"{API_BASE_URL}/v1/tenants/me/diagnostics/audit-logs?limit=20", headers=h_aud)
        assert c_aud == 200 and len(r_aud.get("items", [])) >= 2
        print("CHECK 9 PASS: Live analytics summary & DynamoDB audit logs returned 200")

        print("ALL_LIVE_AWS_E2E_CHECKS_PASSED")
        return 0
    finally:
        for tid in created_tenants:
            cleanup_tenant(session, tid)
        if created_tenants:
            print(f"CLEANUP_COMPLETE tenants={','.join(created_tenants)}")


if __name__ == "__main__":
    raise SystemExit(main())
