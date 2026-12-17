from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import WebhookConfig, now_utc


class WebhookConfigRepository:

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_all(self) -> list[WebhookConfig]:
        result = await self.session.scalars(
            select(WebhookConfig).order_by(WebhookConfig.channel)
        )
        return list(result)

    async def get(self, channel: str) -> WebhookConfig | None:
        return await self.session.get(WebhookConfig, channel)

    async def ensure(
        self, channel: str, *, secret: str = "", update_types: list[str] | None = None
    ) -> WebhookConfig:
        config = await self.get(channel)
        if config is not None:
            self._add_missing_update_types(config, update_types)
            return config
        config = WebhookConfig(
            channel=channel,
            secret=secret,
            update_types=list(update_types or []),
            enabled=True,
            last_status="never",
        )
        self.session.add(config)
        await self.session.flush()
        return config

    @staticmethod
    def _add_missing_update_types(
        config: WebhookConfig, defaults: list[str] | None
    ) -> None:
        """Дописывает в сохранённую подписку новые типы апдейтов.

        Сохранённый список появился раньше, чем код научился разбирать новые
        события: у боевой инсталляции в строке лежат типы, выбранные при первой
        регистрации, и одного расширения константы в коде мало. Добавление
        аддитивное — ручной выбор администратора не затирается, лишнее не
        удаляется.
        """
        if not defaults:
            return
        current = list(config.update_types or [])
        missing = [value for value in defaults if value not in current]
        if missing:
            config.update_types = current + missing

    async def save(
        self, channel: str, changes: dict[str, Any], *, updated_by: int | None = None
    ) -> WebhookConfig:
        config = await self.ensure(channel)
        for field in ("url", "secret", "enabled", "update_types"):
            if field in changes:
                setattr(config, field, changes[field])
        config.updated_by = updated_by
        config.updated_at = now_utc()
        await self.session.flush()
        return config

    async def record_registration(
        self, channel: str, *, status: str, error: str = "", at: datetime | None = None
    ) -> WebhookConfig:
        """Итог обращения к API мессенджера: ok | error | never.

        `never` — состояние после отписки: адрес и секрет остаются сохранёнными, но
        зарегистрированным вебхук больше не считается.
        """
        config = await self.ensure(channel)
        config.last_status = status
        config.last_error = error[:2000] if status == "error" else ""
        config.last_registered_at = (at or now_utc()) if status == "ok" else None
        await self.session.flush()
        return config
