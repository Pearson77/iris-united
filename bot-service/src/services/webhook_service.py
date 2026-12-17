
from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.channels import CHANNEL_MAX, CHANNEL_TELEGRAM, CHANNELS
from src.config import Settings
from src.core.database import Database
from src.db.models import WebhookConfig
from src.repositories.webhook_config_repository import WebhookConfigRepository

logger = logging.getLogger(__name__)


MAX_UPDATE_TYPES: tuple[str, ...] = (
    "bot_started",
    "message_created",
    "message_callback",
    # События беседы: по ним sender-service держит сущность чата в актуальном
    # состоянии, не дожидаясь периодической сверки.
    "bot_added",
    "bot_removed",
    "chat_title_changed",
    "user_added",
    "user_removed",
)


TELEGRAM_UPDATE_TYPES: tuple[str, ...] = ("message", "callback_query")

DEFAULT_UPDATE_TYPES: dict[str, tuple[str, ...]] = {
    CHANNEL_MAX: MAX_UPDATE_TYPES,
    CHANNEL_TELEGRAM: TELEGRAM_UPDATE_TYPES,
}


@dataclass(slots=True)
class ChannelWebhook:

    channel: str
    url: str = ""
    secret: str = ""
    enabled: bool = True
    update_types: list[str] = field(default_factory=list)
    last_status: str = "never"
    last_error: str = ""
    last_registered_at: datetime | None = None

    @classmethod
    def from_row(cls, row: WebhookConfig) -> "ChannelWebhook":
        """Создаёт объект из строки базы данных."""
        return cls(
            channel=row.channel,
            url=row.url or "",
            secret=row.secret or "",
            enabled=bool(row.enabled),
            update_types=list(row.update_types or []),
            last_status=row.last_status or "never",
            last_error=row.last_error or "",
            last_registered_at=row.last_registered_at,
        )

    def public(self) -> dict[str, Any]:
        return {
            "channel": self.channel,
            "url": self.url,
            "secret_set": bool(self.secret),
            # Поле оставлено в ответе для совместимости старых клиентов. Отдельного
            # выключателя больше нет: зарегистрированный вебхук всегда активен.
            "enabled": True,
            "update_types": self.update_types
            or list(DEFAULT_UPDATE_TYPES.get(self.channel, ())),
            "last_status": self.last_status,
            "last_error": self.last_error,
            "last_registered_at": self.last_registered_at.isoformat()
            if self.last_registered_at
            else None,
        }


class WebhookSettings:

    def __init__(self, settings: Settings, database: Database | None = None) -> None:
        self.settings = settings
        self.database = database
        # Почему хранилище недоступно, когда оно недоступно. Заполняется на старте
        # (см. main.py) и показывается пользователю дословно: «настройки негде хранить»
        # без причины отправляет искать пустую переменную окружения даже тогда, когда она
        # задана, а упало подключение или миграция.
        self.storage_error: str = ""
        self._cache: dict[str, ChannelWebhook] = {
            channel: ChannelWebhook(
                channel=channel,
                secret=self._env_secret(channel),
                update_types=list(DEFAULT_UPDATE_TYPES[channel]),
            )
            for channel in CHANNELS
        }

    def _env_secret(self, channel: str) -> str:
        if channel == CHANNEL_MAX:
            return self.settings.max_webhook_secret
        return self.settings.telegram_webhook_secret

    def get(self, channel: str) -> ChannelWebhook:
        return self._cache.get(channel) or ChannelWebhook(channel=channel)

    def all(self) -> list[ChannelWebhook]:
        return [self._cache[channel] for channel in CHANNELS]

    def signature_ok(self, channel: str, presented: str | None) -> bool:
        expected = self.get(channel).secret
        if not expected:
            # A public webhook without a secret is not a development convenience:
            # it lets anyone inject bot updates and trigger internal actions.
            return False
        return secrets.compare_digest(presented or "", expected)

    def accepts(self, channel: str) -> bool:
        """Зарегистрированные вебхуки не имеют отдельного выключателя."""
        return True

    async def reload(self) -> None:
        if self.database is None:
            return
        async with self.database.session() as session:
            repo = WebhookConfigRepository(session)
            for channel in CHANNELS:
                row = await repo.ensure(
                    channel,
                    secret=self._env_secret(channel),
                    update_types=list(DEFAULT_UPDATE_TYPES[channel]),
                )
                self._cache[channel] = ChannelWebhook.from_row(row)


class WebhookAdminService:

    def __init__(
        self,
        settings: WebhookSettings,
        *,
        max_client: Any = None,
        telegram_client: Any = None,
    ) -> None:
        self.settings = settings
        self.max_client = max_client
        self.telegram_client = telegram_client

    @property
    def database(self) -> Database | None:
        """Возвращает подключение к базе данных."""
        return self.settings.database

    def _require_db(self) -> Database:
        if self.database is None:
            raise RuntimeError(
                self.settings.storage_error
                or "DATABASE_URL не задан — настройки вебхуков негде хранить"
            )
        return self.database

    async def save(
        self, channel: str, changes: dict[str, Any], *, updated_by: int | None = None
    ) -> ChannelWebhook:
        database = self._require_db()
        async with database.session() as session:
            await WebhookConfigRepository(session).save(
                channel, changes, updated_by=updated_by
            )
        await self.settings.reload()
        return self.settings.get(channel)

    async def register(self, channel: str) -> ChannelWebhook:
        config = self.settings.get(channel)
        if not config.url:
            raise ValueError("Не задан URL вебхука")
        if not config.secret:
            raise ValueError("Не задан секрет вебхука")
        update_types = config.update_types or list(
            DEFAULT_UPDATE_TYPES.get(channel, ())
        )
        if channel == CHANNEL_MAX:
            # Chat registry depends on these events even for older saved configs.
            update_types = list(dict.fromkeys([*update_types, *MAX_UPDATE_TYPES]))
        try:
            if channel == CHANNEL_MAX:
                await self.max_client.register_webhook(
                    config.url, config.secret, update_types=update_types
                )
            else:
                await self.telegram_client.set_webhook(
                    config.url, secret_token=config.secret, allowed_updates=update_types
                )
        except Exception as exc:  # noqa: BLE001
            await self._record(channel, status="error", error=str(exc))
            raise
        return await self._record(channel, status="ok")

    async def unregister(self, channel: str) -> ChannelWebhook:
        """Удаляет регистрацию обработчика вебхука."""
        config = self.settings.get(channel)
        if channel == CHANNEL_MAX:
            if not config.url:
                raise ValueError("Не задан URL вебхука")
            await self.max_client.delete_webhook(config.url)
        else:
            await self.telegram_client.delete_webhook()
        return await self._record(channel, status="never")

    async def delete_remote(self, channel: str, url: str = "") -> None:
        """Удаляет выбранную подписку у провайдера, не меняя сохранённую форму."""
        if channel == CHANNEL_MAX:
            if not url:
                raise ValueError("Не задан URL подписки")
            await self.max_client.delete_webhook(url)
        else:
            await self.telegram_client.delete_webhook()
        config = self.settings.get(channel)
        if channel == CHANNEL_TELEGRAM or config.url == url:
            await self._record(channel, status="never")

    async def remote_state(self, channel: str) -> dict[str, Any]:
        if channel == CHANNEL_MAX:
            return await self.max_client.list_webhooks()
        return await self.telegram_client.get_webhook_info()

    async def _record(
        self, channel: str, *, status: str, error: str = ""
    ) -> ChannelWebhook:
        if self.database is not None:
            async with self.database.session() as session:
                await WebhookConfigRepository(session).record_registration(
                    channel, status=status, error=error
                )
            await self.settings.reload()
        return self.settings.get(channel)
