from __future__ import annotations

from datetime import date
from typing import Protocol

from domain.bot_settings import BotSettings
from domain.models import (
    DailySnapshot,
    DirectionSource,
    HistoricalBaseline,
)


class ActionLogRepositoryProtocol(Protocol):
    """Описывает хранилище журнала действий."""

    def add(self, payload: dict[str, object]) -> dict[str, object]:
        """Добавляет запись журнала."""
        ...

    def list(self) -> list[dict[str, object]]:
        """Возвращает записи журнала."""
        ...

    def count(self) -> int:
        """Возвращает число записей."""
        ...


class BotSettingsRepositoryProtocol(Protocol):
    """Описывает хранилище настроек бота."""

    def get(self) -> BotSettings:
        """Возвращает настройки бота."""
        ...

    def save(self, settings: BotSettings) -> BotSettings:
        """Сохраняет настройки бота."""
        ...


class SiteUpdateRepositoryProtocol(Protocol):
    """Описывает хранилище обновлений сайта."""

    def add(self, payload: dict[str, object]) -> dict[str, object]:
        """Добавляет обновление сайта."""
        ...

    def add_if_absent(
        self, payload: dict[str, object], state_key: str
    ) -> dict[str, object] | None:
        """Атомарно добавляет ещё не зафиксированное состояние источников."""
        ...

    def update(self, update_id: int, payload: dict[str, object]) -> dict[str, object]:
        """Обновляет данные ранее добавленного события."""
        ...

    def list(self) -> list[dict[str, object]]:
        """Возвращает обновления сайта."""
        ...

    def get(self, update_id: int) -> dict[str, object] | None:
        """Возвращает обновление по идентификатору."""
        ...

    def latest(self) -> dict[str, object] | None:
        """Возвращает последнее обновление."""
        ...

    def count(self) -> int:
        """Возвращает число обновлений."""
        ...


class HistoricalRepositoryProtocol(Protocol):
    """Описывает хранилище исторических значений."""

    def add_many(self, items: list[HistoricalBaseline]) -> list[HistoricalBaseline]:
        """Добавляет исторические значения."""
        ...

    def list(self) -> list[HistoricalBaseline]:
        """Возвращает исторические значения."""
        ...

    def list_for_day(
        self, snapshot_date: date, year: int, admission_type: str
    ) -> list[HistoricalBaseline]:
        """Возвращает исторические значения для даты сравнения."""
        ...

    def delete(self, baseline_id: int) -> bool:
        """Удаляет историческое значение."""
        ...

    def count(self) -> int:
        """Возвращает число исторических значений."""
        ...


class SnapshotRepositoryProtocol(Protocol):
    """Описывает хранилище дневных снимков."""

    def add(self, snapshot: DailySnapshot) -> DailySnapshot:
        """Добавляет дневной снимок."""
        ...

    def all(self) -> list[DailySnapshot]:
        """Возвращает все дневные снимки."""
        ...

    def list_by_source(self, source_id: str) -> list[DailySnapshot]:
        """Возвращает снимки источника."""
        ...

    def list_by_date(self, snapshot_date: date) -> list[DailySnapshot]:
        """Возвращает снимки за дату."""
        ...

    def latest(self) -> DailySnapshot | None:
        """Возвращает последний снимок."""
        ...

    def latest_for_day(self, snapshot_date: date) -> list[DailySnapshot]:
        """Возвращает последние снимки указанного дня."""
        ...

    def count(self) -> int:
        """Возвращает число снимков."""
        ...


class SourceRepositoryProtocol(Protocol):
    """Описывает хранилище источников."""

    def list(self) -> list[DirectionSource]:
        """Возвращает источники."""
        ...

    def get(self, source_id: str) -> DirectionSource | None:
        """Возвращает источник по идентификатору."""
        ...

    def upsert(self, source: DirectionSource) -> DirectionSource:
        """Создаёт или обновляет источник."""
        ...

    def replace_all(self, sources: list[DirectionSource]) -> list[DirectionSource]:
        """Заменяет набор источников."""
        ...

    def count(self) -> int:
        """Возвращает число источников."""
        ...
