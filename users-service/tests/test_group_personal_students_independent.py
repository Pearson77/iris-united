"""Independent SQL tests of the narrow optional active-student filter.

Uses an isolated in-memory database, real roles/repositories and the actual
internal route. No token middleware, browser, SMTP, or production calls.
"""
import pytest

from src.api.routers.internal import AudienceResolveIn, resolve_audience
from src.db.models import CuratorGroup, EMPLOYEE_ROLE, STUDENT_ROLE
from src.repositories.role_repository import RoleRepository
from tests.test_email_audience_independent import email_scene


async def lookup(scene, *, students_only=None, ids=None, actor_id=185):
    args = {"items": [{"type": "study_group", "ids": ids or [scene["groups"][0]]}], "actor_id": actor_id}
    if students_only is not None:
        args["students_only"] = students_only
    return await resolve_audience(AudienceResolveIn(**args), session=scene["db"])


async def varied(scene):
    await scene["add"](201, group=scene["groups"][0], active=False)
    await scene["add"](202, group=scene["groups"][0], student=False)
    await scene["add"](203, group=scene["groups"][1])


@pytest.mark.asyncio
async def test_independent_students_only_uses_real_active_flag_and_real_student_role(email_scene):
    await varied(email_scene)
    result = await lookup(email_scene, students_only=True)
    assert [r["profile_id"] for r in result["recipients"]] == [200]


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [None, False])
async def test_mandatory_suppression_cannot_be_disabled_by_legacy_flag(email_scene, flag):
    await varied(email_scene)
    result = await lookup(email_scene, students_only=flag)
    assert {r["profile_id"] for r in result["recipients"]} == {200}  # inactive and unconfirmed enrollment stay excluded


@pytest.mark.asyncio
async def test_independent_multi_group_filter_keeps_each_active_student_once(email_scene):
    await varied(email_scene)
    result = await lookup(email_scene, students_only=True,
                          ids=[email_scene["groups"][0], email_scene["groups"][1], email_scene["groups"][0]])
    assert {r["profile_id"] for r in result["recipients"]} == {200, 203}
    assert len(result["recipients"]) == 2


@pytest.mark.asyncio
async def test_independent_student_with_extra_staff_role_remains_student(email_scene):
    scene = email_scene
    roles = RoleRepository(scene["db"])
    student = await roles.get_by_code(STUDENT_ROLE)
    employee = await roles.get_by_code(EMPLOYEE_ROLE)
    profile = await scene["add"](204, group=scene["groups"][0])
    await scene["profiles"].set_roles(profile, [student.id, employee.id])
    await scene["db"].commit()
    result = await lookup(scene, students_only=True)
    assert {r["profile_id"] for r in result["recipients"]} == {200, 204}


@pytest.mark.asyncio
async def test_independent_no_messenger_id_is_not_confused_with_inactive_student(email_scene):
    result = await lookup(email_scene, students_only=True)
    assert len(result["recipients"]) == 1
    assert result["recipients"][0]["max_user_id"] is None
    assert result["recipients"][0]["telegram_user_id"] is None


@pytest.mark.asyncio
async def test_independent_narrow_filter_still_respects_curator_scope(email_scene):
    scene = email_scene
    await varied(scene)
    scene["owner"].direct_permissions = ["broadcasts.create.curated"]
    scene["db"].add(CuratorGroup(profile_id=185, study_group_id=scene["groups"][0]))
    await scene["db"].commit()
    scene["db"].expire_all()
    result = await lookup(scene, students_only=True, ids=scene["groups"])
    assert [r["profile_id"] for r in result["recipients"]] == [200]


@pytest.mark.asyncio
@pytest.mark.parametrize("actor_id", [None, 0, 999999])
async def test_independent_unknown_actor_does_not_gain_students_by_enabling_filter(email_scene, actor_id):
    result = await lookup(email_scene, students_only=True, actor_id=actor_id)
    assert result["recipients"] == []

