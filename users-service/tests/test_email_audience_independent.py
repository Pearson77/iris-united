"""Independent contract tests for the dedicated mailbox audience resolver.

Real ORM repositories and an isolated SQLite database are used. The route is
called directly; these tests deliberately do not claim to test the internal
token middleware, SMTP or production data.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.api.routers.internal import AudienceResolveIn, email_audience
from src.core.database import make_engine
from src.db.models import Base, CuratorGroup, BroadcastEnrollment, EMPLOYEE_ROLE, STUDENT_ROLE
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)


@pytest_asyncio.fixture
async def email_scene():
    """Avoid both a shared test database file and any configured real DB URL."""
    engine = make_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        profiles = ProfileRepository(session)
        roles = RoleRepository(session)
        await roles.ensure_seed()
        student_role = await roles.get_by_code(STUDENT_ROLE)
        employee_role = await roles.get_by_code(EMPLOYEE_ROLE)
        owner = await profiles.create(
            id=185, full_name="Mailbox Owner", is_active=True,
            direct_permissions=["broadcasts.create.global"],
        )
        await profiles.set_roles(owner, [employee_role.id])
        await profiles.set_contacts(owner, [("email", "solovev_aa@mirea.ru")])
        account = await AccountRepository(session).create(
            profile_id=owner.id, username="independent-owner",
            password_hash="unused-in-direct-route-tests", is_active=True,
        )
        subdivisions = SubdivisionRepository(session)
        directions = DirectionRepository(session)
        groups = StudyGroupRepository(session)
        group_ids = []
        for index in (1, 2):
            subdivision = await subdivisions.create(
                name=f"Department {index}", type="department", slug=f"department-{index}",
            )
            direction = await directions.create(
                name=f"Direction {index}", code=f"09.03.0{index}",
                group_prefix="TEST", slug=f"direction-{index}", subdivision_id=subdivision.id,
            )
            group = await groups.create(
                title=f"ИКБО-{index:02}-26", slug=f"group-{index}",
                direction_id=direction.id, course=1, education_level="bachelor",
            )
            group.broadcast_roster_verified = True
            group_ids.append(group.id)

        async def add_profile(pid, *, group=None, student=True, active=True,
                              addresses=(), permissions=(), account_active=None):
            profile = await profiles.create(
                id=pid, full_name=f"Recipient {pid}", is_active=active,
                study_group_id=group, direct_permissions=list(permissions),
            )
            if student and group:
                profile.broadcast_education_allowed = True
                session.add(BroadcastEnrollment(profile_id=pid, study_group_id=group, source_sha256="a" * 64))
            await profiles.set_roles(profile, [student_role.id if student else employee_role.id])
            await profiles.set_contacts(profile, [("email", value) for value in addresses])
            if account_active is not None:
                await AccountRepository(session).create(
                    profile_id=pid, username=f"independent-{pid}",
                    password_hash="unused-in-direct-route-tests", is_active=account_active,
                )
            await session.commit()
            return profile

        recipient = await add_profile(200, group=group_ids[0], addresses=["student@example.org"])
        await session.commit()
        yield {"db": session, "profiles": profiles, "owner": owner, "account": account,
               "recipient": recipient, "groups": group_ids, "add": add_profile}
    await engine.dispose()


async def resolve(scene, items=None, *, actor_id=185, system_context=False):
    if items is None:
        items = [{"type": "person", "ids": [200]}]
    return await email_audience(
        AudienceResolveIn(items=items, actor_id=actor_id, system_context=system_context),
        session=scene["db"],
    )


async def assert_forbidden(scene, **kwargs):
    with pytest.raises(HTTPException) as error:
        await resolve(scene, **kwargs)
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_owner_can_resolve_email_only_without_messenger_registration(email_scene):
    result = await resolve(email_scene)
    assert result["authorized"] is True
    assert len(result["recipients"]) == 1
    recipient = result["recipients"][0]
    assert recipient["profile_id"] == 200
    assert recipient["max_user_id"] is None
    assert recipient["telegram_user_id"] is None
    assert recipient["emails"] == ["student@example.org"]
    assert recipient["ambiguous_emails"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("permissions", [[], ["broadcasts.create.global"], ["system.admin"]])
async def test_another_actor_uses_shared_mailbox_only_with_broadcast_permissions(email_scene, permissions):
    await email_scene["add"](
        999, student=False, permissions=permissions,
        addresses=["solovev_aa@mirea.ru"], account_active=True,
    )
    if permissions:
        assert (await resolve(email_scene, actor_id=999))["authorized"] is True
    else:
        await assert_forbidden(email_scene, actor_id=999)


@pytest.mark.asyncio
@pytest.mark.parametrize("actor_id", [185, 999, None])
async def test_system_context_never_delegates_this_personal_mailbox(email_scene, actor_id):
    await assert_forbidden(email_scene, actor_id=actor_id, system_context=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("actor_id", [None, 0, 9999])
async def test_missing_or_unknown_actor_is_denied(email_scene, actor_id):
    await assert_forbidden(email_scene, actor_id=actor_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("revocation", ["profile", "account", "account_missing", "contact", "permission"])
async def test_owner_revocation_is_checked_on_every_resolution(email_scene, revocation):
    # First prove that the fixture represents an authorized owner, then revoke.
    assert (await resolve(email_scene))["authorized"] is True
    if revocation == "profile":
        email_scene["owner"].is_active = False
    elif revocation == "account":
        email_scene["account"].is_active = False
    elif revocation == "account_missing":
        await email_scene["db"].delete(email_scene["account"])
    elif revocation == "contact":
        await email_scene["profiles"].set_contacts(
            email_scene["owner"], [("phone", "solovev_aa@mirea.ru"), ("email", "other@example.org")],
        )
    else:
        email_scene["owner"].direct_permissions = []
    await email_scene["db"].commit()
    email_scene["db"].expire_all()
    if revocation == "contact":
        assert (await resolve(email_scene))["authorized"] is True
    else:
        await assert_forbidden(email_scene)


@pytest.mark.asyncio
async def test_owner_mail_contact_is_matched_by_normalized_address(email_scene):
    await email_scene["profiles"].set_contacts(
        email_scene["owner"], [("email", "  SOLOVEV_AA@MIREA.RU  ")],
    )
    await email_scene["db"].commit()
    assert (await resolve(email_scene))["authorized"] is True


@pytest.mark.asyncio
async def test_curated_owner_can_resolve_own_group_but_not_foreign_group_or_person(email_scene):
    scene = email_scene
    scene["owner"].direct_permissions = ["broadcasts.create.curated"]
    scene["db"].add(CuratorGroup(profile_id=185, study_group_id=scene["groups"][0]))
    foreign = await scene["add"](201, group=scene["groups"][1], addresses=["foreign@example.org"])
    foreign_id = foreign.id
    scene["db"].expire_all()
    result = await resolve(scene)
    assert [r["profile_id"] for r in result["recipients"]] == [200]
    await assert_forbidden(scene, items=[{"type": "person", "ids": [foreign_id]}])
    await assert_forbidden(scene, items=[{"type": "study_group", "ids": [scene["groups"][1]]}])


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["all_students", "study_group", "course"])
async def test_student_audiences_include_only_active_students(email_scene, target):
    scene = email_scene
    await scene["add"](201, group=scene["groups"][0], active=False, addresses=["inactive@example.org"])
    await scene["add"](202, group=scene["groups"][0], student=False, addresses=["staff@example.org"])
    item = {"type": target}
    if target == "study_group":
        item["ids"] = [scene["groups"][0]]
    elif target == "course":
        item["ids"] = [11]  # bachelor rank 1, course 1
    result = await resolve(scene, [item])
    assert [r["profile_id"] for r in result["recipients"]] == [200]


@pytest.mark.asyncio
async def test_inactive_person_is_never_returned(email_scene):
    await email_scene["add"](201, active=False, addresses=["inactive@example.org"])
    result = await resolve(email_scene, [{"type": "person", "ids": [200, 201]}])
    assert [r["profile_id"] for r in result["recipients"]] == [200]


@pytest.mark.asyncio
async def test_mixed_group_and_person_keeps_explicit_staff_but_not_incidental_group_staff(email_scene):
    scene = email_scene
    await scene["add"](202, group=scene["groups"][0], student=False, addresses=["incidental@example.org"])
    await scene["add"](203, student=False, addresses=["explicit@example.org"])
    result = await resolve(scene, [
        {"type": "study_group", "ids": [scene["groups"][0]]},
        {"type": "person", "ids": [203]},
    ])
    assert {r["profile_id"] for r in result["recipients"]} == {200, 203}


@pytest.mark.asyncio
async def test_shared_address_is_flagged_even_when_other_active_profile_is_not_selected(email_scene):
    await email_scene["add"](201, group=email_scene["groups"][1], addresses=[" STUDENT@EXAMPLE.ORG "])
    result = await resolve(email_scene)
    assert [r["profile_id"] for r in result["recipients"]] == [200]
    assert result["recipients"][0]["ambiguous_emails"] == ["student@example.org"]


@pytest.mark.asyncio
async def test_inactive_address_holder_and_duplicate_contacts_do_not_create_false_ambiguity(email_scene):
    await email_scene["add"](201, active=False, addresses=["STUDENT@EXAMPLE.ORG"])
    await email_scene["profiles"].set_contacts(email_scene["recipient"], [
        ("email", "student@example.org"), ("email", " STUDENT@EXAMPLE.ORG "),
    ])
    await email_scene["db"].commit()
    result = await resolve(email_scene)
    assert result["recipients"][0]["ambiguous_emails"] == []


@pytest.mark.asyncio
async def test_recipient_without_email_is_retained_for_explicit_delivery_report(email_scene):
    await email_scene["profiles"].set_contacts(email_scene["recipient"], [])
    await email_scene["db"].commit()
    result = await resolve(email_scene)
    assert [r["profile_id"] for r in result["recipients"]] == [200]
    assert result["recipients"][0]["emails"] == []


@pytest.mark.asyncio
async def test_overlapping_targets_do_not_duplicate_profile(email_scene):
    result = await resolve(email_scene, [
        {"type": "person", "ids": [200]}, {"type": "all_students"},
    ])
    assert [r["profile_id"] for r in result["recipients"]] == [200]
