import pytest

from src.config import Settings
from src.core.security import hash_password
from src.db.models import ADMIN_ROLE, CURATOR_ROLE, EMPLOYEE_ROLE, CuratorGroup, Role
from src.permissions.catalog import (
    ALL_PERMISSION_CODES,
    PERM_ADMISSION_VIEW,
    PERM_BROADCASTS_CREATE_CURATED,
    PERM_BROADCASTS_MANAGE_OWN,
    PERM_BROADCASTS_VIEW_OWN,
    PERM_SYSTEM_ADMIN,
)
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.session_repository import SessionRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.auth_service import (
    AccountInactive,
    AuthService,
    ClientInfo,
    InvalidCredentials,
)


def make_settings(**overrides) -> Settings:
    base = dict(
        database_url="sqlite+aiosqlite:///unused",
        access_ttl_minutes=15,
        refresh_ttl_days=30,
    )
    base.update(overrides)
    return Settings(**base)


async def _create_login(session, username, password, role_codes=(), *, is_active=True):
    roles = RoleRepository(session)
    await roles.ensure_seed()
    profiles = ProfileRepository(session)
    accounts = AccountRepository(session)
    profile = await profiles.create(full_name=username)
    account = await accounts.create(
        profile_id=profile.id,
        username=username,
        password_hash=hash_password(password),
        is_active=is_active,
    )
    role_ids = [(await roles.get_by_code(code)).id for code in role_codes]
    if role_ids:
        await profiles.set_roles(profile, role_ids)
    await session.commit()
    return profile, account


@pytest.mark.asyncio
async def test_login_success_and_verify(db_session):
    await _create_login(db_session, "alice", "s3cret123", [CURATOR_ROLE])

    service = AuthService(db_session, make_settings())
    result = await service.login("alice", "s3cret123")
    assert result.account.username == "alice"
    await db_session.commit()

    identity = await service.verify(result.access_token)
    assert identity is not None
    assert identity.username == "alice"
    assert identity.roles == [CURATOR_ROLE]
    assert identity.highest_role == CURATOR_ROLE
    # Приёмная кампания -- только у ролей приёмной комиссии и руководства.
    assert PERM_ADMISSION_VIEW not in identity.permissions
    assert PERM_BROADCASTS_CREATE_CURATED in identity.permissions

    assert PERM_BROADCASTS_MANAGE_OWN in identity.permissions
    assert PERM_BROADCASTS_VIEW_OWN in identity.permissions


async def _create_group(db_session):
    subdivisions = SubdivisionRepository(db_session)
    subdivision = await subdivisions.create(
        name="Кафедра", type="department", slug=await subdivisions.make_slug("Кафедра")
    )
    directions = DirectionRepository(db_session)
    direction = await directions.create(
        name="Направление",
        code="09.03.01",
        group_prefix="ЭФБО",
        slug=await directions.make_slug("Направление"),
        subdivision_id=subdivision.id,
    )
    groups = StudyGroupRepository(db_session)
    return await groups.create(
        title="ЭФБО-01-26",
        slug=await groups.make_slug("ЭФБО-01-26"),
        direction_id=direction.id,
    )


@pytest.mark.asyncio
async def test_identity_carries_role_name_of_custom_role(db_session):
    """Название роли идёт вместе с кодом: у пользовательской роли его знает
    только база, а шапка иначе показывает слаг вместо названия."""
    await RoleRepository(db_session).ensure_seed()
    role = Role(
        code="custom_unit_head",
        name="Руководитель центра",
        description="",
        level=0,
        is_system=False,
    )
    db_session.add(role)
    await db_session.flush()
    profile, _ = await _create_login(db_session, "unit_head", "pw123456")
    await ProfileRepository(db_session).set_roles(profile, [role.id])
    await db_session.commit()

    service = AuthService(db_session, make_settings())
    result = await service.login("unit_head", "pw123456")
    await db_session.commit()
    identity = await service.verify(result.access_token)

    assert identity.highest_role == "custom_unit_head"
    assert identity.highest_role_name == "Руководитель центра"


@pytest.mark.asyncio
async def test_identity_reports_whether_person_curates_groups(db_session):
    """Раздел «Куратору» строится вокруг своих групп, поэтому личность несёт
    сам факт кураторства, а не только права."""
    profile, _ = await _create_login(db_session, "curator", "pw123456", [CURATOR_ROLE])
    group = await _create_group(db_session)
    await db_session.commit()

    service = AuthService(db_session, make_settings())
    result = await service.login("curator", "pw123456")
    await db_session.commit()
    assert (await service.verify(result.access_token)).curates_groups is False

    db_session.add(CuratorGroup(profile_id=profile.id, study_group_id=group.id))
    await db_session.commit()
    db_session.expire_all()

    assert (await service.verify(result.access_token)).curates_groups is True


@pytest.mark.asyncio
async def test_permissions_are_union_of_roles(db_session):

    await _create_login(db_session, "multi", "pw123456", [EMPLOYEE_ROLE, CURATOR_ROLE])
    service = AuthService(db_session, make_settings())
    result = await service.login("multi", "pw123456")
    await db_session.commit()
    identity = await service.verify(result.access_token)
    assert PERM_ADMISSION_VIEW not in identity.permissions
    assert PERM_BROADCASTS_CREATE_CURATED in identity.permissions

    assert identity.highest_role == CURATOR_ROLE


@pytest.mark.asyncio
async def test_admin_role_grants_all_permissions(db_session):
    await _create_login(db_session, "root", "pw123456", [ADMIN_ROLE])
    service = AuthService(db_session, make_settings())
    result = await service.login("root", "pw123456")
    await db_session.commit()
    identity = await service.verify(result.access_token)

    assert set(identity.permissions) == set(ALL_PERMISSION_CODES)
    assert PERM_SYSTEM_ADMIN in identity.permissions
    assert identity.highest_role == ADMIN_ROLE


@pytest.mark.asyncio
async def test_login_wrong_password_rejected(db_session):
    await _create_login(db_session, "bob", "correct-horse")
    service = AuthService(db_session, make_settings())
    with pytest.raises(InvalidCredentials):
        await service.login("bob", "wrong-password")


@pytest.mark.asyncio
async def test_inactive_account_rejected(db_session):
    _profile, account = await _create_login(
        db_session, "carol", "pw123456", is_active=False
    )
    service = AuthService(db_session, make_settings())
    with pytest.raises(AccountInactive):
        await service.login("carol", "pw123456")
    assert account.is_active is False


@pytest.mark.asyncio
async def test_refresh_rotates_tokens_and_revokes_old_access(db_session):
    await _create_login(db_session, "dave", "pw123456")
    service = AuthService(db_session, make_settings())
    first = await service.login("dave", "pw123456")
    await db_session.commit()

    refreshed = await service.refresh(first.refresh_token)
    await db_session.commit()

    assert refreshed.access_token != first.access_token
    assert refreshed.refresh_token != first.refresh_token
    assert await service.verify(first.access_token) is None
    assert (await service.verify(refreshed.access_token)).username == "dave"

    with pytest.raises(InvalidCredentials):
        await service.refresh(first.refresh_token)


class _FakeRequest:
    """Достаточно того, что читает `client_ip`: заголовки и адрес сокета."""

    def __init__(self, headers: dict, host: str = "172.18.0.1"):
        self.headers = {k.lower(): v for k, v in headers.items()}
        self.client = type("C", (), {"host": host})()


def test_client_ip_trusts_the_proxy_over_the_caller():
    from src.api.dependencies import client_ip

    # X-Real-IP ставит гейтвей, вычистив одноимённый заголовок запроса, — он главный.
    assert (
        client_ip(
            _FakeRequest(
                {"X-Real-IP": "203.0.113.8", "X-Forwarded-For": "198.51.100.1"}
            )
        )
        == "203.0.113.8"
    )
    # Без него берётся правый конец цепочки: его дописал ближайший прокси. Всё, что
    # левее, пришло со слов клиента, и подставить туда чужой адрес может кто угодно.
    assert (
        client_ip(_FakeRequest({"X-Forwarded-For": "198.51.100.1, 203.0.113.7"}))
        == "203.0.113.7"
    )
    # Прямое подключение — адрес сокета.
    assert client_ip(_FakeRequest({}, host="203.0.113.9")) == "203.0.113.9"


def test_client_ip_ignores_values_that_are_not_addresses():
    """Заголовок — текст от клиента: в историю сессий должен попасть только адрес."""
    from src.api.dependencies import client_ip

    assert client_ip(_FakeRequest({"X-Real-IP": "не адрес"}, host="")) == ""
    # Мусор в заголовке не должен прятать адрес, который видел прокси.
    assert (
        client_ip(
            _FakeRequest({"X-Real-IP": "unknown", "X-Forwarded-For": "203.0.113.7"})
        )
        == "203.0.113.7"
    )
    # Порт и IPv6-обёртка вокруг IPv4 — форматы, а не разные адреса.
    assert client_ip(_FakeRequest({"X-Real-IP": "203.0.113.7:51234"})) == "203.0.113.7"
    assert (
        client_ip(_FakeRequest({"X-Real-IP": "::ffff:203.0.113.7"})) == "203.0.113.7"
    )
    assert client_ip(_FakeRequest({"X-Real-IP": "[2001:db8::1]"})) == "2001:db8::1"


@pytest.mark.asyncio
async def test_login_records_the_client_and_refresh_carries_it_over(db_session):
    """Ротация токенов не должна выглядеть как новый вход.

    `sid` и время входа переезжают на новую запись, иначе список «Активных сессий»
    обновлялся бы новой строкой каждые несколько минут, а завершить сеанс на
    конкретном устройстве было бы нечем.
    """
    await _create_login(db_session, "grace", "pw123456")
    service = AuthService(db_session, make_settings())
    sessions = SessionRepository(db_session)

    first = await service.login(
        "grace",
        "pw123456",
        ClientInfo(user_agent="Mozilla/5.0 Chrome/120.0", ip="10.0.0.7"),
    )
    await db_session.commit()
    before = await sessions.get_refresh(first.refresh_token)
    assert before.sid is not None
    assert before.user_agent == "Mozilla/5.0 Chrome/120.0"
    assert before.ip == "10.0.0.7"
    # Устройству выданы обе половины пары — иначе «завершить» не достанет access-токен.
    assert (await sessions.get_access(first.access_token)).sid == before.sid

    # Заголовков в запросе на обновление может и не быть — данные берутся со старой записи.
    refreshed = await service.refresh(first.refresh_token, ClientInfo())
    await db_session.commit()
    after = await sessions.get_refresh(refreshed.refresh_token)
    assert after.sid == before.sid
    assert after.created_at == before.created_at
    assert after.user_agent == "Mozilla/5.0 Chrome/120.0"
    assert after.ip == "10.0.0.7"


@pytest.mark.asyncio
async def test_logout_revokes_session(db_session):
    await _create_login(db_session, "erin", "pw123456")
    service = AuthService(db_session, make_settings())
    result = await service.login("erin", "pw123456")
    await db_session.commit()

    await service.logout(result.access_token, result.refresh_token)
    await db_session.commit()

    assert await service.verify(result.access_token) is None
    with pytest.raises(InvalidCredentials):
        await service.refresh(result.refresh_token)


@pytest.mark.asyncio
async def test_role_reassignment_actually_persists_join_rows(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    employee_role = await roles.get_by_code(EMPLOYEE_ROLE)
    curator_role = await roles.get_by_code(CURATOR_ROLE)

    profiles = ProfileRepository(db_session)
    profile = await profiles.create(full_name="frank")
    await profiles.set_roles(profile, [employee_role.id, curator_role.id])
    await db_session.commit()

    reloaded = await profiles.get_by_id(profile.id)
    assert sorted(reloaded.role_codes) == [CURATOR_ROLE, EMPLOYEE_ROLE]

    await profiles.set_roles(reloaded, [])
    await db_session.commit()
    cleared = await profiles.get_by_id(profile.id)
    assert cleared.role_codes == []

    await profiles.set_roles(cleared, [employee_role.id])
    await profiles.set_roles(cleared, [employee_role.id])
    await db_session.commit()
    deduped = await profiles.get_by_id(profile.id)
    assert deduped.role_codes == [EMPLOYEE_ROLE]
