from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from src.app_logger import get_app_logger
from src.config import get_settings
from src.core.database import Database, create_schema
from src.observability import instrument_app, setup_logging
from src.routers.documents import router as documents_router
from src.routers.events import router as events_router
from src.routers.health import router as health_router
from src.routers.participants import router as participants_router
from src.routers.plan import router as plan_router
from src.routers.reports import router as reports_router
from src.services.ai_client import AiClient
from src.services.files_client import FilesClient
from src.services.logs_client import LogsClient
from src.services.proactive_client import ProactiveClient
from src.services.proactive_sync import ProactiveSync
from src.services.users_client import UsersClient
from src.services.integration_jobs import IntegrationWorker
from src.services.curator_reports import CuratorReportWorker

setup_logging("events-service")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    database = Database(settings.database_url)
    app.state.database = database

    # На PostgreSQL схему создаёт миграция; на SQLite (тесты) её нет, и таблицы
    # поднимаются из метаданных.
    if database.engine.dialect.name != "postgresql":
        await create_schema(database.engine)

    app.state.users_client = UsersClient.from_settings(settings)
    app.state.files_client = FilesClient.from_settings(settings)
    app.state.logs_client = LogsClient.from_settings(settings)
    app.state.ai_client = AiClient.from_settings(settings)
    app.state.proactive_client = ProactiveClient.from_settings(settings)
    proactive_sync = ProactiveSync(
        database, lambda: getattr(app.state, "proactive_client", None)
    )
    proactive_sync.install()
    app.state.proactive_sync = proactive_sync
    integration = IntegrationWorker(database,settings,app.state.files_client,app.state.users_client,app.state.ai_client)
    app.state.integration_worker = integration
    integration.start()
    curator_reports = CuratorReportWorker(database, settings, app.state.files_client, app.state.users_client)
    app.state.curator_report_worker = curator_reports
    curator_reports.start()
    from src.services.event_news import NewsEditorWorker
    news_editor=NewsEditorWorker(database,settings,app.state.files_client)
    news_editor.start()

    if not settings.internal_service_token.strip():
        logger.warning(
            "INTERNAL_SERVICE_TOKEN is empty -- calls to users-service and "
            "files-service will be rejected by them"
        )

    logger.info("events-service ready")

    try:
        yield
    finally:
        await news_editor.close()
        await curator_reports.close()
        await integration.close()
        await proactive_sync.drain()
        proactive_sync.uninstall()
        await app.state.proactive_client.close()
        await app.state.users_client.close()
        await app.state.files_client.close()
        await app.state.logs_client.close()
        if app.state.ai_client is not None:
            await app.state.ai_client.close()
        get_app_logger().close()
        await database.dispose()


app = FastAPI(title="Events Service", root_path="/api/events", lifespan=lifespan)

from src.routers.student_selection import router as student_selection_router

app.include_router(student_selection_router)
from src.routers.event_activity import router as event_activity_router

app.include_router(event_activity_router)
app.include_router(health_router)
app.include_router(events_router)
app.include_router(documents_router)
app.include_router(participants_router)
app.include_router(plan_router)
app.include_router(reports_router)
from src.routers.event_news import router as news_router,internal as news_internal_router
app.include_router(news_router)
app.include_router(news_internal_router)

instrument_app(app)
