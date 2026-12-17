from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from src.app_logger import get_app_logger
from src.config import get_settings
from src.core.database import Database, create_schema
from src.observability import instrument_app, setup_logging
from src.routers.action_logs import router as action_logs_router
from src.routers.health import router as health_router
from src.routers.internal import router as internal_router
from src.routers.webhook_logs import router as webhook_logs_router

setup_logging("logs-service")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()

    app.state.database = None
    if settings.database_url:
        database = Database(settings.database_url)
        if database.engine.dialect.name != "postgresql":
            await create_schema(database.engine)
        app.state.database = database
    else:
        logger.warning(
            "DATABASE_URL is not set -- log read endpoints will return empty results"
        )

    logger.info(
        "logs-service ready, db=%s rabbitmq=%s",
        bool(settings.database_url),
        bool(settings.rabbitmq_url),
    )

    try:
        yield
    finally:
        get_app_logger().close()
        if app.state.database is not None:
            await app.state.database.dispose()


app = FastAPI(title="Logs Service", root_path="/api/logs", lifespan=lifespan)

app.include_router(health_router)
app.include_router(action_logs_router)
app.include_router(internal_router)
app.include_router(webhook_logs_router)

instrument_app(app)
