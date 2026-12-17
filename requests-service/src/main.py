from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from src.app_logger import get_app_logger
from src.config import get_settings
from src.core.database import Database, create_schema
from src.observability import instrument_app, setup_logging
from src.routers.health import router as health_router
from src.routers.requests import router as requests_router
from src.services.files_client import FilesClient
from src.services.proactive_client import ProactiveClient
from src.services.sender_client import SenderClient
from src.services.users_client import UsersClient

setup_logging("requests-service")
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
    app.state.sender_client = SenderClient.from_settings(settings)
    app.state.proactive_client = ProactiveClient.from_settings(settings)

    if not settings.internal_service_token.strip():
        logger.warning(
            "INTERNAL_SERVICE_TOKEN is empty -- calls to users-service, "
            "files-service, sender-service and proactive-students will be rejected by them"
        )

    logger.info("requests-service ready")

    try:
        yield
    finally:
        await app.state.users_client.close()
        await app.state.files_client.close()
        await app.state.sender_client.close()
        await app.state.proactive_client.close()
        get_app_logger().close()
        await database.dispose()


app = FastAPI(title="Requests Service", root_path="/api/requests", lifespan=lifespan)

app.include_router(health_router)
app.include_router(requests_router)

instrument_app(app)
