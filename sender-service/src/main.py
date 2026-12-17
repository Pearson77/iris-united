from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

try:
    from fastapi_cache import FastAPICache
except ModuleNotFoundError:

    class _FastAPICacheShim:
        @classmethod
        def init(cls, backend, prefix: str = "", key_builder=None):
            """Сохраняет параметры резервного кэша."""
            cls.backend = backend
            cls.prefix = prefix
            cls.key_builder = key_builder

    FastAPICache = _FastAPICacheShim

from src.api.routers.admin import chats_router
from src.api.routers.admin import router as admin_router
from src.api.routers.broadcasts import router as broadcasts_router
from src.api.routers.dialogs import profile_link_router
from src.api.routers.dialogs import router as dialogs_router
from src.api.routers.entrants import router as entrants_router
from src.api.routers.health import router as health_router
from src.api.routers.internal import router as internal_router
from src.api.routers.recurrences import router as recurrences_router
from src.api.routers.registration_requests import (
    router as registration_requests_router,
)
from src.app_logger import get_app_logger
from src.config import Settings, get_settings
from src.core.database import create_schema
from src.infrastructure.cache import build_cache_handle, cache_key_builder
from src.observability import instrument_app, setup_logging
from src.repositories.storage import Storage
from src.services.channels import ChannelRegistry
from src.services.dialog_events import DialogEventBus
from src.services.files_client import FilesClient
from src.services.login_state import LoginStateStore
from src.services.max_client import MaxClient
from src.services.telegram_client import TelegramClient
from src.services.users_client import UsersClient

setup_logging("sender-service")
logger = logging.getLogger(__name__)


async def _initialize_state(app: FastAPI, settings: Settings) -> None:
    app.state.storage = Storage(settings)
    if app.state.storage.database.engine.dialect.name != "postgresql":
        await create_schema(app.state.storage.database.engine)
    app.state.max_client = MaxClient.from_settings(settings)
    app.state.telegram_client = (
        TelegramClient.from_settings(settings) if settings.telegram_enabled else None
    )
    app.state.users_client = UsersClient.from_settings(settings)
    app.state.files_client = FilesClient.from_settings(settings)
    logger.info("Storage initialized")

    cache_handle = await build_cache_handle(settings.redis_url)
    FastAPICache.init(
        cache_handle.backend, prefix="priem-sender-cache", key_builder=cache_key_builder
    )
    app.state.cache_handle = cache_handle
    logger.info("Cache initialized")
    app.state.login_state = await LoginStateStore.create(
        settings.redis_url,
        attempt_limit=settings.login_attempt_limit,
        attempt_window_seconds=settings.login_attempt_window_seconds,
    )
    logger.info("Login state store initialized")
    app.state.dialog_events = await DialogEventBus.create(settings.redis_url)
    logger.info(
        "Dialog event bus initialized (distributed=%s)",
        app.state.dialog_events.distributed,
    )


async def _reconcile_state(app: FastAPI, settings: Settings) -> None:
    async with app.state.storage.database.session() as db:
        from src.repositories.broadcast_repository import BroadcastRepository
        from src.repositories.dialog_repository import DialogRepository
        from src.repositories.employee_repository import EmployeeRepository
        from src.services.broadcast_scheduler import BroadcastScheduler
        from src.services.broadcast_service import BroadcastService
        from src.services.dialog_service import DialogService

        service = BroadcastService(
            BroadcastRepository(db),
            EmployeeRepository(db),
            app.state.max_client,
            app.state.files_client,
            scheduler=BroadcastScheduler(settings),
            users_client=app.state.users_client,
            channels=ChannelRegistry.build(
                app.state.max_client, app.state.telegram_client
            ),
        )
        reconcile_result = await service.reconcile_dispatch_jobs()
        logger.info("Broadcast dispatch reconciliation completed: %s", reconcile_result)
        # Снимок принадлежности собеседников заполняет сервис, а не миграция:
        # у неё нет доступа к users-service.
        refreshed = await DialogService(
            DialogRepository(db), users_client=app.state.users_client
        ).refresh_stale_scopes()
        logger.info("Dialog scope snapshots refreshed: %s", refreshed)


async def _close_state(app: FastAPI) -> None:
    await app.state.max_client.close()
    if app.state.telegram_client is not None:
        await app.state.telegram_client.close()
    await app.state.users_client.close()
    await app.state.files_client.close()
    login_state = getattr(app.state, "login_state", None)
    if login_state is not None:
        await login_state.close()
    dialog_events = getattr(app.state, "dialog_events", None)
    if dialog_events is not None:
        await dialog_events.close()
    get_app_logger().close()
    cache_handle = getattr(app.state, "cache_handle", None)
    if cache_handle and cache_handle.close:
        await cache_handle.close()
    storage = getattr(app.state, "storage", None)
    if storage is not None:
        await storage.close()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    await _initialize_state(app, settings)
    await _reconcile_state(app, settings)
    try:
        yield
    finally:
        await _close_state(app)


app = FastAPI(title="PRIEM Sender", root_path="/api/sender", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5200", "http://127.0.0.1:5200"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(admin_router)
app.include_router(chats_router)


app.include_router(recurrences_router)
app.include_router(broadcasts_router)
app.include_router(dialogs_router)
app.include_router(profile_link_router)
app.include_router(registration_requests_router)
app.include_router(entrants_router)
app.include_router(internal_router)

instrument_app(app)
