"""DynamoDB Single-Table repository for NemiPay multitenant state."""

from __future__ import annotations

import base64
import json
import math
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.config import Config
from botocore.exceptions import ClientError

_TYPE_SERIALIZER = TypeSerializer()

_CHARGE_LIST_ATTRS = (
    "PK",
    "SK",
    "GSI3PK",
    "GSI3SK",
    "charge_id",
    "wc_order_id",
    "wc_order_number",
    "amount_cents",
    "currency",
    "concept",
    "num_ref",
    "status",
    "pey_codi_qr_id",
    "pey_transaction_id",
    "pey_tracking_key",
    "expires_at",
    "paid_at",
    "paid_after_expiry",
    "failure_reason",
    "overpayment_count",
    "wp_callback_status",
    "created_at",
    "updated_at",
)
_CHARGE_LIST_ATTR_NAMES = {f"#proj_{idx}": attr for idx, attr in enumerate(_CHARGE_LIST_ATTRS)}
_CHARGE_LIST_PROJECTION = ", ".join(_CHARGE_LIST_ATTR_NAMES.keys())

from models.common import (
    BankAccountCodiStatus,
    CallbackDeliveryStatus,
    ChargeStatus,
    new_ulid,
    utc_now_epoch,
    utc_now_iso,
)
from security.sanitizer import sanitize_for_log


def _encode_cursor(key: dict[str, Any] | None) -> str | None:
    if not key:
        return None
    raw = json.dumps(key, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_and_validate_cursor(
    cursor: str | None,
    tenant_id: str,
    status: str | None,
) -> dict[str, Any] | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ValueError("INVALID_CURSOR") from exc

    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError("INVALID_CURSOR")

    expected_pk = f"TENANT#{tenant_id}"
    if status:
        expected_keys = {"PK", "SK", "GSI3PK", "GSI3SK"}
        if set(data.keys()) != expected_keys:
            raise ValueError("INVALID_CURSOR")
        if (
            data.get("PK") != expected_pk
            or not str(data.get("SK", "")).startswith("CHARGE#")
            or data.get("GSI3PK") != f"TENANT#{tenant_id}#STATUS#{status}"
            or not str(data.get("GSI3SK", "")).startswith("CREATED#")
        ):
            raise ValueError("INVALID_CURSOR")
    else:
        expected_keys = {"PK", "SK"}
        if set(data.keys()) != expected_keys:
            raise ValueError("INVALID_CURSOR")
        if data.get("PK") != expected_pk or not str(data.get("SK", "")).startswith("CHARGE#"):
            raise ValueError("INVALID_CURSOR")

    return data


def _dynamodb_safe(value: Any) -> Any:
    """Convert Python floats into Decimal recursively so boto3 DynamoDB accepts them."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise ValueError("Non-finite float cannot be persisted to DynamoDB")
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _dynamodb_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_dynamodb_safe(v) for v in value]
    return value


class DynamoDBRepository:
    """Single-Table Design repository partitioned strictly by TENANT#{tenant_id}."""

    def __init__(
        self,
        table_name: str,
        region_name: str = "us-east-1",
        endpoint_url: str | None = None,
        dynamodb_resource: Any | None = None,
        dynamodb_client: Any | None = None,
    ) -> None:
        boto_cfg = Config(
            connect_timeout=3,
            read_timeout=10,
            max_pool_connections=20,
            retries={"max_attempts": 3, "mode": "standard"},
        )
        self._table_name = table_name
        self._resource = dynamodb_resource or boto3.resource(
            "dynamodb",
            region_name=region_name,
            endpoint_url=endpoint_url,
            config=boto_cfg,
        )
        self._table = self._resource.Table(table_name)
        self._client = dynamodb_client or boto3.client(
            "dynamodb",
            region_name=region_name,
            endpoint_url=endpoint_url,
            config=boto_cfg,
        )

    @property
    def table_name(self) -> str:
        return self._table_name

    def ensure_table_exists(self) -> None:
        """Create table with 3 GSIs if it does not exist (for local dev / tests)."""
        try:
            self._client.describe_table(TableName=self._table_name)
            return
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise

        self._client.create_table(
            TableName=self._table_name,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
                {"AttributeName": "GSI1PK", "AttributeType": "S"},
                {"AttributeName": "GSI1SK", "AttributeType": "S"},
                {"AttributeName": "GSI2PK", "AttributeType": "S"},
                {"AttributeName": "GSI2SK", "AttributeType": "S"},
                {"AttributeName": "GSI3PK", "AttributeType": "S"},
                {"AttributeName": "GSI3SK", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "KeySchema": [
                        {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "GSI2",
                    "KeySchema": [
                        {"AttributeName": "GSI2PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI2SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "GSI3",
                    "KeySchema": [
                        {"AttributeName": "GSI3PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI3SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
        )

    # ------------------------------------------------------------------
    # Tenant profiles
    # ------------------------------------------------------------------

    def create_tenant_profile(self, item: dict[str, Any]) -> dict[str, Any]:
        tenant_id = item["tenant_id"]
        webhook_hash = item["webhook_token_hash"]
        record = {
            **item,
            "PK": f"TENANT#{tenant_id}",
            "SK": "PROFILE",
            "GSI1PK": f"WEBHOOK_TOKEN#{webhook_hash}",
            "GSI1SK": f"TENANT#{tenant_id}",
        }
        self._table.put_item(
            Item=record,
            ConditionExpression="attribute_not_exists(PK)",
        )
        return record

    def get_tenant_profile(self, tenant_id: str) -> dict[str, Any] | None:
        resp = self._table.get_item(Key={"PK": f"TENANT#{tenant_id}", "SK": "PROFILE"})
        return resp.get("Item")

    def find_tenant_by_webhook_token_hash(self, webhook_token_hash: str) -> dict[str, Any] | None:
        resp = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=Key("GSI1PK").eq(f"WEBHOOK_TOKEN#{webhook_token_hash}"),
            Limit=1,
        )
        items = resp.get("Items", [])
        return items[0] if items else None

    def update_tenant_profile(self, tenant_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        merged = {**updates, "updated_at": utc_now_iso()}
        if "webhook_token_hash" in merged:
            merged["GSI1PK"] = f"WEBHOOK_TOKEN#{merged['webhook_token_hash']}"
            merged["GSI1SK"] = f"TENANT#{tenant_id}"

        expr_parts: list[str] = []
        expr_names: dict[str, str] = {}
        expr_values: dict[str, Any] = {}
        for idx, (key, val) in enumerate(merged.items()):
            name_ph = f"#k{idx}"
            val_ph = f":v{idx}"
            expr_names[name_ph] = key
            expr_values[val_ph] = val
            expr_parts.append(f"{name_ph} = {val_ph}")

        resp = self._table.update_item(
            Key={"PK": f"TENANT#{tenant_id}", "SK": "PROFILE"},
            UpdateExpression="SET " + ", ".join(expr_parts),
            ExpressionAttributeNames=expr_names,
            ExpressionAttributeValues=expr_values,
            ConditionExpression="attribute_exists(PK)",
            ReturnValues="ALL_NEW",
        )
        return resp["Attributes"]

    # ------------------------------------------------------------------
    # Anti-replay nonce & rate limiting
    # ------------------------------------------------------------------

    def claim_request_nonce(self, tenant_id: str, nonce: str, ttl_seconds: int = 600) -> bool:
        now = utc_now_epoch()
        try:
            self._table.put_item(
                Item={
                    "PK": f"TENANT#{tenant_id}#NONCE#{nonce}",
                    "SK": "NONCE",
                    "created_at": now,
                    "ttl_epoch": now + ttl_seconds,
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise

    def consume_rate_limit(
        self,
        tenant_id: str,
        action: str,
        limit: int,
        window_seconds: int = 60,
    ) -> bool:
        now = utc_now_epoch()
        bucket = now // max(1, window_seconds)
        pk = f"TENANT#{tenant_id}#RL#{action}#{bucket}"
        resp = self._table.update_item(
            Key={"PK": pk, "SK": "COUNTER"},
            UpdateExpression="ADD #cnt :one SET #ttl = if_not_exists(#ttl, :ttl_val)",
            ExpressionAttributeNames={"#cnt": "count", "#ttl": "ttl_epoch"},
            ExpressionAttributeValues={
                ":one": 1,
                ":ttl_val": now + window_seconds * 2,
            },
            ReturnValues="UPDATED_NEW",
        )
        current_count = int(resp["Attributes"]["count"])
        return current_count <= limit

    # ------------------------------------------------------------------
    # Bank accounts
    # ------------------------------------------------------------------

    def upsert_bank_account(self, tenant_id: str, item: dict[str, Any]) -> dict[str, Any]:
        pey_ba_id = item["pey_bank_account_id"]
        now = utc_now_iso()
        record = {
            **item,
            "tenant_id": tenant_id,
            "PK": f"TENANT#{tenant_id}",
            "SK": f"BANK_ACCOUNT#{pey_ba_id}",
            "GSI1PK": f"BANK_ACCOUNT#{pey_ba_id}",
            "GSI1SK": f"TENANT#{tenant_id}",
            "updated_at": now,
        }
        self._table.put_item(Item=record)
        return record

    def get_bank_account(self, tenant_id: str, pey_bank_account_id: str) -> dict[str, Any] | None:
        resp = self._table.get_item(
            Key={"PK": f"TENANT#{tenant_id}", "SK": f"BANK_ACCOUNT#{pey_bank_account_id}"}
        )
        return resp.get("Item")

    def get_current_bank_account(
        self, tenant_id: str, profile: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        resolved_profile = profile if profile is not None else self.get_tenant_profile(tenant_id)
        if not resolved_profile:
            return None
        active_id = resolved_profile.get("active_pey_bank_account_id")
        if active_id:
            account = self.get_bank_account(tenant_id, str(active_id))
            if account:
                return account

        resp = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"TENANT#{tenant_id}")
            & Key("SK").begins_with("BANK_ACCOUNT#"),
            Limit=10,
        )
        items = resp.get("Items", [])
        if not items:
            return None
        items.sort(key=lambda row: str(row.get("registered_at", "")), reverse=True)
        return items[0]

    def find_bank_account_by_pey_id(
        self, pey_bank_account_id: str, tenant_id: str | None = None
    ) -> dict[str, Any] | None:
        key_expr = Key("GSI1PK").eq(f"BANK_ACCOUNT#{pey_bank_account_id}")
        if tenant_id:
            key_expr = key_expr & Key("GSI1SK").eq(f"TENANT#{tenant_id}")
        resp = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=key_expr,
            Limit=1,
        )
        items = resp.get("Items", [])
        return items[0] if items else None

    def update_bank_account_status(
        self,
        tenant_id: str,
        pey_bank_account_id: str,
        codi_status: BankAccountCodiStatus | str,
        error_message: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        status_val = codi_status.value if isinstance(codi_status, BankAccountCodiStatus) else codi_status
        update_expr = "SET #cs = :cs, #err = :err, #upd = :upd"
        names = {"#cs": "codi_status", "#err": "error_message", "#upd": "updated_at"}
        values: dict[str, Any] = {
            ":cs": status_val,
            ":err": error_message,
            ":upd": now,
        }
        if status_val == BankAccountCodiStatus.ACTIVE.value:
            update_expr += ", #act = if_not_exists(#act, :act)"
            names["#act"] = "activated_at"
            values[":act"] = now

        try:
            resp = self._table.update_item(
                Key={"PK": f"TENANT#{tenant_id}", "SK": f"BANK_ACCOUNT#{pey_bank_account_id}"},
                UpdateExpression=update_expr,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ConditionExpression="attribute_exists(PK)",
                ReturnValues="ALL_NEW",
            )
            return resp["Attributes"]
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise

    # ------------------------------------------------------------------
    # Charges & Idempotency
    # ------------------------------------------------------------------

    def get_idempotency_lock(self, tenant_id: str, idempotency_key: str) -> dict[str, Any] | None:
        resp = self._table.get_item(
            Key={"PK": f"TENANT#{tenant_id}#IDEMP#{idempotency_key}", "SK": "LOCK"}
        )
        return resp.get("Item")

    def create_charge_with_idempotency(
        self,
        tenant_id: str,
        charge_item: dict[str, Any],
        idempotency_key: str,
        request_hash: str,
    ) -> tuple[dict[str, Any], bool]:
        charge_id = charge_item["charge_id"]
        created_at = charge_item["created_at"]
        expires_at = charge_item["expires_at"]
        status = charge_item["status"]
        wc_order_id = charge_item["wc_order_id"]
        now_epoch = utc_now_epoch()

        charge_record = {
            **charge_item,
            "tenant_id": tenant_id,
            "PK": f"TENANT#{tenant_id}",
            "SK": f"CHARGE#{charge_id}",
            "GSI2PK": f"STATUS#{status}",
            "GSI2SK": f"EXPIRES#{expires_at}#{charge_id}",
            "GSI3PK": f"TENANT#{tenant_id}#STATUS#{status}",
            "GSI3SK": f"CREATED#{created_at}#{charge_id}",
        }
        order_index_record = {
            "PK": f"TENANT#{tenant_id}",
            "SK": f"ORDER#{wc_order_id}#CHARGE#{charge_id}",
            "charge_id": charge_id,
            "wc_order_id": wc_order_id,
            "status": status,
            "amount_cents": charge_item["amount_cents"],
            "created_at": created_at,
        }
        idemp_record = {
            "PK": f"TENANT#{tenant_id}#IDEMP#{idempotency_key}",
            "SK": "LOCK",
            "charge_id": charge_id,
            "request_hash": request_hash,
            "created_at": created_at,
            "ttl_epoch": now_epoch + 48 * 3600,
        }

        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": self._serialize_item(charge_record),
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": self._serialize_item(order_index_record),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": self._serialize_item(idemp_record),
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                ]
            )
            return charge_record, True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                return charge_record, False
            raise

    def get_charge(self, tenant_id: str, charge_id: str) -> dict[str, Any] | None:
        resp = self._table.get_item(Key={"PK": f"TENANT#{tenant_id}", "SK": f"CHARGE#{charge_id}"})
        return resp.get("Item")

    def put_charge_qr_image(
        self,
        tenant_id: str,
        charge_id: str,
        qr_image: str,
        ttl_epoch: int,
    ) -> None:
        self._table.put_item(
            Item={
                "PK": f"TENANT#{tenant_id}",
                "SK": f"CHARGE_QR#{charge_id}",
                "charge_id": charge_id,
                "qr_image": qr_image,
                "ttl_epoch": ttl_epoch,
            }
        )

    def get_charge_qr_image(self, tenant_id: str, charge_id: str) -> str | None:
        resp = self._table.get_item(Key={"PK": f"TENANT#{tenant_id}", "SK": f"CHARGE_QR#{charge_id}"})
        item = resp.get("Item")
        return str(item["qr_image"]) if item and item.get("qr_image") else None

    def find_charge_by_pey_qr_id(
        self, codi_qr_id: str, tenant_id: str | None = None
    ) -> dict[str, Any] | None:
        key_expr = Key("GSI1PK").eq(f"PEY_QR#{codi_qr_id}")
        if tenant_id:
            key_expr = key_expr & Key("GSI1SK").begins_with(f"TENANT#{tenant_id}#")
        resp = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=key_expr,
            Limit=1,
        )
        items = resp.get("Items", [])
        return items[0] if items else None

    def list_charges(
        self,
        tenant_id: str,
        status: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        query_text: str | None = None,
        limit: int = 25,
        cursor: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        if status:
            valid_statuses = {s.value for s in ChargeStatus}
            if status not in valid_statuses:
                raise ValueError("INVALID_STATUS")

        exclusive_start = _decode_and_validate_cursor(cursor, tenant_id=tenant_id, status=status)
        limit = max(1, min(100, limit))
        needle = query_text.strip().lower() if query_text and query_text.strip() else None

        needs_in_memory_filter = bool(needle or (not status and (date_from or date_to)))
        max_pages = 3 if needs_in_memory_filter else 1
        page_limit = 100 if needs_in_memory_filter else limit

        filtered: list[dict[str, Any]] = []
        next_key: dict[str, Any] | None = exclusive_start
        stopped_early = False

        for _ in range(max_pages):
            if status:
                key_expr = Key("GSI3PK").eq(f"TENANT#{tenant_id}#STATUS#{status}")
                if date_from and date_to:
                    key_expr = key_expr & Key("GSI3SK").between(
                        f"CREATED#{date_from}", f"CREATED#{date_to}~"
                    )
                elif date_from:
                    key_expr = key_expr & Key("GSI3SK").gte(f"CREATED#{date_from}")
                elif date_to:
                    key_expr = key_expr & Key("GSI3SK").lte(f"CREATED#{date_to}~")

                kwargs: dict[str, Any] = {
                    "IndexName": "GSI3",
                    "KeyConditionExpression": key_expr,
                    "ScanIndexForward": False,
                    "Limit": page_limit,
                    "ProjectionExpression": _CHARGE_LIST_PROJECTION,
                    "ExpressionAttributeNames": dict(_CHARGE_LIST_ATTR_NAMES),
                }
            else:
                kwargs = {
                    "KeyConditionExpression": Key("PK").eq(f"TENANT#{tenant_id}")
                    & Key("SK").begins_with("CHARGE#"),
                    "ScanIndexForward": False,
                    "Limit": page_limit,
                    "ProjectionExpression": _CHARGE_LIST_PROJECTION,
                    "ExpressionAttributeNames": dict(_CHARGE_LIST_ATTR_NAMES),
                }

            if next_key:
                kwargs["ExclusiveStartKey"] = next_key

            resp = self._table.query(**kwargs)
            rows = resp.get("Items", [])
            last_evaluated = resp.get("LastEvaluatedKey")

            for idx, row in enumerate(rows):
                created = str(row.get("created_at", ""))
                if not status:
                    if date_from and created < date_from:
                        continue
                    if date_to and created > f"{date_to}~":
                        continue
                if needle:
                    haystack = " ".join(
                        [
                            str(row.get("charge_id", "")),
                            str(row.get("wc_order_id", "")),
                            str(row.get("wc_order_number", "")),
                            str(row.get("pey_codi_qr_id", "")),
                            str(row.get("pey_transaction_id", "")),
                            str(row.get("concept", "")),
                        ]
                    ).lower()
                    if needle not in haystack:
                        continue
                filtered.append(row)
                if len(filtered) >= limit:
                    if idx < len(rows) - 1 or last_evaluated is not None:
                        stopped_early = True
                    break

            next_key = last_evaluated
            if len(filtered) >= limit or not next_key:
                break

        if stopped_early and filtered:
            last_row = filtered[-1]
            if status:
                cursor_key: dict[str, Any] | None = {
                    "PK": str(last_row["PK"]),
                    "SK": str(last_row["SK"]),
                    "GSI3PK": str(last_row["GSI3PK"]),
                    "GSI3SK": str(last_row["GSI3SK"]),
                }
            else:
                cursor_key = {
                    "PK": str(last_row["PK"]),
                    "SK": str(last_row["SK"]),
                }
            next_cursor = _encode_cursor(cursor_key)
        else:
            next_cursor = _encode_cursor(next_key)

        return filtered, next_cursor

    def transition_charge_status(
        self,
        tenant_id: str,
        charge_id: str,
        to_status: ChargeStatus,
        allowed_from: tuple[ChargeStatus, ...],
        extra_updates: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        now = utc_now_iso()
        to_val = to_status.value
        updates: dict[str, Any] = {
            **(extra_updates or {}),
            "status": to_val,
            "updated_at": now,
            "GSI2PK": f"STATUS#{to_val}",
            "GSI3PK": f"TENANT#{tenant_id}#STATUS#{to_val}",
        }
        if "pey_codi_qr_id" in updates and updates["pey_codi_qr_id"]:
            updates["GSI1PK"] = f"PEY_QR#{updates['pey_codi_qr_id']}"
            updates["GSI1SK"] = f"TENANT#{tenant_id}#CHARGE#{charge_id}"

        set_parts: list[str] = []
        names: dict[str, str] = {"#curr_status": "status"}
        values: dict[str, Any] = {}

        allowed_placeholders: list[str] = []
        for idx, st in enumerate(allowed_from):
            ph = f":from_{idx}"
            values[ph] = st.value
            allowed_placeholders.append(ph)

        for idx, (key, val) in enumerate(updates.items()):
            name_ph = f"#u_{idx}"
            val_ph = f":u_{idx}"
            names[name_ph] = key
            values[val_ph] = val
            set_parts.append(f"{name_ph} = {val_ph}")

        try:
            resp = self._table.update_item(
                Key={"PK": f"TENANT#{tenant_id}", "SK": f"CHARGE#{charge_id}"},
                UpdateExpression="SET " + ", ".join(set_parts),
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ConditionExpression=f"attribute_exists(PK) AND #curr_status IN ({', '.join(allowed_placeholders)})",
                ReturnValues="ALL_NEW",
            )
            return resp["Attributes"], True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                latest = self.get_charge(tenant_id, charge_id)
                return latest, False
            raise

    def claim_check_turn(
        self,
        tenant_id: str,
        charge_id: str,
        min_interval_seconds: int = 10,
    ) -> bool:
        now = utc_now_epoch()
        cutoff = now - max(0, min_interval_seconds)
        try:
            self._table.update_item(
                Key={"PK": f"TENANT#{tenant_id}", "SK": f"CHARGE#{charge_id}"},
                UpdateExpression="SET #lca = :now",
                ExpressionAttributeNames={"#lca": "last_checked_epoch"},
                ExpressionAttributeValues={":now": now, ":cutoff": cutoff},
                ConditionExpression="attribute_exists(PK) AND (attribute_not_exists(#lca) OR #lca <= :cutoff)",
            )
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise

    def record_overpayment(
        self,
        tenant_id: str,
        charge_id: str,
        pey_transaction_id: str,
        amount_cents: int,
        paid_at: str | None,
    ) -> bool:
        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": self._serialize_item(
                                {
                                    "PK": f"TENANT#{tenant_id}#OVERPAY#{pey_transaction_id}",
                                    "SK": "EVENT",
                                    "charge_id": charge_id,
                                    "pey_transaction_id": pey_transaction_id,
                                    "amount_cents": amount_cents,
                                    "paid_at": paid_at,
                                    "recorded_at": utc_now_iso(),
                                }
                            ),
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": self._serialize_item(
                                {"PK": f"TENANT#{tenant_id}", "SK": f"CHARGE#{charge_id}"}
                            ),
                            "UpdateExpression": "ADD overpayment_count :one SET updated_at = :upd",
                            "ExpressionAttributeValues": self._serialize_item(
                                {":one": 1, ":upd": utc_now_iso()}
                            ),
                        }
                    },
                ]
            )
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                return False
            raise

    def update_charge_callback_status(
        self,
        tenant_id: str,
        charge_id: str,
        status: CallbackDeliveryStatus,
        error: str | None = None,
    ) -> None:
        self._table.update_item(
            Key={"PK": f"TENANT#{tenant_id}", "SK": f"CHARGE#{charge_id}"},
            UpdateExpression="SET wp_callback_status = :st, wp_callback_error = :err, updated_at = :upd",
            ExpressionAttributeValues={
                ":st": status.value,
                ":err": error,
                ":upd": utc_now_iso(),
            },
        )

    def list_charges_for_reconciliation(
        self,
        status: ChargeStatus,
        limit: int = 25,
        max_expires_iso: str | None = None,
    ) -> list[dict[str, Any]]:
        key_expr = Key("GSI2PK").eq(f"STATUS#{status.value}")
        if max_expires_iso:
            key_expr = key_expr & Key("GSI2SK").lte(f"EXPIRES#{max_expires_iso}~")
        resp = self._table.query(
            IndexName="GSI2",
            KeyConditionExpression=key_expr,
            ScanIndexForward=True,
            Limit=limit,
        )
        return resp.get("Items", [])

    # ------------------------------------------------------------------
    # Webhooks idempotency
    # ------------------------------------------------------------------

    def claim_webhook_event(
        self,
        tenant_id: str,
        webhook_id: str,
        event_type: str | None,
        payload: dict[str, Any],
    ) -> bool:
        now_epoch = utc_now_epoch()
        try:
            self._table.put_item(
                Item={
                    "PK": f"TENANT#{tenant_id}#WH#{webhook_id}",
                    "SK": "EVENT",
                    "tenant_id": tenant_id,
                    "webhook_id": webhook_id,
                    "event_type": event_type,
                    "processing_status": "PROCESSING",
                    "payload_sanitized": _dynamodb_safe(sanitize_for_log(payload)),
                    "received_at": utc_now_iso(),
                    "ttl_epoch": now_epoch + 90 * 86400,
                },
                ConditionExpression="attribute_not_exists(PK) OR processing_status = :failed",
                ExpressionAttributeValues={":failed": "FAILED"},
            )
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise

    def mark_webhook_event_processed(
        self,
        tenant_id: str,
        webhook_id: str,
        error: str | None = None,
    ) -> None:
        status = "FAILED" if error else "PROCESSED"
        self._table.update_item(
            Key={"PK": f"TENANT#{tenant_id}#WH#{webhook_id}", "SK": "EVENT"},
            UpdateExpression="SET processing_status = :st, processed_at = :pa, #err = :err",
            ExpressionAttributeNames={"#err": "error"},
            ExpressionAttributeValues={
                ":st": status,
                ":pa": utc_now_iso(),
                ":err": error,
            },
        )

    # ------------------------------------------------------------------
    # Daily metrics & audit logs
    # ------------------------------------------------------------------

    def increment_daily_metric(
        self,
        tenant_id: str,
        day_iso: str,
        confirmed_delta: int = 0,
        confirmed_cents_delta: int = 0,
        pending_delta: int = 0,
        failed_delta: int = 0,
        expired_delta: int = 0,
    ) -> None:
        self._table.update_item(
            Key={"PK": f"TENANT#{tenant_id}#METRICS", "SK": f"DAY#{day_iso}"},
            UpdateExpression=(
                "ADD confirmed_count :cc, confirmed_cents :cm, "
                "pending_count :pc, failed_count :fc, expired_count :ec"
            ),
            ExpressionAttributeValues={
                ":cc": confirmed_delta,
                ":cm": confirmed_cents_delta,
                ":pc": pending_delta,
                ":fc": failed_delta,
                ":ec": expired_delta,
            },
        )

    def get_daily_metrics(
        self,
        tenant_id: str,
        start_day_iso: str,
        end_day_iso: str,
    ) -> list[dict[str, Any]]:
        resp = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"TENANT#{tenant_id}#METRICS")
            & Key("SK").between(f"DAY#{start_day_iso}", f"DAY#{end_day_iso}"),
        )
        return resp.get("Items", [])

    def record_charge_transition_metric(
        self,
        tenant_id: str,
        from_status: ChargeStatus,
        to_status: ChargeStatus,
        created_day_iso: str,
        paid_day_iso: str | None = None,
        confirmed_cents: int = 0,
    ) -> None:
        """Atomically move daily metric counts when a charge transitions between statuses."""
        prev_pending = -1 if from_status == ChargeStatus.AWAITING_PAYMENT else 0
        prev_expired = -1 if from_status == ChargeStatus.EXPIRED else 0
        prev_failed = -1 if from_status == ChargeStatus.CANCELLED else 0

        if to_status == ChargeStatus.CONFIRMED:
            target_day = paid_day_iso or created_day_iso
            if target_day == created_day_iso:
                self.increment_daily_metric(
                    tenant_id=tenant_id,
                    day_iso=created_day_iso,
                    confirmed_delta=1,
                    confirmed_cents_delta=confirmed_cents,
                    pending_delta=prev_pending,
                    failed_delta=prev_failed,
                    expired_delta=prev_expired,
                )
            else:
                if prev_pending or prev_failed or prev_expired:
                    self.increment_daily_metric(
                        tenant_id=tenant_id,
                        day_iso=created_day_iso,
                        pending_delta=prev_pending,
                        failed_delta=prev_failed,
                        expired_delta=prev_expired,
                    )
                self.increment_daily_metric(
                    tenant_id=tenant_id,
                    day_iso=target_day,
                    confirmed_delta=1,
                    confirmed_cents_delta=confirmed_cents,
                )
            return

        new_expired = 1 if to_status == ChargeStatus.EXPIRED else 0
        new_failed = (
            1
            if to_status in (ChargeStatus.FAILED, ChargeStatus.CANCELLED, ChargeStatus.UNDER_REVIEW)
            else 0
        )
        self.increment_daily_metric(
            tenant_id=tenant_id,
            day_iso=created_day_iso,
            pending_delta=prev_pending,
            failed_delta=prev_failed + new_failed,
            expired_delta=prev_expired + new_expired,
        )

    def count_charges_by_status(
        self,
        tenant_id: str,
        status: ChargeStatus,
        start_day_iso: str,
        end_day_iso: str,
        max_pages: int = 20,
    ) -> int:
        """Count charges for a tenant and status in a date range using GSI3."""
        total = 0
        next_key: dict[str, Any] | None = None
        for _ in range(max_pages):
            kwargs: dict[str, Any] = {
                "IndexName": "GSI3",
                "Select": "COUNT",
                "KeyConditionExpression": Key("GSI3PK").eq(
                    f"TENANT#{tenant_id}#STATUS#{status.value}"
                )
                & Key("GSI3SK").between(
                    f"CREATED#{start_day_iso}",
                    f"CREATED#{end_day_iso}~",
                ),
            }
            if next_key:
                kwargs["ExclusiveStartKey"] = next_key
            resp = self._table.query(**kwargs)
            total += int(resp.get("Count", 0))
            next_key = resp.get("LastEvaluatedKey")
            if not next_key:
                break
        return total

    def write_audit_log(
        self,
        tenant_id: str,
        actor: str,
        action: str,
        target_id: str | None,
        result: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        now_iso = utc_now_iso()
        event_id = new_ulid()
        self._table.put_item(
            Item={
                "PK": f"TENANT#{tenant_id}#AUDIT",
                "SK": f"{now_iso}#{event_id}",
                "event_id": event_id,
                "tenant_id": tenant_id,
                "timestamp": now_iso,
                "actor": actor,
                "action": action,
                "target_id": target_id,
                "result": result,
                "details": _dynamodb_safe(sanitize_for_log(details or {})),
                "ttl_epoch": utc_now_epoch() + 365 * 86400,
            }
        )

    def list_audit_logs(self, tenant_id: str, limit: int = 50) -> list[dict[str, Any]]:
        resp = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"TENANT#{tenant_id}#AUDIT"),
            ScanIndexForward=False,
            Limit=max(1, min(200, limit)),
        )
        return resp.get("Items", [])

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_item(item: dict[str, Any]) -> dict[str, Any]:
        return {k: _TYPE_SERIALIZER.serialize(_dynamodb_safe(v)) for k, v in item.items()}
