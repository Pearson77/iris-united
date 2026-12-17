from __future__ import annotations

from src.config import Settings
from src.core.database import Database


class Storage:
    """Управляет подключением sender-service к базе данных."""

    def __init__(self, settings: Settings) -> None:
        """Создаёт подключение по настройкам сервиса."""
        if not settings.database_url:
            raise ValueError("DATABASE_URL не задан")
        self.database_url = settings.database_url
        self.database = Database(self.database_url)

    async def close(self) -> None:
        """Закрывает пул подключений."""
        await self.database.dispose()
