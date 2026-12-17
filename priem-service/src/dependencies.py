from __future__ import annotations

from application.interfaces.repositories import (
    HistoricalRepositoryProtocol,
    SnapshotRepositoryProtocol,
    SourceRepositoryProtocol,
)
from application.services.bot_application_service import BotApplicationService
from application.services.comparison_application_service import (
    ComparisonApplicationService,
)
from application.services.export_application_service import ExportApplicationService
from application.services.health_application_service import HealthApplicationService
from application.services.historical_application_service import (
    HistoricalApplicationService,
)
from application.services.report_recipients import ReportRecipients
from application.services.site_update_application_service import (
    SiteUpdateApplicationService,
)
from application.services.source_application_service import SourceApplicationService
from application.services.stats_application_service import StatsApplicationService
from application.services.sync_application_service import SyncApplicationService
from infrastructure.repositories.action_log_repository import ActionLogRepository
from infrastructure.repositories.bot_settings_repository import BotSettingsRepository
from infrastructure.repositories.historical_repository import HistoricalRepository
from infrastructure.repositories.site_update_repository import SiteUpdateRepository
from infrastructure.repositories.snapshot_repository import (
    PaidSnapshotRepository,
    SnapshotRepository,
)
from infrastructure.repositories.source_repository import SourceRepository
from infrastructure.clients.max_client import MaxClient
from infrastructure.clients.mirea_client import MireaClient
from infrastructure.clients.users_client import UsersClient


def get_source_repository() -> SourceRepositoryProtocol:
    return SourceRepository()


def get_snapshot_repository() -> SnapshotRepositoryProtocol:
    return SnapshotRepository()


def get_paid_snapshot_repository() -> SnapshotRepositoryProtocol:
    return PaidSnapshotRepository()


def get_action_log_repository() -> ActionLogRepository:
    return ActionLogRepository()


def get_bot_settings_repository() -> BotSettingsRepository:
    return BotSettingsRepository()


def get_site_update_repository() -> SiteUpdateRepository:
    return SiteUpdateRepository()


def get_historical_repository() -> HistoricalRepositoryProtocol:
    return HistoricalRepository()


def get_max_client() -> MaxClient:
    return MaxClient()


def get_users_client() -> UsersClient:
    return UsersClient()


def get_report_recipients() -> ReportRecipients:
    return ReportRecipients(role_directory=get_users_client())


def get_source_application_service() -> SourceApplicationService:
    return SourceApplicationService(
        source_repository=get_source_repository(),
        client=MireaClient(),
    )


def get_stats_application_service() -> StatsApplicationService:
    return StatsApplicationService(
        snapshot_repository=get_snapshot_repository(),
        source_repository=get_source_repository(),
    )


def get_paid_stats_application_service() -> StatsApplicationService:
    # Тот же сервис статистики, но поверх срезов платного приёма.
    return StatsApplicationService(
        snapshot_repository=get_paid_snapshot_repository(),
        source_repository=get_source_repository(),
    )


def get_comparison_application_service() -> ComparisonApplicationService:
    return ComparisonApplicationService(
        snapshot_repository=get_snapshot_repository(),
        historical_repository=get_historical_repository(),
        source_repository=get_source_repository(),
    )


def get_paid_comparison_application_service() -> ComparisonApplicationService:
    # Тот же сервис сравнения, но поверх срезов платного приёма и платковых
    # baseline (admission_type="paid") с платковым набором метрик.
    from domain.comparison import PAID_METRIC_KEYS

    return ComparisonApplicationService(
        snapshot_repository=get_paid_snapshot_repository(),
        historical_repository=get_historical_repository(),
        source_repository=get_source_repository(),
        metric_keys=PAID_METRIC_KEYS,
        admission_type="paid",
    )


def get_historical_application_service() -> HistoricalApplicationService:
    return HistoricalApplicationService(get_historical_repository())


def get_export_application_service() -> ExportApplicationService:
    return ExportApplicationService(
        snapshot_repository=get_snapshot_repository(),
        source_repository=get_source_repository(),
        historical_repository=get_historical_repository(),
        paid_snapshot_repository=get_paid_snapshot_repository(),
    )


def get_site_update_application_service() -> SiteUpdateApplicationService:
    return SiteUpdateApplicationService(
        site_update_repository=get_site_update_repository(),
        source_repository=get_source_repository(),
        export_service=get_export_application_service(),
        action_log_repository=get_action_log_repository(),
        bot_settings_repository=get_bot_settings_repository(),
        max_client=get_max_client(),
        report_recipients=get_report_recipients(),
    )


def get_bot_application_service() -> BotApplicationService:
    return BotApplicationService(
        export_service=get_export_application_service(),
        action_log_repository=get_action_log_repository(),
        bot_settings_repository=get_bot_settings_repository(),
        max_client=get_max_client(),
        report_recipients=get_report_recipients(),
    )


def get_sync_application_service() -> SyncApplicationService:
    return SyncApplicationService(
        source_repository=get_source_repository(),
        snapshot_repository=get_snapshot_repository(),
        action_log_repository=get_action_log_repository(),
        client=MireaClient(),
        paid_snapshot_repository=get_paid_snapshot_repository(),
    )


def get_health_application_service() -> HealthApplicationService:
    return HealthApplicationService(
        snapshot_repository=get_snapshot_repository(),
    )
