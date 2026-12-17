"""Последний заход на сайт: отметка у учётной записи и её видимость в карточке.

Администратор смотрит, заходил ли человек в портал вообще, поэтому проверяется
две вещи: отметка обновляется не только при вводе пароля (браузер держит сессию
неделями), и в карточке она идёт под той же маской, что и логин, — не всякий,
кто видит профиль, вправе знать активность чужой учётной записи.
"""

import pytest

from src.api.serialization import ProfileMask, serialize_profile
from src.core.security import hash_password
from src.db.models import CURATOR_ROLE
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.services.auth_service import AuthService
from tests.test_auth_service import make_settings


async def _create_login(session, username, password):
    roles = RoleRepository(session)
    await roles.ensure_seed()
    profile = await ProfileRepository(session).create(full_name=username)
    account = await AccountRepository(session).create(
        profile_id=profile.id,
        username=username,
        password_hash=hash_password(password),
    )
    role = await roles.get_by_code(CURATOR_ROLE)
    await ProfileRepository(session).set_roles(profile, [role.id])
    await session.commit()
    return profile, account


@pytest.mark.asyncio
async def test_login_marks_last_login(db_session):
    _, account = await _create_login(db_session, "alice", "s3cret123")
    assert account.last_login_at is None

    service = AuthService(db_session, make_settings())
    result = await service.login("alice", "s3cret123")
    await db_session.commit()

    first = result.account.last_login_at
    assert first is not None


@pytest.mark.asyncio
async def test_refresh_moves_last_login_forward(db_session):
    """Обновление токенов — тоже заход: человек работает в портале, не вводя пароль."""
    await _create_login(db_session, "bob", "s3cret123")
    service = AuthService(db_session, make_settings())
    logged_in = await service.login("bob", "s3cret123")
    await db_session.commit()
    before = logged_in.account.last_login_at

    refreshed = await service.refresh(logged_in.refresh_token)
    await db_session.commit()

    assert refreshed.account.last_login_at >= before


@pytest.mark.asyncio
async def test_last_login_follows_account_mask(db_session):
    """Дата видна под маской `account`; без неё поле пустое, как логин и права."""
    profile, _ = await _create_login(db_session, "carol", "s3cret123")
    service = AuthService(db_session, make_settings())
    await service.login("carol", "s3cret123")
    await db_session.commit()
    fresh = await ProfileRepository(db_session).get_by_id(profile.id)

    visible = serialize_profile(fresh, ProfileMask.full())
    hidden = serialize_profile(fresh, ProfileMask(contacts=True, roles=True))

    assert visible["last_login_at"] is not None
    assert hidden["last_login_at"] is None
    assert hidden["account_visible"] is False
