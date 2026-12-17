"""Independent event-document staff selection contracts in isolated SQLite."""
import pytest

from src.api.routers.internal import event_department_people, DepartmentPeopleIn
from src.db.models import CuratorGroup, Direction, StudyGroup
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from tests.test_directory_access import _seed


async def person(session, name, unit, codes, *, active=True):
    roles = RoleRepository(session)
    ids = []
    names = {"academic_acting_department_head": "И. о. заведующего кафедрой",
        "academic_professor": "Профессор", "academic_senior_lecturer": "Старший преподаватель"}
    for code in codes:
        role = await roles.get_by_code(code)
        if role is None:
            role = await roles.create(code=code, name=names.get(code, code))
        ids.append(role.id)
    repo = ProfileRepository(session)
    profile = await repo.create(full_name=name, is_active=active)
    await repo.set_roles(profile, ids)
    await repo.set_subdivisions(profile, [unit.id])
    await session.commit()
    return profile


async def groups(session, profile, unit, count):
    direction = Direction(name="Проверка направления " + str(profile.id), slug="direction-" + str(profile.id), subdivision_id=unit.id)
    session.add(direction)
    await session.flush()
    for n in range(count):
        group = StudyGroup(title=f"TEST-{profile.id}-{n}", slug=f"test-{profile.id}-{n}", direction_id=direction.id)
        session.add(group)
        await session.flush()
        session.add(CuratorGroup(profile_id=profile.id, study_group_id=group.id))
    await session.commit()
    await session.refresh(profile, attribute_names=["curator_links"])


async def lookup(session, *units):
    return (await event_department_people(DepartmentPeopleIn(subdivision_ids=[u.id for u in units]), session))["items"]


@pytest.mark.asyncio
async def test_education_staff_different_from_head_is_chosen_even_with_more_groups_elsewhere(db_session):
    unit, other = await _seed(db_session)
    head = await person(db_session, "Иванов Иван Иванович", unit, ["department_head"])
    unit.head_profile_id = head.id
    educator = await person(db_session, "Петрова Анна Петровна", unit, ["teacher", "educational_work_responsible"])
    curator = await person(db_session, "Сидоров Пётр Иванович", unit, ["teacher", "curator"])
    await groups(db_session, curator, unit, 3)
    result = (await lookup(db_session, unit))[0]
    assert result["head"]["profile_id"] == head.id
    assert result["education_responsible"]["profile_id"] == educator.id
    assert result["accompanying"]["profile_id"] == educator.id


@pytest.mark.asyncio
async def test_educator_is_head_then_separate_staff_with_most_groups_is_chosen(db_session):
    unit, other = await _seed(db_session)
    head = await person(db_session, "Иванов Иван Иванович", unit, ["department_head", "educational_work_responsible"])
    unit.head_profile_id = head.id
    first = await person(db_session, "Петрова Анна Петровна", unit, ["teacher", "curator"])
    best = await person(db_session, "Сидоров Пётр Иванович", unit, ["academic_senior_lecturer", "curator"])
    await groups(db_session, first, unit, 1)
    await groups(db_session, best, unit, 3)
    result = (await lookup(db_session, unit))[0]
    assert result["head"]["profile_id"] == result["education_responsible"]["profile_id"] == head.id
    assert result["accompanying"]["profile_id"] == best.id
    assert result["accompanying"]["position"] == "Старший преподаватель"


@pytest.mark.asyncio
async def test_other_department_inactive_and_student_do_not_become_accompanying(db_session):
    unit, other = await _seed(db_session)
    head = await person(db_session, "Иванов Иван Иванович", unit, ["department_head", "educational_work_responsible"])
    unit.head_profile_id = head.id
    await person(db_session, "Неактивная Анна Петровна", unit, ["teacher", "educational_work_responsible"], active=False)
    await person(db_session, "Студент Иван Петрович", unit, ["student", "student_curator"])
    await person(db_session, "Чужая Анна Петровна", other, ["teacher", "educational_work_responsible"])
    result = (await lookup(db_session, unit))[0]
    assert result["head"]["profile_id"] == head.id
    assert result["accompanying"] is None


@pytest.mark.asyncio
async def test_acting_head_own_department_and_request_order(db_session):
    unit, other = await _seed(db_session)
    acting = await person(db_session, "Иванова Анна Петровна", unit, ["academic_acting_department_head", "academic_professor"])
    ordinary = await person(db_session, "Сидоров Иван Иванович", other, ["department_head"])
    result = await lookup(db_session, other, unit)
    assert [r["subdivision_id"] for r in result] == [other.id, unit.id]
    assert result[0]["head"]["profile_id"] == ordinary.id
    assert result[1]["head"]["profile_id"] == acting.id
    assert result[1]["signatory"]["profile_id"] == acting.id
    assert result[1]["signature_role"] == "и. о. зав. кафедрой"
    assert not result[1]["control_exception"]


@pytest.mark.asyncio
async def test_ne_exception_requires_correct_person_and_correct_role_and_does_not_replace_actual_head(db_session):
    ne, ordinary = await _seed(db_session)
    ne.short_name = "НЭ"
    head = await person(db_session, "Сигов Александр Сергеевич", ne, ["department_head"])
    ne.head_profile_id = head.id
    wrong = await person(db_session, "Миронов Александр Николаевич", ne, ["deputy_department_head"])
    exact = await person(db_session, "Миронов Алексей Николаевич", ne, ["academic_professor"])
    result = (await lookup(db_session, ne))[0]
    assert result["head"]["profile_id"] == head.id
    assert result["signatory"] is None
    deputy = await RoleRepository(db_session).get_by_code("deputy_department_head")
    prof = await RoleRepository(db_session).get_by_code("academic_professor")
    await ProfileRepository(db_session).set_roles(exact, [deputy.id, prof.id])
    await db_session.commit()
    result = (await lookup(db_session, ne))[0]
    assert result["signatory"]["profile_id"] == exact.id
    assert ne.head_profile_id == head.id


@pytest.mark.asyncio
async def test_empty_department_does_not_invent_head_or_educator(db_session):
    unit, other = await _seed(db_session)
    result = (await lookup(db_session, unit))[0]
    assert result["head"] is result["education_responsible"] is result["accompanying"] is result["signatory"] is None
