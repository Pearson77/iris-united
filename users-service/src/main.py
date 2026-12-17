from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.routers.audience import router as audience_router
from src.api.routers.auth import router as auth_router
from src.api.routers.avatars import router as avatars_router
from src.api.routers.directions import router as directions_router
from src.api.routers.direction_profiles import router as direction_profiles_router
from src.api.routers.health import router as health_router
from src.api.routers.internal import router as internal_router
from src.api.routers.institute_curator_work import router as institute_curator_work_router
from src.api.routers.invites import router as invites_router
from src.api.routers.me import router as me_router
from src.api.routers.permissions import router as permissions_router
from src.api.routers.profiles import router as profiles_router
from src.api.routers.roles import router as roles_router
from src.api.routers.study_groups import router as study_groups_router
from src.api.routers.subdivisions import router as subdivisions_router
from src.api.routers.users import router as users_router
from src.app_logger import get_app_logger
from src.config import get_settings
from src.core.database import Database
from src.observability import instrument_app, setup_logging
from src.permissions.catalog import validate_catalog
from src.repositories.structure_repository import SubdivisionRepository
from src.services.auth_service import AuthService
from src.services.files_client import FilesClient

setup_logging("users-service")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()

    validate_catalog()
    database = Database(settings.database_url)
    app.state.database = database

    app.state.files_client = FilesClient.from_settings(settings)

    async with database.session() as session:
        await AuthService(session, settings).ensure_bootstrap()

        await SubdivisionRepository(session).ensure_seed()

    logger.info("users-service ready")

    try:
        yield
    finally:
        get_app_logger().close()
        await app.state.files_client.close()
        await database.dispose()


app = FastAPI(title="Users Service", root_path="/api/users", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().frontend_origins() or ["http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(me_router)
app.include_router(profiles_router)
app.include_router(avatars_router)
app.include_router(roles_router)
app.include_router(permissions_router)
app.include_router(subdivisions_router)
app.include_router(directions_router)
app.include_router(direction_profiles_router)
app.include_router(study_groups_router)
app.include_router(audience_router)
app.include_router(invites_router)
app.include_router(internal_router)
app.include_router(institute_curator_work_router)

instrument_app(app)
