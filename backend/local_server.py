"""Local FastAPI adapter routing HTTP requests to the exact AWS Lambda handlers and Authorizer.

Intended exclusively for local development against DynamoDB Local and Docker WordPress.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from config import Settings
from handlers import analytics, authorizer, charges, pey_webhook, tenants
from handlers.container import AppContainer
from models.api import WpCallbackMessage
from repositories.secrets_repo import TenantSecrets
from services.webhook_service import CallbackEnqueuer


class LocalFileSecretsClient:
    """File-backed Secrets Manager drop-in for local Docker development without AWS."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if not self._path.exists():
            self._path.write_text("{}", encoding="utf-8")

    def _read(self) -> dict[str, str]:
        return json.loads(self._path.read_text(encoding="utf-8"))

    def _write(self, data: dict[str, str]) -> None:
        self._path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def create_secret(self, Name: str, SecretString: str, **kwargs: Any) -> dict[str, str]:
        store = self._read()
        store[Name] = SecretString
        self._write(store)
        return {"ARN": f"arn:local:secretsmanager:{Name}"}

    def put_secret_value(self, SecretId: str, SecretString: str) -> dict[str, str]:
        store = self._read()
        store[SecretId] = SecretString
        self._write(store)
        return {"ARN": f"arn:local:secretsmanager:{SecretId}"}

    def get_secret_value(self, SecretId: str) -> dict[str, str]:
        from botocore.exceptions import ClientError

        store = self._read()
        if SecretId not in store:
            raise ClientError(
                {"Error": {"Code": "ResourceNotFoundException", "Message": "Not found"}},
                "GetSecretValue",
            )
        return {"SecretString": store[SecretId]}


def build_local_container() -> AppContainer:
    os.environ.setdefault("ENV", "local")
    os.environ.setdefault("ALLOW_INSECURE_LOCAL_CALLBACKS", "true")
    os.environ.setdefault("DYNAMODB_ENDPOINT_URL", "http://localhost:8000")
    os.environ.setdefault("API_PUBLIC_BASE_URL", "http://localhost:8001")
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "local")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "local")

    settings = Settings.from_env()
    container = AppContainer.build(settings=settings)

    local_secrets_file = Path(__file__).resolve().parent / ".local_secrets.json"
    container.secrets_repo._client = LocalFileSecretsClient(local_secrets_file)
    container.repo.ensure_table_exists()

    def _dispatch_immediately(msg: WpCallbackMessage) -> None:
        profile = container.repo.get_tenant_profile(msg.tenantId)
        secrets = container.secrets_repo.get_tenant_secrets(msg.tenantId)
        if not profile or not secrets:
            return
        try:
            container.wp_callback_client.send_callback(
                site_url=str(profile["site_url"]),
                tenant_id=msg.tenantId,
                callback_secret=secrets.wp_callback_secret_current,
                payload=msg.model_dump(),
            )
        except Exception as exc:
            print(f"[local_server] WP callback failed: {exc}")

    enqueuer = CallbackEnqueuer(local_sink=_dispatch_immediately)
    container.enqueuer = enqueuer
    container.webhook_service._enqueuer = enqueuer
    container.reconcile_service._enqueuer = enqueuer
    return container


app = FastAPI(title="NemiPay Local Lambda Router", version="0.1.0")
_container = build_local_container()


async def _to_apigw_event(request: Request, path_params: dict[str, str] | None = None) -> dict[str, Any]:
    raw_body = (await request.body()).decode("utf-8")
    return {
        "httpMethod": request.method,
        "path": request.url.path,
        "headers": dict(request.headers),
        "queryStringParameters": dict(request.query_params) or None,
        "pathParameters": path_params or None,
        "body": raw_body,
        "isBase64Encoded": False,
        "requestContext": {"stage": "local"},
    }


def _authorize(event: dict[str, Any]) -> dict[str, Any] | None:
    policy = authorizer.authorize_event(event, _container)
    statements = policy.get("policyDocument", {}).get("Statement", [])
    if not statements or statements[0].get("Effect") != "Allow":
        return None
    event["requestContext"]["authorizer"] = policy.get("context", {})
    return event


def _from_lambda_response(resp: dict[str, Any]) -> Response:
    return Response(
        content=resp.get("body", ""),
        status_code=int(resp.get("statusCode", 200)),
        headers=resp.get("headers") or {"Content-Type": "application/json"},
    )


@app.post("/v1/tenants/register")
async def register_tenant(request: Request) -> Response:
    event = await _to_apigw_event(request)
    return _from_lambda_response(tenants.dispatch(event, _container))


@app.api_route("/v1/tenants/me/{subpath:path}", methods=["GET", "POST", "PUT"])
async def tenant_routes(subpath: str, request: Request) -> Response:
    event = await _to_apigw_event(request)
    if not _authorize(event):
        return Response(content='{"error":{"code":"UNAUTHORIZED","message":"Forbidden"}}', status_code=403)
    if subpath == "analytics/summary":
        return _from_lambda_response(analytics.dispatch(event, _container))
    if subpath.startswith("charges"):
        parts = subpath.split("/")
        if len(parts) >= 2 and parts[1]:
            event["pathParameters"] = {"charge_id": parts[1]}
        return _from_lambda_response(charges.dispatch(event, _container))
    return _from_lambda_response(tenants.dispatch(event, _container))


@app.post("/v1/webhooks/pey/{webhook_token}")
async def pey_webhook_route(webhook_token: str, request: Request) -> Response:
    event = await _to_apigw_event(request, path_params={"webhook_token": webhook_token})
    return _from_lambda_response(pey_webhook.dispatch(event, _container))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.getenv("LOCAL_SERVER_HOST", "127.0.0.1"), port=8001)
