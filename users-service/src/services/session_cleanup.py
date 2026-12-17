"""Завершает активные сессии учётной записи.

Вынесено из роутера профилей: то же самое нужно массовому сбросу паролей, а
дублировать удаление сессий нельзя — забытая половина оставит человеку рабочий
доступ со старым паролем.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from src.repositories.session_repository import SessionRepository


async def invalidate_account_sessions(session: AsyncSession, account_id: int) -> None:
    """Удаляет и access-, и refresh-сессии: без второго вход восстановится сам."""
    sessions = SessionRepository(session)
    await sessions.delete_all_access_for_account(account_id)
    await sessions.delete_all_refresh_for_account(account_id)
