
import pytest
from fastapi import HTTPException

from src.api.routers.me import (
    SelfContact,
    SelfContactsUpdate,
    SelfPasswordChange,
    change_my_password,
    list_my_sessions,
    revoke_my_session,
    revoke_my_sessions,
    update_my_contacts,
)
from src.core.security import hash_password, verify_password
from src.permissions.catalog import (
    PERM_ACCOUNT_MANAGE_SELF,
    PERM_ADMISSION_VIEW,
    PERM_PROFILE_CONTACTS_UPDATE_SELF,
)
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.session_repository import SessionRepository
from src.services.auth_service import VerifiedIdentity
from src.services.policy import build_context


def _identity(uid: int) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=uid,
        username="petrov",
        roles=["employee"],
        highest_role="employee",
        permissions=[PERM_ACCOUNT_MANAGE_SELF],
    )


def _ctx(codes, uid: int):
    return build_context(codes, None, profile_id=uid)


async def _person_with_login(session, password: str = "old-password"):
    profiles = ProfileRepository(session)
    accounts = AccountRepository(session)
    profile = await profiles.create(full_name="Петров Пётр")
    account = await accounts.create(
        profile_id=profile.id, username="petrov", password_hash=hash_password(password)
    )
    await session.commit()
    return profile, account


# --- DTO shape ------------------------------------------------------------------------


def test_self_dtos_cannot_express_another_surface():
    forbidden = {
        "role_ids",
        "roles",
        "subdivision_ids",
        "study_group_id",
        "is_active",
        "max_user_id",
        "telegram_user_id",
        "username",
    }
    assert not set(SelfContactsUpdate.model_fields) & forbidden
    assert not set(SelfPasswordChange.model_fields) & forbidden


# --- contacts -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_own_contacts_can_be_replaced(db_session, personal_fields_visible):
    profile, _account = await _person_with_login(db_session)
    result = await update_my_contacts(
        SelfContactsUpdate(contacts=[SelfContact(type="email", value="p@example.com")]),
        session=db_session,
        identity=_identity(profile.id),
        context=_ctx([PERM_PROFILE_CONTACTS_UPDATE_SELF], profile.id),
    )
    assert [c["value"] for c in result["contacts"]] == ["p@example.com"]


@pytest.mark.asyncio
async def test_contacts_need_the_personal_grant(db_session):
    profile, _account = await _person_with_login(db_session)
    with pytest.raises(HTTPException) as exc:
        await update_my_contacts(
            SelfContactsUpdate(contacts=[]),
            session=db_session,
            identity=_identity(profile.id),
            context=_ctx([PERM_ADMISSION_VIEW], profile.id),
        )
    assert exc.value.status_code == 403


# --- password -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_changing_own_password_requires_the_current_one(db_session):
    profile, account = await _person_with_login(db_session)
    with pytest.raises(HTTPException) as exc:
        await change_my_password(
            SelfPasswordChange(current_password="wrong", new_password="new-password-1"),
            session=db_session,
            identity=_identity(profile.id),
            context=_ctx([PERM_ACCOUNT_MANAGE_SELF], profile.id),
            users_access_token=None,
        )
    assert exc.value.status_code == 400
    assert verify_password("old-password", account.password_hash)


@pytest.mark.asyncio
async def test_changing_own_password_ends_other_sessions_but_not_this_one(db_session):
    from datetime import datetime, timedelta, timezone

    profile, account = await _person_with_login(db_session)
    sessions = SessionRepository(db_session)
    expires = datetime.now(timezone.utc) + timedelta(hours=1)
    await sessions.create_access("this-tab", account.id, "petrov", expires, sid="mine")
    await sessions.create_refresh(
        "this-refresh", account.id, "petrov", expires, sid="mine"
    )
    await sessions.create_access(
        "other-tab", account.id, "petrov", expires, sid="other"
    )
    await sessions.create_refresh(
        "other-refresh", account.id, "petrov", expires, sid="other"
    )
    await db_session.commit()

    await change_my_password(
        SelfPasswordChange(
            current_password="old-password", new_password="new-password-1"
        ),
        session=db_session,
        identity=_identity(profile.id),
        context=_ctx([PERM_ACCOUNT_MANAGE_SELF], profile.id),
        users_access_token="this-tab",
        users_refresh_token="this-refresh",
    )
    # Своё устройство сохраняет ОБА токена: иначе вкладка доживёт лишь до конца
    # access-токена и «вы остались авторизованы» окажется неправдой.
    assert await sessions.get_access("this-tab") is not None
    assert await sessions.get_refresh("this-refresh") is not None
    assert await sessions.get_access("other-tab") is None
    assert await sessions.get_refresh("other-refresh") is None
    assert verify_password("new-password-1", account.password_hash)


# --- sessions -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_own_sessions_show_the_device_and_never_the_token(db_session):
    from datetime import datetime, timedelta, timezone

    profile, account = await _person_with_login(db_session)
    sessions = SessionRepository(db_session)
    now = datetime.now(timezone.utc)
    await sessions.create_refresh(
        "refresh-value-abcdef",
        account.id,
        "petrov",
        now + timedelta(days=7),
        sid="device-1",
        user_agent="Mozilla/5.0 (Windows NT 10.0) Chrome/120.0",
        ip="10.0.0.5",
        created_at=now,
        last_seen_at=now,
    )
    await db_session.commit()

    payload = await list_my_sessions(
        session=db_session,
        identity=_identity(profile.id),
        context=_ctx([PERM_ACCOUNT_MANAGE_SELF], profile.id),
        users_refresh_token="refresh-value-abcdef",
    )
    item = payload["items"][0]
    assert item["current"] is True
    assert item["id"] == "device-1"
    assert item["user_agent"].startswith("Mozilla/5.0")
    assert item["ip"] == "10.0.0.5"
    assert item["created_at"] is not None
    assert "token" not in item
    assert "refresh-value-abcdef" not in str(item)


@pytest.mark.asyncio
async def test_sessions_without_a_sid_fall_back_to_a_token_prefix(db_session):
    """Строки, выданные до миграции 0012, должны отображаться, а не ломать список."""
    from datetime import datetime, timedelta, timezone

    profile, account = await _person_with_login(db_session)
    sessions = SessionRepository(db_session)
    await sessions.create_refresh(
        "legacy-token-value",
        account.id,
        "petrov",
        datetime.now(timezone.utc) + timedelta(days=7),
    )
    await db_session.commit()

    payload = await list_my_sessions(
        session=db_session,
        identity=_identity(profile.id),
        context=_ctx([PERM_ACCOUNT_MANAGE_SELF], profile.id),
        users_refresh_token=None,
    )
    item = payload["items"][0]
    assert item["id"] == "legacy-token"
    assert item["user_agent"] is None
    assert item["current"] is False


@pytest.mark.asyncio
async def test_revoking_one_device_takes_its_access_token_with_it(db_session):
    from datetime import datetime, timedelta, timezone

    profile, account = await _person_with_login(db_session)
    sessions = SessionRepository(db_session)
    expires = datetime.now(timezone.utc) + timedelta(hours=1)
    await sessions.create_access(
        "mine-access", account.id, "petrov", expires, sid="mine"
    )
    await sessions.create_refresh(
        "mine-refresh", account.id, "petrov", expires, sid="mine"
    )
    await sessions.create_access(
        "other-access", account.id, "petrov", expires, sid="other"
    )
    await sessions.create_refresh(
        "other-refresh", account.id, "petrov", expires, sid="other"
    )
    await db_session.commit()

    result = await revoke_my_session(
        sid="other",
        session=db_session,
        identity=_identity(profile.id),
        context=_ctx([PERM_ACCOUNT_MANAGE_SELF], profile.id),
        users_refresh_token="mine-refresh",
    )
    assert result["removed"] == 1
    assert await sessions.get_refresh("other-refresh") is None
    assert await sessions.get_access("other-access") is None
    assert await sessions.get_refresh("mine-refresh") is not None
    assert await sessions.get_access("mine-access") is not None


@pytest.mark.asyncio
async def test_revoking_the_current_device_is_refused(db_session):
    from datetime import datetime, timedelta, timezone

    profile, account = await _person_with_login(db_session)
    sessions = SessionRepository(db_session)
    expires = datetime.now(timezone.utc) + timedelta(hours=1)
    await sessions.create_refresh(
        "mine-refresh", account.id, "petrov", expires, sid="mine"
    )
    await db_session.commit()

    with pytest.raises(HTTPException) as exc:
        await revoke_my_session(
            sid="mine",
            session=db_session,
            identity=_identity(profile.id),
            context=_ctx([PERM_ACCOUNT_MANAGE_SELF], profile.id),
            users_refresh_token="mine-refresh",
        )
    assert exc.value.status_code == 400
    assert await sessions.get_refresh("mine-refresh") is not None


@pytest.mark.asyncio
async def test_another_accounts_device_cannot_be_revoked(db_session):
    """`sid` приходит от клиента — без привязки к аккаунту это была бы чужая кнопка."""
    from datetime import datetime, timedelta, timezone

    profiles = ProfileRepository(db_session)
    accounts = AccountRepository(db_session)
    profile, _account = await _person_with_login(db_session)
    stranger_profile = await profiles.create(full_name="Сидоров Сидор")
    stranger = await accounts.create(
        profile_id=stranger_profile.id,
        username="sidorov",
        password_hash=hash_password("x"),
    )
    sessions = SessionRepository(db_session)
    await sessions.create_refresh(
        "stranger-refresh",
        stranger.id,
        "sidorov",
        datetime.now(timezone.utc) + timedelta(hours=1),
        sid="stranger-device",
    )
    await db_session.commit()

    with pytest.raises(HTTPException) as exc:
        await revoke_my_session(
            sid="stranger-device",
            session=db_session,
            identity=_identity(profile.id),
            context=_ctx([PERM_ACCOUNT_MANAGE_SELF], profile.id),
            users_refresh_token=None,
        )
    assert exc.value.status_code == 404
    assert await sessions.get_refresh("stranger-refresh") is not None


@pytest.mark.asyncio
async def test_revoking_own_sessions_keeps_the_current_one_by_default(db_session):
    from datetime import datetime, timedelta, timezone

    profile, account = await _person_with_login(db_session)
    sessions = SessionRepository(db_session)
    expires = datetime.now(timezone.utc) + timedelta(hours=1)
    await sessions.create_access("keep", account.id, "petrov", expires, sid="mine")
    await sessions.create_refresh(
        "keep-refresh", account.id, "petrov", expires, sid="mine"
    )
    await sessions.create_access("drop", account.id, "petrov", expires, sid="other")
    await sessions.create_refresh(
        "drop-refresh", account.id, "petrov", expires, sid="other"
    )
    await db_session.commit()

    result = await revoke_my_sessions(
        session=db_session,
        identity=_identity(profile.id),
        context=_ctx([PERM_ACCOUNT_MANAGE_SELF], profile.id),
        keep_current=True,
        users_access_token="keep",
        users_refresh_token="keep-refresh",
    )
    # Считаются устройства, а не токены: столько же строк исчезнет из списка.
    assert result["removed"] == 1
    assert await sessions.get_access("keep") is not None
    assert await sessions.get_refresh("keep-refresh") is not None
    assert await sessions.get_access("drop") is None
    assert await sessions.get_refresh("drop-refresh") is None


# --- цветовая схема интерфейса ---------------------------------------------------------


@pytest.mark.asyncio
async def test_ui_scheme_round_trips_through_preferences(db_session):
    from src.api.routers.auth import (
        PreferencesUpdate,
        me_preferences,
        update_me_preferences,
    )

    profile, _ = await _person_with_login(db_session)

    # По умолчанию выбор не сделан — портал подставит свой (фиолетовый).
    current = await me_preferences(
        identity=_identity(profile.id), session=db_session
    )
    assert current.ui_scheme == ""

    saved = await update_me_preferences(
        body=PreferencesUpdate(ui_scheme="green"),
        identity=_identity(profile.id),
        session=db_session,
    )
    assert saved.ui_scheme == "green"

    again = await me_preferences(identity=_identity(profile.id), session=db_session)
    assert again.ui_scheme == "green"


def test_unknown_ui_scheme_is_rejected():
    import pydantic

    from src.api.routers.auth import PreferencesUpdate

    # Схема попадает в CSS-селектор [data-scheme=...], поэтому список закрытый.
    with pytest.raises(pydantic.ValidationError):
        PreferencesUpdate(ui_scheme="rainbow")
