"""Dependency container with lazy singletons reused across warm Lambda invocations."""

from __future__ import annotations

from dataclasses import dataclass

from config import Settings
from integrations.pey_client import PeyClient
from integrations.wp_callback_client import WpCallbackClient
from repositories.dynamodb_repo import DynamoDBRepository
from repositories.secrets_repo import SecretsRepository
from services.analytics_service import AnalyticsService
from services.charge_service import ChargeService
from services.reconcile_service import ReconcileService
from services.tenant_service import TenantService
from services.webhook_service import CallbackEnqueuer, WebhookService


@dataclass
class AppContainer:
    settings: Settings
    repo: DynamoDBRepository
    secrets_repo: SecretsRepository
    pey_client: PeyClient
    wp_callback_client: WpCallbackClient
    enqueuer: CallbackEnqueuer
    reconcile_service: ReconcileService
    tenant_service: TenantService
    charge_service: ChargeService
    webhook_service: WebhookService
    analytics_service: AnalyticsService

    @classmethod
    def build(cls, settings: Settings | None = None, enqueuer: CallbackEnqueuer | None = None) -> AppContainer:
        cfg = settings or Settings.from_env()
        repo = DynamoDBRepository(
            table_name=cfg.dynamodb_table_name,
            region_name=cfg.aws_region,
            endpoint_url=cfg.dynamodb_endpoint_url,
        )
        secrets_repo = SecretsRepository(
            env=cfg.env,
            region_name=cfg.aws_region,
            kms_key_id=cfg.kms_key_id,
            endpoint_url=cfg.secrets_endpoint_url,
            cache_ttl_seconds=cfg.secret_cache_ttl_seconds,
        )
        pey_client = PeyClient(base_url=cfg.pey_base_url)
        wp_callback_client = WpCallbackClient(
            allow_insecure_local=cfg.allow_insecure_local_callbacks
        )
        cb_enqueuer = enqueuer or CallbackEnqueuer(
            queue_url=cfg.wp_callback_queue_url,
            region_name=cfg.aws_region,
            endpoint_url=cfg.sqs_endpoint_url,
        )
        reconcile_service = ReconcileService(
            repo=repo,
            secrets_repo=secrets_repo,
            pey_client=pey_client,
            enqueuer=cb_enqueuer,
        )
        tenant_service = TenantService(
            settings=cfg,
            repo=repo,
            secrets_repo=secrets_repo,
            pey_client=pey_client,
        )
        charge_service = ChargeService(
            settings=cfg,
            repo=repo,
            secrets_repo=secrets_repo,
            pey_client=pey_client,
            reconcile_service=reconcile_service,
        )
        webhook_service = WebhookService(
            repo=repo,
            secrets_repo=secrets_repo,
            enqueuer=cb_enqueuer,
        )
        analytics_service = AnalyticsService(repo=repo)
        return cls(
            settings=cfg,
            repo=repo,
            secrets_repo=secrets_repo,
            pey_client=pey_client,
            wp_callback_client=wp_callback_client,
            enqueuer=cb_enqueuer,
            reconcile_service=reconcile_service,
            tenant_service=tenant_service,
            charge_service=charge_service,
            webhook_service=webhook_service,
            analytics_service=analytics_service,
        )


_DEFAULT_CONTAINER: AppContainer | None = None


def get_container() -> AppContainer:
    global _DEFAULT_CONTAINER
    if _DEFAULT_CONTAINER is None:
        _DEFAULT_CONTAINER = AppContainer.build()
    return _DEFAULT_CONTAINER


def reset_container() -> None:
    global _DEFAULT_CONTAINER
    _DEFAULT_CONTAINER = None
