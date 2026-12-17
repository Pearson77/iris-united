"""Third independent reviewer: owner-only, scoped saved group aliases.

These route/ORM checks use the isolated in-memory fixture. They do not inspect
credentials, SMTP, production mail, or internal-token middleware.
"""
import json

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src.api.routers.internal import GroupEmailResolveIn, group_email_audience
from src.db.models import CuratorGroup, StudyGroup
from tests.test_email_audience_independent import email_scene  # noqa: F401


async def groups(scene, ids=None, actor=185):
    return await group_email_audience(
        GroupEmailResolveIn(group_ids=scene["groups"][:1] if ids is None else ids, actor_id=actor),
        session=scene["db"],
    )


async def saved(scene, gid, alias):
    group = await scene["db"].get(StudyGroup, gid)
    group.mailing_email = alias
    from src.services.broadcast_policy import membership_fingerprint
    group.mailing_verified_fingerprint = membership_fingerprint(group, await scene["profiles"].list())
    await scene["db"].commit()
    return group


@pytest.mark.asyncio
async def test_only_selected_group_alias_returned_and_ids_deduplicated(email_scene):
    scene = email_scene
    first, second = scene["groups"]
    await saved(scene, first, "enbo0126-iripnews@mirea.ru")
    await saved(scene, second, "othergroup-iripnews@mirea.ru")
    result = await groups(scene, [first, first])
    assert result["authorized"] is True
    assert len(result["groups"]) == 1
    item = result["groups"][0]
    assert item["group_id"] == first
    assert item["mailing_email"] == "enbo0126-iripnews@mirea.ru"
    assert item["ambiguous"] is False
    assert "othergroup-iripnews" not in json.dumps(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("actor,permissions", [(999, ["system.admin"]), (999, ["broadcasts.create.global"]), (0, []), (9999, [])])
async def test_group_alias_requires_active_actor_with_broadcast_permissions(email_scene, actor, permissions):
    if actor == 999:
        await email_scene["add"](999, student=False, permissions=permissions,
                                 addresses=["solovev_aa@mirea.ru"], account_active=True)
    if permissions:
        assert (await groups(email_scene, actor=actor))["authorized"] is True
    else:
        with pytest.raises(HTTPException) as caught:
            await groups(email_scene, actor=actor)
        assert caught.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("revocation", ["profile", "account", "contact", "permission"])
async def test_owner_revocation_immediately_blocks_alias_resolution(email_scene, revocation):
    scene = email_scene
    assert (await groups(scene))["authorized"] is True
    if revocation == "profile":
        scene["owner"].is_active = False
    elif revocation == "account":
        scene["account"].is_active = False
    elif revocation == "contact":
        await scene["profiles"].set_contacts(scene["owner"], [("email", "other@mirea.ru")])
    else:
        scene["owner"].direct_permissions = []
    await scene["db"].commit()
    scene["db"].expire_all()
    if revocation == "contact":
        assert (await groups(scene))["authorized"] is True
    else:
        with pytest.raises(HTTPException) as caught:
            await groups(scene)
        assert caught.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_id", [0, -1, 2147483647])
async def test_unknown_group_fails_whole_requested_alias_batch(email_scene, bad_id):
    with pytest.raises(HTTPException) as caught:
        await groups(email_scene, email_scene["groups"][:1] + [bad_id])
    assert caught.value.status_code == 403


@pytest.mark.parametrize("body", [
    {"actor_id": True}, {"actor_id": "185"},
    {"actor_id": 185, "group_ids": [True]},
    {"actor_id": 185, "group_ids": ["1"]},
    {"actor_id": 185, "group_ids": list(range(1001))},
])
def test_group_alias_input_is_bounded_and_does_not_coerce_boolean_identity(body):
    with pytest.raises(ValidationError):
        GroupEmailResolveIn(**body)


@pytest.mark.asyncio
async def test_duplicate_alias_is_flagged_even_if_other_group_is_not_selected(email_scene):
    scene = email_scene
    first, second = scene["groups"]
    await saved(scene, first, "enbo0126-iripnews@mirea.ru")
    await saved(scene, second, "  ENBO0126-IRIPNEWS@MIREA.RU  ")
    item, = (await groups(scene, [first]))["groups"]
    assert item["group_id"] == first and item["ambiguous"] is True


@pytest.mark.asyncio
async def test_missing_alias_remains_explicit_instead_of_inventing_address(email_scene):
    item, = (await groups(email_scene))["groups"]
    assert item["mailing_email"] == "" and item["ambiguous"] is False


@pytest.mark.asyncio
async def test_curated_scope_cannot_read_foreign_group_alias(email_scene):
    scene = email_scene
    first, second = scene["groups"]
    scene["owner"].direct_permissions = ["broadcasts.create.curated"]
    scene["db"].add(CuratorGroup(profile_id=185, study_group_id=first))
    await scene["db"].commit()
    scene["db"].expire_all()
    assert (await groups(scene, [first]))["groups"][0]["group_id"] == first
    with pytest.raises(HTTPException) as caught:
        await groups(scene, [first, second])
    assert caught.value.status_code == 403


@pytest.mark.asyncio
async def test_empty_group_selection_never_expands_to_all_aliases(email_scene):
    result = await groups(email_scene, [])
    assert result == {"authorized": True, "groups": []}

