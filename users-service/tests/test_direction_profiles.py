import pytest
from fastapi import HTTPException

from src.api.routers.direction_profiles import list_direction_profiles
from src.api.routers.directions import list_directions
from src.api.routers.study_groups import _validate_profile, list_study_groups
from src.db.models import CatalogDirection, DirectionProfile
from src.permissions.catalog import PERM_SYSTEM_ADMIN
from src.permissions.catalog import PERM_DIRECTIONS_VIEW_UNIT
from src.repositories.profile_repository import ProfileRepository
from src.repositories.structure_repository import DirectionRepository, StudyGroupRepository, SubdivisionRepository
from src.services.policy import build_context


@pytest.mark.asyncio
async def test_direction_has_multiple_profiles_and_group_exposes_both_names(db_session):
    db_session.add(CatalogDirection(code="09.03.02", name="Информационные системы и технологии"))
    db_session.add(CatalogDirection(code="09.03.03", name="Прикладная информатика"))
    db_session.add_all([
        DirectionProfile(id=1196, source_id=1196, direction_code="09.03.02", name="Фуллстек разработка", education_level_id=1),
        DirectionProfile(id=1197, source_id=1197, direction_code="09.03.02", name="Компьютерный дизайн", education_level_id=1),
        DirectionProfile(id=1198, source_id=1198, direction_code="09.03.02", name="Не преподаётся", education_level_id=1),
        DirectionProfile(id=2200, source_id=2200, direction_code="09.03.03", name="Бизнес-информатика", education_level_id=1),
    ])
    sub = await SubdivisionRepository(db_session).create(name="Кафедра", type="department", slug="kafedra")
    offering = await DirectionRepository(db_session).create(
        name="Фуллстек разработка", code="09.03.02", group_prefix="ЭФБО",
        slug="fullstack", subdivision_id=sub.id, catalog_profile_id=1196,
    )
    await StudyGroupRepository(db_session).create(
        title="ЭФБО-01-26", slug="efbo-01-26", direction_id=offering.id, profile_id=1196,
    )
    await StudyGroupRepository(db_session).create(
        title="ЭФБО-02-26", slug="efbo-02-26", direction_id=offering.id, profile_id=1197,
    )
    other_sub = await SubdivisionRepository(db_session).create(
        name="Другая кафедра", type="department", slug="drugaya-kafedra"
    )
    await DirectionRepository(db_session).create(
        name="Бизнес-информатика", code="09.03.03", group_prefix="БИБО",
        slug="business", subdivision_id=other_sub.id, catalog_profile_id=2200,
    )
    manager = await ProfileRepository(db_session).create(full_name="Сотрудник")
    await ProfileRepository(db_session).set_subdivisions(manager, [sub.id])
    await db_session.commit()
    context = build_context([PERM_SYSTEM_ADMIN], None, profile_id=1)

    catalog = await list_direction_profiles(session=db_session, context=context)
    assert {(p["direction_code"], p["name"]) for p in catalog["items"]} == {
        ("09.03.02", "Фуллстек разработка"),
        ("09.03.02", "Компьютерный дизайн"),
        ("09.03.03", "Бизнес-информатика"),
    }
    manager = await ProfileRepository(db_session).get_by_id(manager.id)
    scoped = await list_direction_profiles(
        session=db_session,
        context=build_context([PERM_DIRECTIONS_VIEW_UNIT], manager),
    )
    assert {p["id"] for p in scoped["items"]} == {1196, 1197}
    directions = await list_directions(session=db_session, context=context)
    own_direction = next(d for d in directions["items"] if d["id"] == offering.id)
    assert own_direction["name"] == "Информационные системы и технологии"
    assert own_direction["profile_name"] == "Фуллстек разработка"
    groups = await list_study_groups(limit=None, offset=0, session=db_session, context=context)
    assert {g["profile_name"] for g in groups["items"]} == {
        "Фуллстек разработка", "Компьютерный дизайн"
    }

    with pytest.raises(HTTPException) as exc:
        await _validate_profile(db_session, 2200, offering.id)
    assert exc.value.status_code == 400
