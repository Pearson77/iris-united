"""Проверяет временное сокрытие персональных данных профиля.

Флаг `USERS_HIDE_PERSONAL_FIELDS` убирает из портала контакты, дату рождения и
личный номер студента. Данные остаются в БД и в схеме ответа — сервис отдаёт их
пустыми и, что важнее, игнорирует на записи: форма, которая этих полей больше не
видит, не должна затирать их пустотой. Здесь проверяется и то, и другое, а заодно
что вид затрат под сокрытие не попал.

Отдельной фикстуры, включающей флаг, нет: он включён по умолчанию, а снимает его
`personal_fields_visible` из `conftest.py`.
"""

from datetime import date

import pytest
from fastapi import HTTPException

from src.api.routers.me import (
    SelfContact,
    SelfContactsUpdate,
    update_my_contacts,
)
from src.api.routers.profiles import ProfileUpdate, update_profile
from src.api.routers.study_groups import list_group_students
from src.api.serialization import ProfileMask, serialize_profile
from src.core.security import hash_password
from src.db.models import (
    ADMIN_ROLE,
    FUNDING_TYPE_BUDGET,
    SUBDIVISION_TYPE_DEPARTMENT,
)
from src.permissions.catalog import (
    PERM_PROFILE_CONTACTS_UPDATE_SELF,
    PERM_SYSTEM_ADMIN,
)
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.auth_service import VerifiedIdentity
from src.services.policy import build_context


def _identity(uid: int = 1) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=uid,
        username="actor",
        roles=[ADMIN_ROLE],
        highest_role=ADMIN_ROLE,
        permissions=[PERM_SYSTEM_ADMIN],
    )


def _admin_context(uid: int = 1):
    return build_context([PERM_SYSTEM_ADMIN], None, profile_id=uid)


async def _student_with_personal_data(session):
    """Создаёт студента с заполненными контактами, датой рождения и номером.

    Заполняем в обход API — репозиторием: сам API при включённом сокрытии эти
    поля игнорирует, а нам нужны непустые данные в БД, чтобы было что скрывать.
    """
    await RoleRepository(session).ensure_seed()
    profiles = ProfileRepository(session)
    profile = await profiles.create(
        full_name="Петров Пётр",
        birth_date=date(2001, 1, 1),
        personal_number="0000123",
        funding_type=FUNDING_TYPE_BUDGET,
    )
    await profiles.set_contacts(profile, [("email", "p@example.com")])
    await session.commit()
    return await profiles.get_by_id(profile.id)


@pytest.mark.asyncio
async def test_personal_data_is_empty_even_under_the_full_mask(db_session):
    profile = await _student_with_personal_data(db_session)

    # `ProfileMask.full()` — самый широкий доступ, какой бывает: он же стоит на
    # собственном профиле и на внутренних вызовах. Сокрытие сильнее и его.
    serialized = serialize_profile(profile, ProfileMask.full())
    assert serialized["contacts"] == []
    # Explicit birthday feature exception: the object mask still controls DOB,
    # while contact values and personal numbers remain globally hidden.
    assert serialized["birth_date"] == "2001-01-01"
    assert serialized["personal_number"] == ""

    # Вид затрат в список скрываемого не входит и остаётся виден.
    assert serialized["funding_type"] == FUNDING_TYPE_BUDGET


@pytest.mark.asyncio
async def test_personal_data_is_visible_again_when_the_flag_is_off(
    db_session, personal_fields_visible
):
    profile = await _student_with_personal_data(db_session)

    serialized = serialize_profile(profile, ProfileMask.full())
    assert [c["value"] for c in serialized["contacts"]] == ["p@example.com"]
    assert serialized["birth_date"] == "2001-01-01"
    assert serialized["personal_number"] == "0000123"


@pytest.mark.asyncio
async def test_updating_a_profile_does_not_wipe_the_hidden_data(db_session):
    profile = await _student_with_personal_data(db_session)

    # Ровно то, что прислала бы старая форма, которая этих полей уже не видит:
    # пустая дата, пустой номер, пустой список контактов. Затирать нечем.
    await update_profile(
        profile.id,
        ProfileUpdate(
            surname="Петров",
            birth_date=None,
            personal_number="",
            contacts=[],
        ),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )

    fresh = await ProfileRepository(db_session).get_by_id(profile.id)
    assert fresh.surname == "Петров"  # обычные поля сохраняются как раньше
    assert fresh.birth_date == date(2001, 1, 1)
    assert fresh.personal_number == "0000123"
    assert [c.value for c in fresh.contacts] == ["p@example.com"]


@pytest.mark.asyncio
async def test_group_roster_hides_the_personal_number(db_session):
    subs = SubdivisionRepository(db_session)
    sub = await subs.create(
        name="Кафедра ИКБО",
        type=SUBDIVISION_TYPE_DEPARTMENT,
        slug=await subs.make_slug("Кафедра ИКБО"),
    )
    dirs = DirectionRepository(db_session)
    direction = await dirs.create(
        name="Программная инженерия",
        code="09.03.04",
        group_prefix="ИКБО",
        slug=await dirs.make_slug("Программная инженерия"),
        subdivision_id=sub.id,
    )
    groups = StudyGroupRepository(db_session)
    group = await groups.create(
        title="ИКБО-01-24",
        slug=await groups.make_slug("ИКБО-01-24"),
        direction_id=direction.id,
    )
    profiles = ProfileRepository(db_session)
    await profiles.create(
        full_name="Петров Пётр",
        study_group_id=group.id,
        personal_number="0000123",
    )
    await db_session.commit()

    # Состав группы — второй путь чтения номера, мимо `ProfileMask`: он закрыт
    # правами на группу, а не на каждого человека. Сокрытие действует и здесь.
    items = (await list_group_students(group.id, db_session, _admin_context()))["items"]
    assert [i["personal_number"] for i in items] == [""]


@pytest.mark.asyncio
async def test_self_service_contacts_editing_is_refused(db_session):
    profiles = ProfileRepository(db_session)
    accounts = AccountRepository(db_session)
    profile = await profiles.create(full_name="Петров Пётр")
    await accounts.create(
        profile_id=profile.id,
        username="petrov",
        password_hash=hash_password("old-password"),
    )
    await db_session.commit()

    # Тихий 200 без записи был бы обманом: человек не видит своих контактов и
    # сохранить их не может — эндпоинт говорит об этом прямо.
    with pytest.raises(HTTPException) as exc:
        await update_my_contacts(
            SelfContactsUpdate(
                contacts=[SelfContact(type="email", value="p@example.com")]
            ),
            session=db_session,
            identity=VerifiedIdentity(
                user_id=profile.id,
                username="petrov",
                roles=["employee"],
                highest_role="employee",
                permissions=[PERM_PROFILE_CONTACTS_UPDATE_SELF],
            ),
            context=build_context(
                [PERM_PROFILE_CONTACTS_UPDATE_SELF], None, profile_id=profile.id
            ),
        )
    assert exc.value.status_code == 403
