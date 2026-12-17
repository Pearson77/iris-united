import pytest
from sqlalchemy import select
from scripts.import_mailing_catalog import department_assignments
from src.db.models import StudyGroup, Subdivision
from src.services.audience_service import AudienceService, ActorScope
from src.repositories.structure_repository import StudyGroupRepository
from tests.test_broadcast_suppression_independent import suppression_scene  # noqa
from tests.test_email_audience_independent import email_scene  # noqa


@pytest.mark.asyncio
async def test_year_group_department_override_preserves_shared_program_and_scope(suppression_scene):
    s = suppression_scene; db = s["db"]
    old = await db.get(StudyGroup, s["groups"][0])
    new = await db.get(StudyGroup, s["groups"][1])
    old_department = old.direction.subdivision_id
    new_department = new.direction.subdivision_id
    shared_direction = old.direction_id
    new.direction_id = shared_direction
    new.subdivision_id = new_department
    from src.db.models import Role
    list(await db.scalars(select(Role)))  # refresh fixture-held expired role instances
    await s["add"](201, group=new.id, addresses=["newstudent@example.test"])
    await db.commit(); db.expire_all()
    # Same program code, independent cohorts: direction row itself never moves.
    old = await db.get(StudyGroup, s["groups"][0]); new = await db.get(StudyGroup, s["groups"][1])
    assert old.direction.subdivision_id == new.direction.subdivision_id == old_department
    assert old.effective_subdivision_id == old_department and new.effective_subdivision_id == new_department
    for department, expected_pid, expected_group in [(old_department, 200, old.id), (new_department, 201, new.id)]:
        service = AudienceService(db); scope = ActorScope(subdivision_ids={department})
        result = await service.resolve([{"type": "direction", "ids": [shared_direction]}], scope)
        assert {r["profile_id"] for r in result["recipients"]} == {expected_pid}
        result = await service.resolve([{"type": "department", "ids": [department]}], scope)
        assert {r["profile_id"] for r in result["recipients"]} == {expected_pid}
        options = await service.options(scope)
        assert {g["id"] for g in options["study_groups"]} == {expected_group}
        assert shared_direction in {d["id"] for d in options["directions"]}
        listed = await StudyGroupRepository(db).list(subdivision_ids={department})
        assert {g.id for g in listed} == {expected_group}


@pytest.mark.asyncio
async def test_catalog_department_import_proposes_only_group_changes(suppression_scene):
    s = suppression_scene; db = s["db"]
    groups = [await db.get(StudyGroup, gid) for gid in s["groups"]]
    departments = list(await db.scalars(select(Subdivision)))
    for index, department in enumerate(departments): department.short_name = f"D{index}"
    await db.flush()
    department = departments[1]
    definitions = [{"kind": "group", "group": g.title, "address": f"g{g.id}-iripnews@mirea.ru"} for g in groups]
    definitions.append({"kind": "department", "abbreviation": department.short_name,
        "address": "dept-iripnews@mirea.ru", "members": [n["address"] for n in definitions]})
    assignments, aliases, changes = await department_assignments(db, {"lists": definitions})
    assert set(assignments) == set(s["groups"])
    assert len(changes) == 1 and changes[0]["group_id"] == groups[0].id
    assert groups[0].subdivision_id is None  # dry-run helper does not mutate
    assert aliases[department.id][1] == "dept-iripnews@mirea.ru"


@pytest.mark.asyncio
async def test_staff_role_with_verified_enrollment_is_still_a_student_audience_member(suppression_scene):
    from src.db.models import Role
    from src.api.routers.internal import AudienceResolveIn, email_audience
    s = suppression_scene; db = s["db"]
    profile = await s["profiles"].get_by_id(200)
    role = await db.scalar(select(Role).where(Role.code == "admin"))
    await s["profiles"].set_roles(profile, [role.id])
    await db.commit(); db.expire_all()
    result = await email_audience(AudienceResolveIn(actor_id=999, items=[{"type": "all_students"}]), db)
    assert {r["profile_id"] for r in result["recipients"]} == {200}
    profile = await s["profiles"].get_by_id(200)
    profile.broadcast_education_allowed = False
    await db.commit(); db.expire_all()
    result = await email_audience(AudienceResolveIn(actor_id=999, items=[{"type": "all_students"}]), db)
    assert result["recipients"] == []
    assert (await s["profiles"].get_by_id(200)).role_codes == ["admin"]
