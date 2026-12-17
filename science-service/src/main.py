from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import APIRouter, FastAPI

from src.app_logger import get_app_logger
from src.config import get_settings
from src.core.database import Database, create_schema
from src.observability import instrument_app, setup_logging
from src.routers.found import router as found_router
from src.routers.me import router as me_router
from src.routers.publications import router as publications_router
from src.routers.search import router as search_router
from src.services.users_client import UsersClient

setup_logging("science-service")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    database = Database(settings.database_url)
    app.state.database = database
    # На PostgreSQL схему создаёт миграция; на SQLite (тесты) -- метаданные.
    if database.engine.dialect.name != "postgresql":
        await create_schema(database.engine)
    app.state.users_client = UsersClient.from_settings(settings)
    if not settings.internal_service_token.strip():
        logger.warning("INTERNAL_SERVICE_TOKEN is empty -- users-service will reject internal calls")
    logger.info("science-service ready")
    try:
        yield
    finally:
        await app.state.users_client.close()
        get_app_logger().close()
        await database.dispose()


health_router = APIRouter(tags=["health"])


@health_router.get("/health")
async def health():
    settings = get_settings()
    # Соседи не пингуются: health говорит о самом сервисе.
    return {
        "status": "ok",
        "users_service": bool(settings.users_service_url),
        "openalex_ror": settings.openalex_ror,
    }


app = FastAPI(title="Science Service", root_path="/api/science", lifespan=lifespan)

app.include_router(health_router)
app.include_router(me_router)
app.include_router(publications_router)
app.include_router(found_router)
app.include_router(search_router)

instrument_app(app)
