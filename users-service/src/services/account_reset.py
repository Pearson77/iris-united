"""Массовый сброс паролей сотрудников для выгрузки в XLSX.

Действие необратимое: старые пароли нигде не хранятся, новые существуют только
в собранном файле. Поэтому сервис ничего не коммитит сам -- транзакцию
закрывает вызывающая сторона и только после того, как файл успешно собран.
Иначе падение `openpyxl` оставило бы сотрудников с паролями, которых никто не
видел.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.security import hash_password
from src.db.models import Profile
from src.repositories.account_repository import AccountRepository
from src.services.credentials import (
    generate_password,
    unique_username,
    username_base,
)
from src.services.session_cleanup import invalidate_account_sessions

# Потолок одной операции. Справочник выгружается по фильтру, а не по отмеченным
# строкам, поэтому пустой фильтр -- это «сбросить всем». Лимит превращает такую
# ошибку в отказ, а заодно держит время запроса в разумных рамках: scrypt
# считается десятки миллисекунд на пароль.
MAX_PASSWORD_RESET = 200


@dataclass(frozen=True, slots=True)
class IssuedCredentials:
    """Выданные доступы одного человека."""

    username: str
    password: str
    # True -- учётной записи не было и она создана, False -- сброшен пароль.
    created: bool


async def reset_accounts(
    session: AsyncSession,
    profiles: list[Profile],
    *,
    actor_profile_id: int | None,
) -> dict[int, IssuedCredentials]:
    """Сбрасывает пароли и заводит недостающие учётные записи.

    Возвращает выданные доступы по id профиля. Транзакцию НЕ закрывает.

    Профиль самого действующего администратора пропускается: сброс завершает
    все его сессии, и он потерял бы доступ прямо в момент выгрузки, не успев
    забрать файл.

    `is_active` не меняется. Заблокированный сотрудник получает новый пароль,
    но доступ ему не возвращается: блокировка -- отдельное решение
    администратора, и выгрузка паролей не должна его молча отменять.
    """
    accounts = AccountRepository(session)
    issued: dict[int, IssuedCredentials] = {}

    async def taken(candidate: str) -> bool:
        return await accounts.get_by_username(candidate) is not None

    for profile in profiles:
        if actor_profile_id is not None and profile.id == actor_profile_id:
            continue
        password = generate_password()
        account = await accounts.get_by_profile_id(profile.id)
        if account is None:
            username = await unique_username(
                username_base(profile.surname, profile.full_name, profile.id), taken
            )
            await accounts.create(
                profile_id=profile.id,
                username=username,
                password_hash=hash_password(password),
                is_active=True,
            )
            issued[profile.id] = IssuedCredentials(
                username=username, password=password, created=True
            )
            continue

        account.password_hash = hash_password(password)
        # Старые сессии переживают смену пароля, поэтому их надо убить явно --
        # ровно как это делает поштучное изменение учётной записи.
        await invalidate_account_sessions(session, account.id)
        issued[profile.id] = IssuedCredentials(
            username=account.username, password=password, created=False
        )

    await session.flush()
    return issued
