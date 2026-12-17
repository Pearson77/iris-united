from __future__ import annotations

import logging
from typing import Protocol

from config import get_settings
from domain.bot_settings import BotSettings

logger = logging.getLogger(__name__)


class RoleDirectoryProtocol(Protocol):
    """Описывает справочник ролей и их получателей в мессенджере."""

    def list_roles(self) -> list[dict[str, object]]:
        """Возвращает каталог ролей системы."""
        ...

    def max_user_ids_for_roles(self, role_ids: list[int]) -> list[str]:
        """Возвращает MAX-идентификаторы профилей указанных ролей."""
        ...


class ReportRecipients:
    """Разворачивает настройки отчётов в список получателей MAX.

    Порядок источников: выбранные роли системы, затем — сохранённые прямые
    идентификаторы, затем `MAX_REPORT_USER_IDS`. Два последних остались
    запасным каналом: они не редактируются в админ-панели, но не дают рассылке
    молча замолчать, пока роли ещё не выбраны.
    """

    def __init__(self, role_directory: RoleDirectoryProtocol | None = None) -> None:
        self._role_directory = role_directory

    def _directory(self) -> RoleDirectoryProtocol:
        if self._role_directory is None:
            from infrastructure.clients.users_client import UsersClient

            self._role_directory = UsersClient()
        return self._role_directory

    def list_roles(self) -> list[dict[str, object]]:
        return self._directory().list_roles()

    def resolve(self, settings: BotSettings) -> list[str]:
        role_ids = list(settings.report_role_ids or [])
        if role_ids:
            try:
                user_ids = self._directory().max_user_ids_for_roles(role_ids)
            except Exception as exc:
                # Недоступный users-service не должен ронять синхронизацию:
                # отчёт не уйдёт, но событие обновления сайта запишется.
                logger.warning("report roles resolution failed: %s", exc)
                user_ids = []
            if user_ids:
                return user_ids
            logger.warning(
                "report roles %s resolved to no MAX recipients", sorted(role_ids)
            )
        return list(settings.report_user_ids) or get_settings().report_user_ids()
