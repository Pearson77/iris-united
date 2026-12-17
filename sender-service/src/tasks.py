from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from src.config import get_settings
from src.repositories.storage import Storage
from src.services.broadcast_service import send_broadcast
from src.services.channels import ChannelRegistry
from src.services.dialog_events import DialogEventBus
from src.services.dialog_service import DialogService
from src.repositories.dialog_repository import DialogRepository
from src.services.files_client import FilesClient
from src.services.max_client import MaxClient
from src.services.chat_service import ChatService
from src.services.recurrence_service import process_recurrences
from src.services.telegram_client import TelegramClient
from src.services.users_client import UsersClient
from src.taskiq_app import broker


@asynccontextmanager
async def _dispatch_context():
    settings = get_settings()
    storage = Storage(settings)
    max_client = MaxClient.from_settings(settings)
    files_client = FilesClient.from_settings(settings)
    telegram_client = (
        TelegramClient.from_settings(settings) if settings.telegram_enabled else None
    )
    try:
        yield (
            storage,
            max_client,
            files_client,
            ChannelRegistry.build(max_client, telegram_client),
        )
    finally:
        await max_client.close()
        if telegram_client is not None:
            await telegram_client.close()
        await files_client.close()
        await storage.close()


@broker.task(task_name="priem_sender.dispatch_broadcast")
async def dispatch_broadcast(broadcast_id: int) -> dict[str, int | str]:
    settings = get_settings()
    async with (
        _dispatch_context() as (storage, client, files_client, channels),
        storage.database.session() as db,
        # Зеркало рассылки в лентах пишется отдельной сессией: у отправки своя
        # транзакция с построчными статусами плана, и её нельзя коммитить чужими
        # записями на полпути.
        storage.database.session() as dialog_db,
    ):
        events = await DialogEventBus.create(settings.redis_url)
        users_client = UsersClient.from_settings(settings)
        dialog_service = DialogService(
            DialogRepository(dialog_db),
            users_client=users_client,
            channels=channels,
            events=events,
        )
        try:
            return await send_broadcast(
                db,
                broadcast_id,
                client,
                files_client,
                channels=channels,
                dialog_service=dialog_service,
            )
        finally:
            await users_client.close()
            await events.close()


@broker.task(
    task_name="priem_sender.process_recurrences",
    schedule=[
        {
            "interval": get_settings().recurrence_tick_seconds,
            "schedule_id": "sender-process-recurrences",
        }
    ],
)
async def process_recurrences_task() -> dict[str, Any]:
    async with (
        _dispatch_context() as (storage, client, files_client, channels),
        storage.database.session() as db,
    ):
        return await process_recurrences(
            db, client, files_client, channels=channels
        )


@broker.task(
    task_name="priem_sender.sync_chats",
    schedule=[
        {
            "interval": get_settings().chat_sync_interval_seconds,
            "schedule_id": "sender-sync-chats",
        }
    ],
)
async def sync_chats_task() -> dict[str, int]:
    """Сверяет сущности чатов со списком бесед, в которых состоит бот.

    События вебхука теряются, пока сервис или подписка недоступны, и без этой
    сверки запись навсегда осталась бы с состоянием, которого уже нет.
    """
    settings = get_settings()
    storage = Storage(settings)
    max_client = MaxClient.from_settings(settings)
    users_client = UsersClient.from_settings(settings)
    try:
        async with storage.database.session() as db:
            return await ChatService(
                db, max_client=max_client, users_client=users_client
            ).sync_all()
    finally:
        await users_client.close()
        await max_client.close()
        await storage.close()
