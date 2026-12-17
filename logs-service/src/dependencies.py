from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator, Callable

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import get_settings
from src.core.database import Database


def get_database(request: Request) -> Database | None:
    return getattr(request.app.state, "database", None)


async def get_db_session(
    database: Database | None = Depends(get_database),
) -> AsyncGenerator[AsyncSession | None, None]:
    if database is None:
        yield None
        return
    async with database.session(readonly=True) as session:
        yield session


def _permissions(request: Request) -> set[str]:
    raw = request.headers.get("x-user-permissions", "")
    return {p.strip() for p in raw.split(",") if p.strip()}


def require_permission(*allowed: str) -> Callable[[Request], None]:
    needed = set(allowed) | {"system.admin"}

    def dependency(request: Request) -> None:
        if needed & _permissions(request):
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав"
        )

    return dependency


def require_internal_token(request: Request) -> None:
    """Служебный вызов от соседнего сервиса.

    Внутренние маршруты шлюз наружу не публикует; токен -- вторая линия на
    случай, если до сервиса дотянулись в обход шлюза. Пустой токен допустим
    только локально, как и у соседей.
    """
    expected = get_settings().internal_service_token.strip()
    if not expected:
        return
    if not secrets.compare_digest(request.headers.get("x-internal-token", ""), expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Неверный служебный токен"
        )
