from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import TypeVar

from aiogram.exceptions import TelegramNetworkError
from fastapi import FastAPI

from src.app_logger import get_app_logger
from src.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.channels.max.client import MaxClient
from src.channels.telegram.client import TelegramClient
from src.channels.telegram.dispatcher import build_dispatcher
from src.config import get_settings
from src.core.database import Database, create_schema
from src.observability import instrument_app, setup_logging
from src.routers.admin_profiles import router as profiles_router
from src.routers.admin_webhooks import router as webhooks_router
from src.routers.health import router as health_router
from src.routers.internal_max import router as max_internal_router
from src.routers.internal_telegram import router as telegram_internal_router
from src.routers.webhook import router as webhook_router
from src.routing import InternalRouter
from src.services.webhook_service import WebhookAdminService, WebhookSettings

setup_logging("bot-service")
logger = logging.getLogger(__name__)

_T = TypeVar("_T")
_TELEGRAM_BOOTSTRAP_ATTEMPTS = 12
_TELEGRAM_BOOTSTRAP_RETRY_SECONDS = 5


async def _retry_telegram_bootstrap(
    operation_name: str,
    operation: Callable[[], Awaitable[_T]],
    *,
    reset_connection: Callable[[], Awaitable[None]] | None = None,
    attempts: int = _TELEGRAM_BOOTSTRAP_ATTEMPTS,
    retry_seconds: float = _TELEGRAM_BOOTSTRAP_RETRY_SECONDS,
) -> _T:
    """Повторяет только временные сетевые отказы при старте контейнера."""
    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except (TelegramNetworkError, TimeoutError, OSError) as exc:
            if attempt == attempts:
                raise
            logger.warning(
                "%s failed during startup (attempt %d/%d): %s; retrying in %ss",
                operation_name,
                attempt,
                attempts,
                exc,
                retry_seconds,
            )
            if reset_connection is not None:
                await reset_connection()
            await asyncio.sleep(retry_seconds)
    raise RuntimeError("unreachable")


async def _bootstrap_bots(app: FastAPI) -> None:
    max_client: MaxClient = app.state.max_client
    telegram_client: TelegramClient = app.state.telegram_client
    settings = get_settings()

    if settings.max_bot_token:
        try:
            me = await max_client.get_me()
            resolved_username = str(me.get("username") or "")
            if resolved_username:
                app.state.max_bot_username = resolved_username
            app.state.max_bot_error = ""
            logger.info("MAX bot authorized as @%s", app.state.max_bot_username)
        except Exception as exc:  # noqa: BLE001
            app.state.max_bot_error = f"Не удалось авторизоваться в MAX API: {exc}"
            logger.warning("failed to fetch MAX bot identity: %s", exc)

    else:
        app.state.max_bot_error = "MAX_BOT_TOKEN не задан"

    if not telegram_client.configured:
        app.state.telegram_bot_error = "TELEGRAM_BOT_TOKEN не задан"
        return

    try:
        me = await _retry_telegram_bootstrap(
            "Telegram bot identity",
            telegram_client.get_me,
            reset_connection=telegram_client.close,
        )
        resolved_username = me.get("username") or ""
        if resolved_username:
            app.state.telegram_bot_username = resolved_username
        app.state.telegram_bot_error = ""
        logger.info("telegram bot authorized as @%s", app.state.telegram_bot_username)
    except Exception as exc:  # noqa: BLE001
        app.state.telegram_bot_error = (
            f"Не удалось авторизоваться в Telegram API: {exc}"
        )
        logger.warning("failed to fetch telegram bot identity: %s", exc)

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()

    app.state.max_client = MaxClient.from_settings(settings)
    app.state.telegram_client = TelegramClient.from_settings(settings)

    app.state.max_router = InternalRouter(settings, CHANNEL_MAX)
    app.state.telegram_router = InternalRouter(settings, CHANNEL_TELEGRAM)
    app.state.telegram_dispatcher = build_dispatcher(
        app.state.telegram_router, settings
    )
    app.state.max_bot_username = settings.max_bot_username.strip().lstrip("@")
    app.state.max_bot_error = ""
    app.state.telegram_bot_username = (
        settings.telegram_bot_username.strip().lstrip("@")
    )
    app.state.telegram_bot_error = ""

    app.state.database = None
    app.state.database_error = ""
    if settings.database_url:
        try:
            database = Database(settings.database_url)
            if database.engine.dialect.name != "postgresql":
                await create_schema(database.engine)
            app.state.database = database
        except Exception as exc:
            app.state.database_error = f"Схема bot недоступна: {exc}"
            logger.exception(
                "failed to prepare the bot schema -- webhook settings stay read-only"
            )
    else:
        logger.warning(
            "DATABASE_URL is not set -- webhook settings fall back to the environment"
        )

    app.state.webhook_settings = WebhookSettings(settings, app.state.database)
    try:
        await app.state.webhook_settings.reload()
    except Exception as exc:
        app.state.database_error = f"Не удалось прочитать настройки вебхуков: {exc}"
        app.state.database = None
        app.state.webhook_settings = WebhookSettings(settings, None)
        logger.exception(
            "failed to load webhook settings -- falling back to the environment"
        )

    # Причина недоступности едет вместе с настройками: именно её увидит админ, когда
    # попробует сохранить, и она должна отличать «переменная не задана» от «база не
    # ответила» -- иначе оператор ищет пустой DATABASE_URL, который на самом деле задан.
    app.state.webhook_settings.storage_error = app.state.database_error
    app.state.webhook_admin = WebhookAdminService(
        app.state.webhook_settings,
        max_client=app.state.max_client,
        telegram_client=app.state.telegram_client,
    )

    logger.info(
        "bot-service ready, sender=%s priem=%s db=%s telegram_api=%s proxy=%s",
        settings.sender_service_internal_url,
        settings.priem_service_internal_url,
        bool(settings.database_url),
        settings.telegram_api_base or "https://api.telegram.org",
        settings.telegram_api_proxy or "none",
    )

    app.state.bootstrap_task = asyncio.create_task(_bootstrap_bots(app))

    try:
        yield
    finally:
        task = app.state.bootstrap_task
        if task is not None and not task.done():
            task.cancel()
        await app.state.max_client.close()
        await app.state.telegram_client.close()
        await app.state.max_router.close()
        await app.state.telegram_router.close()
        if app.state.database is not None:
            await app.state.database.dispose()
        get_app_logger().close()


app = FastAPI(title="Bot Service", root_path="/api/bot", lifespan=lifespan)

app.include_router(health_router)
app.include_router(webhook_router)
app.include_router(webhooks_router)
app.include_router(profiles_router)
app.include_router(max_internal_router, prefix="/internal/max")


app.include_router(max_internal_router, prefix="/internal")
app.include_router(telegram_internal_router, prefix="/internal/telegram")

instrument_app(app)
