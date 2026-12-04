#!/usr/bin/env python3
"""Local CLI simulator for signed Standard Webhooks from Pey CoDi API."""

from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import UTC, datetime

import httpx
from standardwebhooks.webhooks import Webhook


def build_signature(secret: str, webhook_id: str, timestamp: int, raw_body: str) -> str:
    wh = Webhook(secret)
    return wh.sign(webhook_id, datetime.fromtimestamp(timestamp, tz=UTC), raw_body)


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate signed Pey Standard Webhooks.")
    parser.add_argument("--url", required=True, help="Target webhook URL (/v1/webhooks/pey/<token>)")
    parser.add_argument("--secret", required=True, help="Tenant Pey webhook secret (whsec_...)")
    parser.add_argument("--qr-id", required=True, help="Pey CoDi QR ID (codiQrId)")
    parser.add_argument("--amount", type=float, default=150.0, help="Payment amount in MXN")
    parser.add_argument("--charge-id", default=None, help="Optional NemiPay chargeId in externalMetadata")
    parser.add_argument(
        "--scenario",
        choices=["valid", "invalid-sig", "expired", "replay", "amount-mismatch", "overpayment"],
        default="valid",
    )
    args = parser.parse_args()

    now = int(time.time())
    timestamp = now - 600 if args.scenario == "expired" else now
    webhook_id = f"msg_{uuid.uuid4().hex[:16]}"
    tx_id = f"01SIMTXN{uuid.uuid4().hex[:18].upper()}"

    amount = args.amount + 1.0 if args.scenario == "amount-mismatch" else args.amount
    payload = {
        "type": "codi.qr.payment_received",
        "amount": amount,
        "apiKeyId": "01SIMAPIKEY000000000000000",
        "codiQrId": args.qr_id,
        "concept": "Pedido WooCommerce",
        "datePaid": now,
        "numRef": "1234",
        "transactionId": tx_id,
        "metadata": {
            "clabe": "012180015826225713",
            "bankCode": 40012,
            "accountType": 40,
            "trackingKey": f"TK{uuid.uuid4().hex[:10].upper()}",
            "externalMetadata": {"chargeId": args.charge_id} if args.charge_id else {},
        },
    }
    raw_body = json.dumps(payload, separators=(",", ":"))
    signature = (
        "v1,aW52YWxpZHNpZ25hdHVyZQ=="
        if args.scenario == "invalid-sig"
        else build_signature(args.secret, webhook_id, timestamp, raw_body)
    )

    headers = {
        "Content-Type": "application/json",
        "webhook-id": webhook_id,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": signature,
    }

    with httpx.Client(timeout=10.0) as client:
        resp = client.post(args.url, content=raw_body.encode("utf-8"), headers=headers)
        print(f"[1] HTTP {resp.status_code}: {resp.text}")

        if args.scenario in ("replay", "overpayment"):
            if args.scenario == "overpayment":
                payload["transactionId"] = f"01SIMTXN{uuid.uuid4().hex[:18].upper()}"
                raw_body = json.dumps(payload, separators=(",", ":"))
                headers["webhook-id"] = f"msg_{uuid.uuid4().hex[:16]}"
                headers["webhook-signature"] = build_signature(
                    args.secret, headers["webhook-id"], timestamp, raw_body
                )
            resp2 = client.post(args.url, content=raw_body.encode("utf-8"), headers=headers)
            print(f"[2] HTTP {resp2.status_code}: {resp2.text}")


if __name__ == "__main__":
    main()
