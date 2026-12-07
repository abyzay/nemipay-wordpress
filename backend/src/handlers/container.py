"""Dependency container with lazy singletons reused across warm Lambda invocations."""

from __future__ import annotations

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


class AppContainer:
    """Lazy-initialized dependency container so lightweight Lambdas skip unused SDK clients."""

    def __init__(
        self,
        settings: Settings,
        repo: DynamoDBRepository | None = None,
        secrets_repo: SecretsRepository | None = None,
        pey_client: PeyClient | None = None,
        wp_callback_client: WpCallbackClient | None = None,
        enqueuer: CallbackEnqueuer | None = None,
    ) -> None:
        self.settings = settings
        self._repo = repo
        self._secrets_repo = secrets_repo
        self._pey_client = pey_client
        self._wp_callback_client = wp_callback_client
        self._enqueuer = enqueuer
        self._reconcile_service: ReconcileService | None = None
        self._tenant_service: TenantService | None = None
        self._charge_service: ChargeService | None = None
        self._webhook_service: WebhookService | None = None
        self._analytics_service: AnalyticsService | None = None

    @property
    def repo(self) -> DynamoDBRepository:
        if self._repo is None:
            self._repo = DynamoDBRepository(
                table_name=self.settings.dynamodb_table_name,
                region_name=self.settings.aws_region,
                endpoint_url=self.settings.dynamodb_endpoint_url,
            )
        return self._repo

    @property
    def secrets_repo(self) -> SecretsRepository:
        if self._secrets_repo is None:
            self._secrets_repo = SecretsRepository(
                env=self.settings.env,
                region_name=self.settings.aws_region,
                kms_key_id=self.settings.kms_key_id,
                endpoint_url=self.settings.secrets_endpoint_url,
                cache_ttl_seconds=self.settings.secret_cache_ttl_seconds,
            )
        return self._secrets_repo

    @property
    def pey_client(self) -> PeyClient:
        if self._pey_client is None:
            self._pey_client = PeyClient(base_url=self.settings.pey_base_url)
        return self._pey_client

    @property
    def wp_callback_client(self) -> WpCallbackClient:
        if self._wp_callback_client is None:
            self._wp_callback_client = WpCallbackClient(
                allow_insecure_local=self.settings.allow_insecure_local_callbacks
            )
        return self._wp_callback_client

    @property
    def enqueuer(self) -> CallbackEnqueuer:
        if self._enqueuer is None:
            self._enqueuer = CallbackEnqueuer(
                queue_url=self.settings.wp_callback_queue_url,
                region_name=self.settings.aws_region,
                endpoint_url=self.settings.sqs_endpoint_url,
            )
        return self._enqueuer

    @enqueuer.setter
    def enqueuer(self, value: CallbackEnqueuer) -> None:
        self._enqueuer = value

    @property
    def reconcile_service(self) -> ReconcileService:
        if self._reconcile_service is None:
            self._reconcile_service = ReconcileService(
                repo=self.repo,
                secrets_repo=self.secrets_repo,
                pey_client=self.pey_client,
                enqueuer=self.enqueuer,
            )
        return self._reconcile_service

    @property
    def tenant_service(self) -> TenantService:
        if self._tenant_service is None:
            self._tenant_service = TenantService(
                settings=self.settings,
                repo=self.repo,
                secrets_repo=self.secrets_repo,
                pey_client=self.pey_client,
            )
        return self._tenant_service

    @property
    def charge_service(self) -> ChargeService:
        if self._charge_service is None:
            self._charge_service = ChargeService(
                settings=self.settings,
                repo=self.repo,
                secrets_repo=self.secrets_repo,
                pey_client=self.pey_client,
                reconcile_service=self.reconcile_service,
            )
        return self._charge_service

    @property
    def webhook_service(self) -> WebhookService:
        if self._webhook_service is None:
            self._webhook_service = WebhookService(
                repo=self.repo,
                secrets_repo=self.secrets_repo,
                enqueuer=self.enqueuer,
            )
        return self._webhook_service

    @property
    def analytics_service(self) -> AnalyticsService:
        if self._analytics_service is None:
            self._analytics_service = AnalyticsService(repo=self.repo)
        return self._analytics_service

    @classmethod
    def build(cls, settings: Settings | None = None, enqueuer: CallbackEnqueuer | None = None) -> AppContainer:
        cfg = settings or Settings.from_env()
        return cls(settings=cfg, enqueuer=enqueuer)


_DEFAULT_CONTAINER: AppContainer | None = None


def get_container() -> AppContainer:
    global _DEFAULT_CONTAINER
    if _DEFAULT_CONTAINER is None:
        _DEFAULT_CONTAINER = AppContainer.build()
    return _DEFAULT_CONTAINER


def reset_container() -> None:
    global _DEFAULT_CONTAINER
    _DEFAULT_CONTAINER = None
