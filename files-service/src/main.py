from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from src.app_logger import get_app_logger
from src.config import get_settings
from src.core.database import Database, create_schema
from src.observability import instrument_app, setup_logging
from src.repositories.nextcloud_storage import NextCloudStorage
from src.repositories.s3_storage import S3Storage
from src.routers.files import router as files_router
from src.routers.health import router as health_router
from src.routers.internal import router as internal_router

setup_logging("files-service")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    database = Database(settings.database_url)
    app.state.database = database

    if database.engine.dialect.name != "postgresql":
        await create_schema(database.engine)

    app.state.s3_storage = S3Storage(
        endpoint_url=settings.s3_endpoint,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    if not app.state.s3_storage.configured:
        logger.warning(
            "S3 is not configured -- every upload/download will fail until S3_* are set"
        )

    app.state.nextcloud_storage = NextCloudStorage(
        base_url=settings.nextcloud_base_url,
        username=settings.nextcloud_user,
        app_password=settings.nextcloud_app_password,
        root_path=settings.nextcloud_root_path,
        public_share=settings.nextcloud_public_share,
        share_token=settings.nextcloud_share_token,
        share_password=settings.nextcloud_share_password,
        timeout=settings.nextcloud_timeout_seconds,
    )
    if not app.state.nextcloud_storage.configured:
        logger.warning(
            "NextCloud is not configured -- event documents cannot be uploaded "
            "until NEXTCLOUD_* are set"
        )

    logger.info("files-service ready")

    try:
        yield
    finally:
        await app.state.s3_storage.close()
        await app.state.nextcloud_storage.close()
        get_app_logger().close()
        await database.dispose()


app = FastAPI(title="Files Service", root_path="/api/files", lifespan=lifespan)

from src.routers.curator_reports import router as curator_reports_router

app.include_router(curator_reports_router)
app.include_router(health_router)
app.include_router(files_router)
app.include_router(internal_router)

instrument_app(app)
